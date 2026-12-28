"""Core runs any rule pack, and knows no rule or room word of its own."""

from __future__ import annotations

import copy
import re
from pathlib import Path

import pytest

import bimguard_core
from bimguard_core import EgressAnalysisEngine, RulesetError, compile_ruleset
from bimguard_core._helpers.room_types import classify_room_text
from bimguard_core.contracts import RoomGroup
from bimguard_core.ifc_reader import IFCReader

from .sample import FRENCH, PACK, flat


def pack(**changes):
    return copy.deepcopy(PACK) | changes


def read(tmp_path, *rooms, ruleset=None):
    path = tmp_path / "model.ifc"
    flat(*rooms).write(str(path))
    return IFCReader(path, ruleset)


# ── Compiling ────────────────────────────────────────────────────────────────


def test_a_limit_can_follow_a_rule_or_stand_alone():
    ruleset = compile_ruleset([PACK])

    assert ruleset.value("egress.max_travel_distance") == 12
    assert ruleset.reference("egress.max_travel_distance") == "S-1"
    assert ruleset.value("egress.min_exits_per_floor") == 2
    assert ruleset.value("spatial.min_fire_rating") is None


def test_an_edited_rule_changes_the_limit_and_the_digest():
    edited = [{"reference": "S-1", "check_value": "9", "unit": "m"}]

    before, after = compile_ruleset([PACK]), compile_ruleset([PACK], rules={"SAMPLE": edited})

    assert after.value("egress.max_travel_distance") == 9
    assert before.digest != after.digest


def test_a_deleted_rule_leaves_its_limit_unset():
    assert compile_ruleset([PACK], rules={"SAMPLE": []}).value("egress.max_travel_distance") is None


def test_the_digest_covers_words_as_well_as_rules():
    assert compile_ruleset([PACK]).digest == compile_ruleset([PACK]).digest
    assert compile_ruleset([PACK]).digest != compile_ruleset([PACK, FRENCH]).digest


@pytest.mark.parametrize(
    ("limits", "message"),
    [
        ({"egress.max_travel_distnace": {"value": 1}}, "Unknown limit"),
        ({"egress.max_travel_distance": {"value": 40, "unit": "ft"}}, "must be given in 'm'"),
        ({"spatial.min_daylight_ratio": {"value": 10, "unit": "ratio"}}, "is a ratio"),
        ({"egress.max_travel_distance": {"rule": {"operator": "<="}}}, "matches 2 rules"),
    ],
)
def test_mistakes_in_a_pack_are_reported(limits, message):
    rules = [PACK["rules"][0], PACK["rules"][0] | {"reference": "S-9"}]
    with pytest.raises(RulesetError, match=message):
        compile_ruleset([pack(rules=rules, limits=limits)])


def test_two_packs_that_disagree_are_refused():
    other = pack(ruleset_id="OTHER", limits={"egress.min_exits_per_floor": {"value": 1, "unit": "count"}})
    with pytest.raises(RulesetError, match="differently"):
        compile_ruleset([PACK, other])


# ── Rooms ────────────────────────────────────────────────────────────────────


def test_room_groups():
    habitable = RoomGroup(words=("salon",), except_words=("placard",))

    assert habitable.includes("Grand Salon")
    assert not habitable.includes("Placard du salon")
    assert not habitable.includes("Atelier")
    assert not habitable.includes(None)
    assert RoomGroup(otherwise=True).includes("Atelier")


def test_room_types_come_from_the_pack():
    french = compile_ruleset([FRENCH]).rooms.types

    assert classify_room_text("Chambre 1", french) == ["bedroom"]
    assert classify_room_text("Bedroom 1", french) == []


# ── Checking a model ─────────────────────────────────────────────────────────


def test_a_model_is_judged_by_the_pack(tmp_path):
    reader = read(tmp_path, "Entree", "Salon", "Chambre", "Placard", ruleset=compile_ruleset([PACK, FRENCH]))
    egress, spatial = reader.extract_egress_checks(), reader.extract_spatial_checks()

    [exits] = egress["exit_count"]["results"]
    assert (exits["exit_count"], exits["required_min"], exits["passes"], exits["code_ref"]) == (1, 2, False, "S-3")
    # Only the two rooms the French words call habitable are measured.
    assert {r["space_name"]: r["passes"] for r in egress["travel_distance"]} == {"Salon": True, "Chambre": True}
    # A 1 m2 window for 10 m2 of floor is half of the 0.2 this pack asks for.
    assert {(r["daylight_ratio"], r["passes"], r["code_ref"]) for r in spatial["daylight"]} == {(0.1, False, "S-4")}


