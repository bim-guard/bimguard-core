"""
ifc_reader/ifc_egress.py
--------------------------------
Tier 3 egress path engine using NetworkX.

Builds a space-connectivity graph from IfcRelSpaceBoundary door relationships,
identifies exits (exterior doors), and computes travel distances from every
habitable space to the nearest exit.

Compliance checks:
    check_exit_count()              building code exit-count reference
    check_egress_travel_distance()  building code travel-distance reference

Both functions return dicts / lists compatible with the analyse-route rendering.
"""

import logging
import math

logger = logging.getLogger("bimguard.egress")

try:
    import networkx as nx

    _NX_AVAILABLE = True
except ImportError:
    _NX_AVAILABLE = False
    logger.warning("networkx not available — egress travel-distance check will be skipped")

try:
    import ifcopenshell.util.element

    _IFC_AVAILABLE = True
except ImportError:
    _IFC_AVAILABLE = False

from bimguard_core.contracts import RoomGroup

from .ifc_spatial import _is_exterior_door

try:
    from .ifc_geometry import IFCGeometryExtractor

    _GEOMETRY_AVAILABLE = True
except ImportError:
    _GEOMETRY_AVAILABLE = False


#: A room that is really cut off looks the same as a door, or a door's link to its
#: rooms, that is missing from the model. The second is far more common.
NO_ROUTE = (
    "No route through doors to an exit was found. A door, or its link to a room, "
    "may be missing from the model."
)


# ── Helpers ────────────────────────────────────────────────────────────────────
# _is_exterior_door is now shared from ifc_spatial (tri-state: True/False/None
# — None means "no reliable IsExternal data", not "interior"). Both call
# sites below were audited for this: an indeterminate door is treated as
# NOT exterior (conservative — it won't be miscounted as an exit), matching
# this module's pre-existing behavior of defaulting to non-exterior when
# uncertain.


def _get_area_m2(space) -> float | None:
    """Read floor area (m²) from Psets / Qto sets of an IfcSpace."""
    if not _IFC_AVAILABLE:
        return None
    try:
        psets = ifcopenshell.util.element.get_psets(space, psets_only=False)
        for ps in psets.values():
            if not isinstance(ps, dict):
                continue
            for key in ("NetFloorArea", "GrossFloorArea", "NetArea", "GrossArea", "Area"):
                v = ps.get(key)
                if v is not None:
                    try:
                        return float(v)
                    except (TypeError, ValueError):
                        pass
    except Exception:
        pass
    return None


def _space_display_name(space) -> str:
    return (
        getattr(space, "LongName", None)
        or getattr(space, "Name", None)
        or space.GlobalId
    )


