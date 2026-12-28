"""An invented rule pack and a small model. Nothing here comes from a real code."""

from __future__ import annotations

import ifcopenshell
import ifcopenshell.api
from ifcopenshell.guid import new as guid

PACK = {
    "ruleset_id": "SAMPLE",
    "jurisdiction": "Nowhere",
    "mechanism": "CODE",
    "rules": [
        {"reference": "S-1", "target_ifc_class": "IfcSpace", "property_name": "TravelDistance", "operator": "<=", "check_value": 12, "unit": "m"},
        {"ref": "S-2", "target": "IfcDoor", "property_name": "Width", "operator": ">=", "check_value": 900, "unit": "mm"},
    ],
    "limits": {
        "egress.max_travel_distance": {"rule": {"reference": "S-1"}},
        "egress.min_exits_per_floor": {"value": 2, "unit": "count", "reference": "S-3"},
        "spatial.min_daylight_ratio": {"value": 0.2, "unit": "ratio", "reference": "S-4"},
        "garage.min_door_fire_rating": {"value": 15, "unit": "min", "reference": "S-5"},
    },
}

FRENCH = {
    "rooms": {
        "types": {"bedroom": ["chambre"], "kitchen": ["cuisine"]},
        "groups": {
            "habitable": {"words": ["chambre", "salon"], "except_words": ["placard"], "otherwise": False},
            "garage": {"words": ["garage"]},
        },
    }
}


def flat(*rooms: str):
    """One storey with rooms in a row. Each room has a door to the next, and the first a door outside.

    Every room is 10 m2 with a 1 m2 window. The model has no shapes, so distances
    are the estimate made from room areas.
    """
    model = ifcopenshell.file(schema="IFC4")
    api = ifcopenshell.api.run
    levels = [
        api("root.create_entity", model, ifc_class=kind, name=kind)
        for kind in ("IfcProject", "IfcSite", "IfcBuilding", "IfcBuildingStorey")
    ]
    api("unit.assign_unit", model)
    for parent, child in zip(levels, levels[1:]):
        api("aggregate.assign_object", model, products=[child], relating_object=parent)
    storey = levels[-1]

    def element(kind, name, **properties):
        made = api("root.create_entity", model, ifc_class=kind, name=name)
        api("spatial.assign_container", model, products=[made], relating_structure=storey)
        describe(made, properties)
        return made

    def describe(made, properties):
        if properties:
            pset = api("pset.add_pset", model, product=made, name="Sample")
            api("pset.edit_pset", model, pset=pset, properties=properties)

    def bounds(space, made):
        model.create_entity(
            "IfcRelSpaceBoundary", GlobalId=guid(), RelatingSpace=space, RelatedBuildingElement=made,
            PhysicalOrVirtualBoundary="PHYSICAL", InternalOrExternalBoundary="INTERNAL",
        )

    spaces = []
    for name in rooms:
        space = api("root.create_entity", model, ifc_class="IfcSpace", name=name)
        api("aggregate.assign_object", model, products=[space], relating_object=storey)
        describe(space, {"NetFloorArea": 10.0})
        bounds(space, element("IfcWindow", f"Window {name}", Area=1.0))
        spaces.append(space)
    front = element("IfcDoor", "Front door", IsExternal=True)
    bounds(spaces[0], front)
    for first, second in zip(spaces, spaces[1:]):
        door = element("IfcDoor", "Door", IsExternal=False)
        bounds(first, door)
        bounds(second, door)
    return model