def test_a_stricter_pack_fails_the_same_model(tmp_path):
    strict = pack(limits={"egress.max_travel_distance": {"value": 1, "unit": "m", "reference": "X"}})
    egress = read(tmp_path, "Entree", "Chambre", ruleset=compile_ruleset([strict, FRENCH])).extract_egress_checks()

    assert [r["passes"] for r in egress["travel_distance"]] == [False]


def test_a_room_without_a_route_is_not_assessed(tmp_path):
    path = tmp_path / "cut-off.ifc"
    model = flat("Entree", "Salon", "Chambre")
    # Take out the door between the last two rooms, as an incomplete export would.
    model.remove(model.by_type("IfcDoor")[-1])
    model.write(str(path))
    egress = IFCReader(path, compile_ruleset([PACK, FRENCH])).extract_egress_checks()

    results = {r["space_name"]: (r["passes"], r["undetermined"]) for r in egress["travel_distance"]}
    assert results == {"Salon": (True, False), "Chambre": (False, True)}
    assert any("not assessed for 1 room(s)" in warning for warning in egress["warnings"])
    assert not any("exceed" in warning for warning in egress["warnings"])

    judged = EgressAnalysisEngine().evaluate({"space_guid": "A", "no_path": True}, rules=compile_ruleset([PACK]))
    assert judged.status == "NOT_ASSESSED"


def test_garages_need_words_and_a_limit(tmp_path):
    ruleset = compile_ruleset([PACK, FRENCH])
    checks = read(tmp_path, "Garage", "Salon", ruleset=ruleset).extract_spatial_checks()["garage_separation"]

    assert checks["garage_spaces_found"] == 1
    # The pack limits doors only, so no wall is judged. The door states no rating.
    assert [(r["element_type"], r["required_min"], r["missing_rating"]) for r in checks["results"]] == [("Door", 15, True)]


def test_without_a_ruleset_nothing_is_judged(tmp_path):
    reader = read(tmp_path, "Bedroom", "Garage")
    egress, spatial = reader.extract_egress_checks(), reader.extract_spatial_checks()

    assert egress["exit_count"]["results"] == [] and egress["exit_count"]["total_exterior_doors"] == 1
    assert egress["travel_distance"] == [] and spatial["daylight"] == [] and spatial["fire_separation"] == []
    assert spatial["garage_separation"]["results"] == [] and spatial["egress_windows"] == []
    assert sum("No rule was found" in w for w in egress["warnings"] + spatial["warnings"]) == 4


def test_engines_report_the_reference_of_the_pack():
    record = {"space_guid": "A", "travel_distance_m": 20.0}

    judged = EgressAnalysisEngine().evaluate(record, rules=compile_ruleset([PACK]))
    unjudged = EgressAnalysisEngine().evaluate(record)

    assert (judged.status, judged.details["code_reference"]) == ("FAIL", "S-1")
    assert (unjudged.status, unjudged.details["reason_code"]) == ("NOT_ASSESSED", "threshold_missing")


# ── Repairing a model ────────────────────────────────────────────────────────


def test_repairing_a_model_invents_no_properties(tmp_path):
    from ifcopenshell.util.element import get_psets

    from bimguard_core.ifc_reader.ifc_quality.improver import IFCImprover

    model = flat("Room")
    wall = model.create_entity("IfcWall", GlobalId="", Name=None)
    model.write(str(tmp_path / "m.ifc"))
    improver = IFCImprover(str(tmp_path / "m.ifc"))
    improver.improve_all()

    repaired = improver.ifc.by_id(wall.id())
    assert repaired.GlobalId and repaired.Name
    assert get_psets(repaired) == {}


# ── Staying general ──────────────────────────────────────────────────────────


def test_core_names_no_building_code():
    """Rules, clause numbers and code names belong in a rule pack."""
    named = re.compile(r"BUILDING-CODE|\bOBC\b|\bSBC\b|CODE \d+\.\d+")
    # Clause numbers may appear as examples of text for the language tools to parse.
    source = Path(bimguard_core.__file__).parent
    found = [
        f"{path.relative_to(source)}:{number}"
        for path in source.rglob("*.py")
        for number, line in enumerate(path.read_text().splitlines(), 1)
        if named.search(line)
    ]
    assert found == []