def _dist3(p, q) -> float:
    """3D Euclidean distance between two (x, y, z) points."""
    return math.sqrt((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 + (p[2] - q[2]) ** 2)


def _get_storey_from_element(element) -> str:
    """Return the name of the storey holding an element, or "Unassigned"."""
    storey = ifcopenshell.util.element.get_container(element, ifc_class="IfcBuildingStorey")
    return "Unassigned" if storey is None else storey.Name or "Unnamed Storey"


# ── Graph builder ──────────────────────────────────────────────────────────────

class IFCEgressGraph:
    """
    Space-connectivity graph for egress-path analysis.

    Nodes  : IfcSpace GUIDs
    Edges  : space pairs that share a physical IfcDoor boundary
    Weight : real geometric travel distance (m) — centroid-to-door-to-centroid
             — when geometry is resolvable for both spaces and the door;
             falls back per-edge to sqrt(floor area) otherwise (missing
             representation, ifcopenshell/geometry module unavailable, etc.)
    Exits  : spaces that contain at least one exterior door (IsExternal=True)
    """

    def __init__(
        self,
        adjacency,
        geometry_extractor: "IFCGeometryExtractor | None" = None,
        habitable: RoomGroup | None = None,
    ):
        """
        Args:
            adjacency: IFCSpatialAdjacency instance (already built).
            geometry_extractor: optional IFCGeometryExtractor bound to the
                same ifc_file, reused for real centroid-based edge weights.
                Omit to always use the sqrt(area) estimate (e.g. in tests
                that build a graph without a full geometry pipeline).
            habitable: the rooms people must be able to leave. Every room
                counts when the ruleset does not say.
        """
        self.adjacency = adjacency
        self.geometry_extractor = geometry_extractor
        self._habitable = habitable or RoomGroup(otherwise=True)
        self.graph: "nx.Graph | None" = None
        self._exit_spaces: set[str] = set()
        self._habitable_spaces: set[str] = set()
        self._space_names: dict[str, str] = {}
        self._space_storeys: dict[str, str] = {}
        self._built = False

    def build(self) -> "IFCEgressGraph":
        """Populate graph nodes and edges from the spatial adjacency map."""
        if self._built or not _NX_AVAILABLE:
            self._built = True
            return self

        adj = self.adjacency
        if not adj.has_boundaries:
            self._built = True
            return self

        G: nx.Graph = nx.Graph()
        geo = self.geometry_extractor if _GEOMETRY_AVAILABLE else None
        space_centroids: dict[str, tuple | None] = {}

        door_to_spaces = adj.get_door_to_spaces()
        door_elements: dict[str, object | None] = {}
        for door_guid in door_to_spaces:
            try:
                door_elements[door_guid] = adj.ifc_file.by_guid(door_guid)
            except Exception:
                door_elements[door_guid] = None

        # Tessellate every space and door in one multi-threaded pass before
        # the loops below ask for their centroids. Asked one at a time,
        # get_centroid_or_none falls back to a sequential create_shape per
        # element -- ~0.2s each, which made this build ~50s of a ~57s model
        # load on a 290-space/door model. prefetch_centroids computes the same
        # vertex-mean centroid, so results are unchanged; anything it cannot
        # tessellate still takes the sequential path.
        if geo is not None:
            geo.prefetch_centroids(
                [data["space"] for data in adj._space_data.values()]
                + [el for el in door_elements.values() if el is not None]
            )

        # ── Step 1: add one node per IfcSpace ─────────────────────────────────
        from .ifc_spatial import _get_storey_name  # reuse existing helper

        for sguid, data in adj._space_data.items():
            space = data["space"]
            name = _space_display_name(space)
            storey = _get_storey_name(space) or "—"
            area = _get_area_m2(space) or 9.0  # default 9 m² ≈ 3×3 room
            traversal_m = max(1.5, math.sqrt(area))  # fallback walk-through cost

            G.add_node(
                sguid,
                name=name,
                storey=storey,
                area_m2=area,
                traversal_m=traversal_m,
                is_exit=False,
            )
            self._space_names[sguid] = name
            self._space_storeys[sguid] = storey
            space_centroids[sguid] = geo.get_centroid_or_none(space) if geo else None
            if self._habitable.includes(name):
                self._habitable_spaces.add(sguid)

        # ── Step 2: door → spaces map (shared with garage-separation and the
        # new SpaceConnection check) + detect exterior doors + door centroids ──
        exterior_door_guids: set[str] = set()
        door_centroids: dict[str, tuple | None] = {}
        for door_guid in door_to_spaces:
            door_el = door_elements.get(door_guid)
            if door_el is not None and _is_exterior_door(door_el):
                exterior_door_guids.add(door_guid)
            door_centroids[door_guid] = geo.get_centroid_or_none(door_el) if geo and door_el else None

        # ── Step 3: add edges and mark exit spaces ────────────────────────────
        for door_guid, space_guids in door_to_spaces.items():
            if door_guid in exterior_door_guids:
                for sg in space_guids:
                    if sg in G:
                        self._exit_spaces.add(sg)
                        G.nodes[sg]["is_exit"] = True

            door_centroid = door_centroids.get(door_guid)

            # Connect every pair of spaces sharing this door
            for i in range(len(space_guids)):
                for j in range(i + 1, len(space_guids)):
                    a, b_ = space_guids[i], space_guids[j]
                    if a not in G or b_ not in G:
                        continue

                    w, source = self._edge_weight_m(
                        G, a, b_, door_centroid, space_centroids.get(a), space_centroids.get(b_)
                    )
                    if G.has_edge(a, b_):
                        if G[a][b_]["weight"] > w:
                            G[a][b_]["weight"] = w
                            G[a][b_]["weight_source"] = source
                    else:
                        G.add_edge(a, b_, weight=w, weight_source=source)

        self.graph = G
        self._built = True
        return self

    @staticmethod
    def _edge_weight_m(G, a, b_, door_centroid, centroid_a, centroid_b) -> tuple[float, str]:
        """
        Return (weight_m, source) for the edge between spaces a and b_.

        Real geometric distance — centroid(a) -> door -> centroid(b_), in
        metres — when all three centroids resolved; otherwise falls back to
        the average of both spaces' sqrt(floor-area) traversal estimate.
        """
        if door_centroid is not None and centroid_a is not None and centroid_b is not None:
            dist_mm = _dist3(centroid_a, door_centroid) + _dist3(door_centroid, centroid_b)
            return max(0.5, dist_mm / 1000.0), "geometry"

        w = (G.nodes[a]["traversal_m"] + G.nodes[b_]["traversal_m"]) / 2.0
        return w, "estimate"


# ── Check 1: exit count ────────────────────────────────────────────────────────

def check_exit_count(ifc_file, min_exits: int | None = None, reference: str = "") -> dict:
    """
    Count exterior doors per storey and flag floors with zero exits.

    Does NOT require IfcRelSpaceBoundary data.

    Without ``min_exits`` the counts are still returned, because they are real
    data, but ``results`` is empty: there is no limit to judge them by.

    Returns:
        {
          total_exterior_doors : int,
          exits_per_storey     : {storey_name: count},
          results              : [{storey, count, passes, code_ref}],
          warnings             : [str],
        }
    """
    if ifc_file is None:
        return {
            "total_exterior_doors": 0,
            "exits_per_storey": {},
            "results": [],
            "warnings": ["No IFC file loaded."],
        }

    exits_per_storey: dict[str, int] = {}
    warnings: list[str] = []

    try:
        doors = ifc_file.by_type("IfcDoor")
        for door in doors:
            if not _is_exterior_door(door):
                continue
            storey = _get_storey_from_element(door)
            exits_per_storey[storey] = exits_per_storey.get(storey, 0) + 1
    except Exception as exc:
        warnings.append(f"Could not read IfcDoor elements: {exc}")

    total = sum(exits_per_storey.values())

    results = []
    if min_exits is None:
        warnings.append(
            "No rule was found for minimum exits per storey -- exit-count "
            "verdicts not evaluated. Raw exit counts below are still accurate."
        )
    else:
        for storey, count in sorted(exits_per_storey.items()):
            results.append({
                "code_ref": reference,
                "storey": storey,
                "exit_count": count,
                "required_min": min_exits,
                "passes": count >= min_exits,
            })

    if total == 0:
        warnings.append(
            "No exterior doors detected (IsExternal=True not set on any IfcDoor). "
            "Tag exterior doors in the authoring tool and re-export."
        )

    return {
        "total_exterior_doors": total,
        "exits_per_storey": exits_per_storey,
        "results": results,
        "warnings": warnings,
    }


# ── Check 2: egress travel distance ───────────────────────────────────────────

def check_egress_travel_distance(
    egress_graph: IFCEgressGraph,
    max_distance_m: float | None = None,
    reference: str = "",
) -> list[dict]:
    """
    Check travel distance from any habitable room to the nearest exit.

    Uses Dijkstra shortest-path on the space-connectivity graph.

    Returns an empty list without ``max_distance_m``: there is no limit to judge by.

    Returns one result dict per habitable space. A room with no route to an
    exit is ``undetermined`` (``passes`` False), not a failure: see NO_ROUTE.
    """
    if not _NX_AVAILABLE:
        return []

    if max_distance_m is None:
        return []
    required_max_m = max_distance_m

    G = egress_graph.graph
    if G is None or G.number_of_nodes() == 0:
        return []

    if not egress_graph._exit_spaces:
        return []

    results: list[dict] = []

    # Sorted: these are sets of GUID strings, whose iteration order varies run to
    # run (hash randomisation), which reordered the results -- and the reports
    # built from them -- on every analysis.
    for sguid in sorted(egress_graph._habitable_spaces):
        if sguid not in G:
            continue

        name = egress_graph._space_names.get(sguid, sguid)
        storey = egress_graph._space_storeys.get(sguid, "—")

        # Find shortest path to any exit
        best_dist: float | None = None
        best_exit_name: str | None = None

        if sguid in egress_graph._exit_spaces:
            # Already an exit space (contains exterior door)
            best_dist = 0.0
            best_exit_name = name
        else:
            # One Dijkstra from this space reaches every exit at once; asking
            # shortest_path_length per exit re-ran the search exits-times over.
            # Exits are compared in sorted order with a strict "<", so a tie
            # between equidistant exits always picks the lowest GUID.
            dist_from_space = nx.single_source_dijkstra_path_length(G, sguid, weight="weight")
            for exit_guid in sorted(egress_graph._exit_spaces):
                dist = dist_from_space.get(exit_guid)
                if dist is None:  # not in G, or unreachable (was NetworkXNoPath)
                    continue
                if best_dist is None or dist < best_dist:
                    best_dist = dist
                    best_exit_name = egress_graph._space_names.get(exit_guid, exit_guid)

        if best_dist is None:
            results.append({
                "check": "egress_travel_distance",
                "code_ref": reference,
                "space_guid": sguid,
                "space_name": name,
                "storey_name": storey,
                "travel_distance_m": None,
                "nearest_exit": None,
                "required_max_m": required_max_m,
                "passes": False,
                "no_path": True,
                "undetermined": True,
                "undetermined_reason": NO_ROUTE,
                "severity": "mandatory",
            })
        else:
            passes = best_dist <= required_max_m
            results.append({
                "check": "egress_travel_distance",
                "code_ref": reference,
                "space_guid": sguid,
                "space_name": name,
                "storey_name": storey,
                "travel_distance_m": round(best_dist, 1),
                "nearest_exit": best_exit_name,
                "required_max_m": required_max_m,
                "passes": passes,
                "no_path": False,
                "undetermined": False,
                "undetermined_reason": None,
                "severity": "mandatory",
            })

    return results
