"""Measure IFC elements in millimetres from their tessellated geometry.

Responsibility:

  Tier 1 architectural geometry — measurements for architectural elements
  (windows, railings, stairs, ramps, corridors, slabs).
  Derives Height, Width, SillHeight, HandrailHeight, Slope, Volume,
  FootprintArea, SurfaceArea, and CorridorWidth when those values are
  absent from property sets.

Native engine:
     All mesh operations now delegate to ifcopenshell.util.shape where
     available (v0.8+).  shapely (already a transitive dep) handles 2-D
     polygon analysis for corridor / room minimum-width computation.

"""

import logging
import math

import ifcopenshell.geom
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.shape as _ifcos_shape

try:
    import numpy as np
    _NP_AVAILABLE = True
except ImportError:
    _NP_AVAILABLE = False

try:
    import shapely.geometry
    import shapely.ops
    _SHAPELY_AVAILABLE = True
except ImportError:
    _SHAPELY_AVAILABLE = False

log = logging.getLogger(__name__)

#: The IfcOpenShell mesher returns metres for any model that declares a length unit.
_MESH_TO_MM = 1000.0


# ---------------------------------------------------------------------------
# Property → method name lookup
# Pass 7 in extract_for_compliance() calls get_geometry_value(element, prop)
# which resolves property names (lowercase) to method names via this map.
# ---------------------------------------------------------------------------
_GEOMETRY_PROPERTY_MAP: dict[str, str] = {
    # Vertical extent
    "height":              "height",
    "overallheight":       "height",
    "clearheight":         "height",
    "nominalheight":       "height",
    "grossheight":         "height",
    "headroomclearance":   "height",
    "requiredheadroom":    "height",
    "headroom":            "height",
    # Horizontal extent — axis-aligned max span
    "width":               "width",
    "overallwidth":        "width",
    "nominalwidth":        "width",
    "grosswidth":          "width",
    # Narrow dimension of room/corridor (minimum rotated rectangle)
    "clearwidth":          "corridor_width",
    "corridorwidth":       "corridor_width",
    "minimumwidth":        "corridor_width",
    "passagewidth":        "corridor_width",
    # Sill / bottom-above-floor
    "sillheight":          "sill_height",
    "windowsillheight":    "sill_height",
    "thresholdheight":     "sill_height",
    "doorthreshold":       "sill_height",
    # Top-above-floor (handrail / guard / door or window head)
    "headheight":          "handrail_height",
    "handrailheight":      "handrail_height",
    "railingheight":       "handrail_height",
    "barrierheight":       "handrail_height",
    # Slope / pitch (degrees)
    "slope":               "slope_deg",
    "pitchangle":          "slope_deg",
    "requiredslope":       "slope_deg",
    "slopeangle":          "slope_deg",
    "gradient":            "slope_deg",
    # Volume and area
    "volume":              "volume",
    "netvolume":           "volume",
    "grossvolume":         "volume",
    "footprintarea":       "footprint_area",
    "surfacearea":         "surface_area",
    "outersurfacearea":    "surface_area",
    # Perimeter
    "perimeter":           "footprint_perimeter",
    "footprintperimeter":  "footprint_perimeter",
}


class IFCGeometryExtractor:
    """
    Extracts geometric properties from IFC elements via ifcopenshell.geom tessellation.

    All mesh measurements delegate to ifcopenshell.util.shape (v0.8+) for
    accuracy.  shapely handles 2-D polygon analysis.

    Tier 1 (architectural): bounding-box + polygon measurements — height,
    width, corridor width, sill height, handrail height, slope, volume,
    footprint area, surface area.
    """

    def __init__(self, ifc_model=None):
        self.model = ifc_model
        #: Model length unit to mm, for values read from the file itself.
        self._unit_scale = 1.0
        self._settings = None
        # All caches are keyed by STEP id; see _get_shape.
        self._shape_cache: dict = {}
        self._mesh_cache: dict = {}
        self._centroid_cache: dict = {}
        self._prefetch_attempted: set[int] = set()
        if ifc_model is None:
            return
        settings = ifcopenshell.geom.settings()
        settings.set("use-world-coords", True)
        self._settings = settings
        self._unit_scale = self._detect_length_unit_scale(ifc_model)

    # ── Unit detection ────────────────────────────────────────────────────────

    @staticmethod
    def _detect_length_unit_scale(ifc_model) -> float:
        """Return multiplier that converts model length units to millimetres."""
        _SI_TO_MM = {
            "MILLIMETRE": 1.0, "MILLIMETER": 1.0,
            "CENTIMETRE": 10.0, "CENTIMETER": 10.0,
            "METRE":      1000.0, "METER":      1000.0,
            "KILOMETRE":  1_000_000.0, "KILOMETER":  1_000_000.0,
            "INCH":       25.4,
            "FOOT":       304.8,
        }
        try:
            for ua in ifc_model.by_type("IfcUnitAssignment"):
                for unit in ua.Units:
                    if not hasattr(unit, "UnitType"):
                        continue
                    if "LENGTHUNIT" not in str(unit.UnitType).upper():
                        continue
                    if unit.is_a("IfcSIUnit"):
                        # KILO included: without it, a kilometre-scaled model
                        # (Prefix=.KILO., Name=.METRE.) silently loses the
                        # 1000x prefix factor and is scaled as if it were
                        # plain metres.
                        prefix_factors = {
                            "MILLI": 0.001, "CENTI": 0.01, "KILO": 1000.0, "": 1.0,
                        }
                        # IFC enum values are uppercase by schema convention, but
                        # some exporters deviate — normalise defensively so this
                        # matches IFCReader._get_length_unit_scale_mm()
                        # (the Pset/attribute-side unit detector) exactly.
                        prefix = str(getattr(unit, "Prefix", "") or "").upper()
                        name = str(getattr(unit, "Name", "METRE") or "METRE").upper()
                        base_mm = _SI_TO_MM.get(name, 1000.0)
                        return base_mm * prefix_factors.get(prefix, 1.0)
                    if unit.is_a("IfcConversionBasedUnit"):
                        name = str(getattr(unit, "Name", "") or "").upper()
                        if "FOOT" in name:
                            return 304.8
                        if "INCH" in name:
                            return 25.4
        except Exception:
            pass
        return 1.0

    # ── Shape helper (cached) ─────────────────────────────────────────────────

    def _get_shape(self, element):
        """Return tessellated shape for *element*, cached by STEP entity id.

        The cache key must be the entity's own ``#id``, not ``id(element)``.
        ifcopenshell hands out a fresh ``entity_instance`` wrapper on every
        lookup and frees it when the caller drops it, so CPython reuses those
        addresses: fetching a model's spaces twice in a row, 31 of 99 addresses
        came back pointing at a *different* space. Keyed that way the cache
        silently answered one element with another element's geometry -- or
        with a cached ``None``, which is what made a space's derived Height or
        Width vanish and a rule stop firing between two otherwise identical
        runs.
        """
        if self._settings is None or element is None:
            return None
        try:
            eid = element.id()
        except Exception:
            # Not an ifcopenshell entity; nothing stable to key on, so measure
            # it and do not cache.
            return self._create_shape(element)
        if eid in self._shape_cache:
            return self._shape_cache[eid]
        shape = self._create_shape(element)
        self._shape_cache[eid] = shape
        return shape

    def prefetch_centroids(self, elements, num_threads: int | None = None) -> int:
        """Compute many centroids at once, tessellating on multiple threads.

        ``create_shape`` is one element at a time on one core (~13 ms per wall);
        the iterator spreads the same work across cores. The iterator owns the
        memory behind each shape it yields and invalidates it on the next step,
        so the centroid is taken inside the loop and only that is kept (shapes
        cannot go in ``_shape_cache``). Elements the iterator does not return
        are left alone and fall back to the sequential path on first use.
        Returns the number of centroids cached.
        """
        if self._settings is None or self.model is None or not _NP_AVAILABLE:
            return 0
        todo = []
        for el in elements:
            try:
                eid = el.id()
            except Exception:
                continue
            if (
                eid not in self._centroid_cache
                and eid not in self._shape_cache
                and eid not in self._prefetch_attempted
            ):
                todo.append(el)
        if len(todo) < 16:
            return 0
        # Remember what was tried: the iterator yields nothing for elements
        # without a body representation, so they never reach _centroid_cache.
        # Without this, every rule targeting their class (it is called once per
        # rule) re-ran a full iterator pass over them -- ~2.4s of wasted
        # tessellation for 125 rules. They still fall back to the sequential
        # path on first use.
        self._prefetch_attempted.update(el.id() for el in todo)
        try:
            import os

            threads = num_threads or max(1, (os.cpu_count() or 1))
            iterator = ifcopenshell.geom.iterator(
                self._settings, self.model, threads, include=todo
            )
            cached = 0
            if iterator.initialize():
                while True:
                    shape = iterator.get()
                    verts = _ifcos_shape.get_vertices(shape.geometry) * _MESH_TO_MM
                    if len(verts):
                        cx, cy, cz = verts.mean(axis=0)
                        self._centroid_cache[shape.id] = (
                            round(float(cx), 4),
                            round(float(cy), 4),
                            round(float(cz), 4),
                        )
                        cached += 1
                    if not iterator.next():
                        break
            return cached
        except Exception as exc:
            log.debug(f"prefetch_centroids failed, falling back to sequential: {exc}")
            return 0

    def prefetch_meshes(
        self, elements, num_threads: int | None = None, min_batch: int = 16
    ) -> int:
        """Tessellate many elements on multiple threads, caching their meshes.

        The mesh counterpart of ``prefetch_centroids``: room linking through a
        finish layer needs the mesh of every room-bounding wall (hundreds, on
        a Revit export), and building them one ``create_shape`` at a time cost
        ~30 s on one model. The iterator's shape memory is invalidated on each
        step, so vertices and faces are copied out into ``_mesh_cache`` (and
        the centroid into ``_centroid_cache``); ``get_bounding_box`` and
        ``calculate_shortest_distance`` read that cache. Elements the iterator
        does not return fall back to the sequential path on first use.
        Returns the number of meshes cached.
        """
        if self._settings is None or self.model is None or not _NP_AVAILABLE:
            return 0
        todo = []
        for el in elements:
            try:
                eid = el.id()
            except Exception:
                continue
            if eid not in self._mesh_cache and (min_batch == 1 or eid not in self._shape_cache):
                todo.append(el)
        if len(todo) < min_batch:
            return 0
        try:
            import os

            threads = num_threads or max(1, (os.cpu_count() or 1))
            iterator = ifcopenshell.geom.iterator(
                self._settings, self.model, threads, include=todo
            )
            cached = 0
            if iterator.initialize():
                while True:
                    shape = iterator.get()
                    verts = np.array(
                        _ifcos_shape.get_vertices(shape.geometry), dtype=float
                    ) * _MESH_TO_MM
                    if len(verts):
                        faces = np.array(_ifcos_shape.get_faces(shape.geometry), dtype=np.intp)
                        faces = faces.reshape(-1, 3) if faces.size else None
                        self._mesh_cache[shape.id] = (verts, faces)
                        cx, cy, cz = verts.mean(axis=0)
                        self._centroid_cache.setdefault(
                            shape.id, (round(float(cx), 4), round(float(cy), 4), round(float(cz), 4))
                        )
                        cached += 1
                    if not iterator.next():
                        break
            return cached
        except Exception as exc:
            log.debug(f"prefetch_meshes failed, falling back to sequential: {exc}")
            return 0

    def _create_shape(self, element):
        """Tessellate *element*, returning None if ifcopenshell cannot."""
        try:
            return ifcopenshell.geom.create_shape(self._settings, element)
        except Exception as exc:
            log.debug(f"create_shape failed for {element}: {exc}")
            return None

    # ── BOUNDING BOX ─────────────────────────────────────────────────────────

    def get_bounding_box(self, element) -> dict | None:
        """
        Return world-coordinate bounding box of any IFC element in millimetres.

        Uses ifcopenshell.util.shape.get_vertices() on the world-coord
        tessellation (USE_WORLD_COORDS=True).
        """
        # A mesh prefetch_meshes already built answers without re-tessellating.
        try:
            cached_verts = self._mesh_cache.get(element.id(), (None, None))[0]
        except Exception:
            cached_verts = None
        if cached_verts is not None:
            return {
                "min_x": float(cached_verts[:, 0].min()), "max_x": float(cached_verts[:, 0].max()),
                "min_y": float(cached_verts[:, 1].min()), "max_y": float(cached_verts[:, 1].max()),
                "min_z": float(cached_verts[:, 2].min()), "max_z": float(cached_verts[:, 2].max()),
            }
        shape = self._get_shape(element)
        if shape is None:
            return None
        try:
            s = _MESH_TO_MM
            if _NP_AVAILABLE:
                verts = _ifcos_shape.get_vertices(shape.geometry) * s
                return {
                    "min_x": float(verts[:, 0].min()), "max_x": float(verts[:, 0].max()),
                    "min_y": float(verts[:, 1].min()), "max_y": float(verts[:, 1].max()),
                    "min_z": float(verts[:, 2].min()), "max_z": float(verts[:, 2].max()),
                }
            # Fallback: manual flat-list approach
            raw = shape.geometry.verts
            xs = [raw[i] * s for i in range(0, len(raw), 3)]
            ys = [raw[i] * s for i in range(1, len(raw), 3)]
            zs = [raw[i] * s for i in range(2, len(raw), 3)]
            return {
                "min_x": min(xs), "max_x": max(xs),
                "min_y": min(ys), "max_y": max(ys),
                "min_z": min(zs), "max_z": max(zs),
            }
        except Exception as exc:
            log.debug(f"Bounding box failed for {element}: {exc}")
            return None

    # ── DIMENSION MEASUREMENTS ────────────────────────────────────────────────

    def get_height_mm(self, element) -> float | None:
        """Vertical extent (Z dimension) in mm — ifcopenshell.util.shape.get_z()."""
        shape = self._get_shape(element)
        if shape is None:
            return None
        try:
            return round(_ifcos_shape.get_z(shape.geometry) * _MESH_TO_MM, 1)
        except Exception:
            return None

    def get_width_mm(self, element) -> float | None:
        """Larger horizontal span (max of X, Y) in mm — ifcopenshell.util.shape.get_max_xy()."""
        shape = self._get_shape(element)
        if shape is None:
            return None
        try:
            return round(_ifcos_shape.get_max_xy(shape.geometry) * _MESH_TO_MM, 1)
        except Exception:
            return None

    def get_bottom_z_mm(self, element) -> float | None:
        """Lowest world Z of element in mm — ifcopenshell.util.shape.get_bottom_elevation()."""
        shape = self._get_shape(element)
        if shape is None:
            return None
        try:
            return round(_ifcos_shape.get_bottom_elevation(shape.geometry) * _MESH_TO_MM, 1)
        except Exception:
            return None

    def get_top_z_mm(self, element) -> float | None:
        """Highest world Z of element in mm — ifcopenshell.util.shape.get_top_elevation()."""
        shape = self._get_shape(element)
        if shape is None:
            return None
        try:
            return round(_ifcos_shape.get_top_elevation(shape.geometry) * _MESH_TO_MM, 1)
        except Exception:
            return None

    def get_floor_z_mm(self, element) -> float | None:
        """World Z in mm of the floor of the storey containing *element*.

        Measured in the same frame as get_bottom_z_mm / get_top_z_mm: the
        storey's placement, with its Elevation attribute only as a fallback.
        Exporters may write Elevation against another datum -- Revit writes
        it relative to the survey/base point -- which would put a sill height
        metres out.
        """
        try:
            storey = ifcopenshell.util.element.get_container(element, ifc_class="IfcBuildingStorey")
            if storey is None:
                return None
            return round(ifcopenshell.util.placement.get_storey_elevation(storey) * self._unit_scale, 1)
        except Exception:
            return None

    def get_slope_deg(self, element) -> float | None:
        """Slope angle in degrees from bounding-box rise/run ratio."""
        shape = self._get_shape(element)
        if shape is None:
            return None
        try:
            s = _MESH_TO_MM
            rise = _ifcos_shape.get_z(shape.geometry) * s
            run  = _ifcos_shape.get_max_xy(shape.geometry) * s
            if run <= 0:
                return None
            return round(math.degrees(math.atan(rise / run)), 2)
        except Exception:
            return None

    # ── VOLUME AND AREA ───────────────────────────────────────────────────────

    def get_volume_m3(self, element) -> float | None:
        """
        Exact element volume in m³ via ifcopenshell.util.shape.get_volume().

        get_volume() returns value in mesher-unit³ (SI metres unless the
        model declares no length unit); scale to mm³ then convert to m³.
        """
        shape = self._get_shape(element)
        if shape is None:
            return None
        try:
            vol_native = _ifcos_shape.get_volume(shape.geometry)
            vol_mm3 = vol_native * (_MESH_TO_MM ** 3)
            return round(vol_mm3 / 1e9, 6)
        except Exception:
            return None

    def get_footprint_area_m2(self, element) -> float | None:
        """
        2-D footprint (top-down projected) area in m².
        Uses ifcopenshell.util.shape.get_footprint_area().
        """
        shape = self._get_shape(element)
        if shape is None:
            return None
        try:
            area_native = _ifcos_shape.get_footprint_area(shape.geometry)
            area_mm2 = area_native * (_MESH_TO_MM ** 2)
            return round(area_mm2 / 1e6, 4)
        except Exception:
            return None

    def get_footprint_perimeter_mm(self, element) -> float | None:
        """Perimeter of the 2-D footprint (top-down) in mm — ifcopenshell.util.shape.get_footprint_perimeter()."""
        shape = self._get_shape(element)
        if shape is None:
            return None
        try:
            return round(_ifcos_shape.get_footprint_perimeter(shape.geometry) * _MESH_TO_MM, 1)
        except Exception:
            return None

    def get_surface_area_m2(self, element) -> float | None:
        """
        Outer surface area in m².
        Uses ifcopenshell.util.shape.get_outer_surface_area().
        """
        shape = self._get_shape(element)
        if shape is None:
            return None
        try:
            area_native = _ifcos_shape.get_outer_surface_area(shape.geometry)
            area_mm2 = area_native * (_MESH_TO_MM ** 2)
            return round(area_mm2 / 1e6, 4)
        except Exception:
            return None

    # ── CORRIDOR / ROOM MINIMUM WIDTH ─────────────────────────────────────────

    def get_corridor_width_mm(self, element) -> float | None:
        """
        Minimum passable width of a room or corridor in mm.

        Algorithm:
          1. Project all tessellated vertices onto the XY plane.
          2. Compute convex hull → shapely Polygon.
          3. Find minimum rotated rectangle (tightest enclosing box).
          4. Return the shorter side length → the minimum clear width.

        This is accurate for rectangular corridors and gives a conservative
        estimate for L-shaped or irregular rooms.  Requires shapely (already
        installed as a transitive dependency of ifcopenshell).
        """
        if not _SHAPELY_AVAILABLE:
            log.debug("shapely not available — corridor width check skipped")
            return None

        shape = self._get_shape(element)
        if shape is None:
            return None

        try:
            s = _MESH_TO_MM
            if _NP_AVAILABLE:
                verts = _ifcos_shape.get_vertices(shape.geometry)
                pts_2d = [(float(v[0] * s), float(v[1] * s)) for v in verts]
            else:
                raw = shape.geometry.verts
                pts_2d = [
                    (raw[i] * s, raw[i + 1] * s)
                    for i in range(0, len(raw), 3)
                ]

            if len(pts_2d) < 3:
                return None

            footprint = shapely.geometry.MultiPoint(pts_2d).convex_hull
            if footprint.geom_type not in ("Polygon",):
                return None

            mrr = footprint.minimum_rotated_rectangle
            coords = list(mrr.exterior.coords)
            side_lengths = [
                math.sqrt(
                    (coords[i][0] - coords[i + 1][0]) ** 2
                    + (coords[i][1] - coords[i + 1][1]) ** 2
                )
                for i in range(4)
            ]
            return round(min(side_lengths), 1)

        except Exception as exc:
            log.debug(f"corridor_width failed for {element}: {exc}")
            return None

    # ── CENTROID ──────────────────────────────────────────────────────────────

    def get_centroid(self, element) -> tuple[float, float, float]:
        """Return centroid (x, y, z) in world mm.  Falls back to (0, 0, 0)."""
        shape = self._get_shape(element)
        if shape is None:
            return (0.0, 0.0, 0.0)
        try:
            if _NP_AVAILABLE:
                verts = _ifcos_shape.get_vertices(shape.geometry) * _MESH_TO_MM
                cx, cy, cz = verts.mean(axis=0)
                return (round(float(cx), 4), round(float(cy), 4), round(float(cz), 4))
            # Manual fallback
            raw = shape.geometry.verts
            s = _MESH_TO_MM
            n = len(raw) // 3
            if n == 0:
                return (0.0, 0.0, 0.0)
            cx = sum(raw[i * 3]     for i in range(n)) / n * s
            cy = sum(raw[i * 3 + 1] for i in range(n)) / n * s
            cz = sum(raw[i * 3 + 2] for i in range(n)) / n * s
            return (round(cx, 4), round(cy, 4), round(cz, 4))
        except Exception:
            return (0.0, 0.0, 0.0)

    def get_centroid_or_none(self, element) -> tuple[float, float, float] | None:
        """Return centroid (x, y, z) in world mm, or None if unresolvable.

        Unlike get_centroid(), never silently substitutes (0, 0, 0) for a
        failure — for callers that need to distinguish "no geometry
        available" from "genuinely placed at the world origin" (e.g. to
        fall back to a non-geometric estimate instead of computing a
        meaningless distance from/to the origin).
        """
        try:
            cached = self._centroid_cache.get(element.id())
        except Exception:
            cached = None
        if cached is not None:
            return cached
        if self._get_shape(element) is None:
            return None
        return self.get_centroid(element)

    # ── PROXIMITY / SEPARATION ────────────────────────────────────────────────

    def _get_mesh_mm(self, element) -> tuple:
        """Return an element's ``(vertices, triangles)`` in mm, or ``(None, None)``."""
        step_id = element.id()
        if step_id not in self._mesh_cache:
            self.prefetch_meshes([element], num_threads=1, min_batch=1)
        return self._mesh_cache.setdefault(step_id, (None, None))

    def distance_from_point_mm(self, element, point) -> float | None:
        """Placeholder: always undetermined. See spec 01, requirement G11."""
        return None

    def calculate_shortest_distance(self, element_a, element_b) -> float | None:
        """Placeholder: always undetermined. See spec 01, requirement G9."""
        return None

    # ── GEOMETRY VALUE DISPATCHER ─────────────────────────────────────────────

    def get_geometry_value(
        self,
        element,
        property_name: str,
        floor_z_mm: float | None = None,
    ) -> float | None:
        """
        Derive a compliance property value from geometry.

        Args:
            element:       IFC element instance.
            property_name: Rule property name (case-insensitive).
            floor_z_mm:    World Z of the storey floor in mm.
                           Required for sill_height and handrail_height.

        Returns:
            Numeric value in mm (or degrees for slope, or m³ for volume),
            or None if not derivable.
        """
        method = _GEOMETRY_PROPERTY_MAP.get(property_name.lower())
        if method is None:
            return None

        if method == "height":
            return self.get_height_mm(element)

        if method == "width":
            return self.get_width_mm(element)

        if method == "corridor_width" and element is not None and element.is_a() in (
            "IfcDoor", "IfcDoorStandardCase", "IfcWindow", "IfcWindowStandardCase",
        ):
            # get_corridor_width_mm() returns the SHORTER side of the element's
            # own footprint -- correct for a room/corridor (its narrow passable
            # dimension) but not for a door/window leaf, whose own footprint is
            # a thin panel: the shorter side there is the frame/leaf thickness,
            # not the openable width. OverallWidth (the larger horizontal span)
            # is the closest available proxy for clear/passage width on these
            # elements -- see docs/ifc-property-mapping.md's ClearWidth row.
            return self.get_width_mm(element)

        if method == "corridor_width":
            return self.get_corridor_width_mm(element)

        if method == "slope_deg":
            return self.get_slope_deg(element)

        if method == "sill_height":
            bot = self.get_bottom_z_mm(element)
            if bot is None:
                return None
            ref = floor_z_mm if floor_z_mm is not None else 0.0
            return round(bot - ref, 1)

        if method == "handrail_height":
            top = self.get_top_z_mm(element)
            if top is None:
                return None
            ref = floor_z_mm if floor_z_mm is not None else 0.0
            return round(top - ref, 1)

        if method == "volume":
            vol = self.get_volume_m3(element)
            return round(vol * 1e9, 1) if vol is not None else None  # return mm³ for consistency

        if method == "footprint_area":
            area = self.get_footprint_area_m2(element)
            return round(area * 1e6, 1) if area is not None else None  # return mm² for consistency

        if method == "surface_area":
            area = self.get_surface_area_m2(element)
            return round(area * 1e6, 1) if area is not None else None

        if method == "footprint_perimeter":
            return self.get_footprint_perimeter_mm(element)

        return None

