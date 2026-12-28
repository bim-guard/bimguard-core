"""Standalone egress & spatial evaluation tests with no ``app`` package present (W1)."""

from __future__ import annotations

import sys

from bimguard_core.contracts import CompiledRuleset, Threshold
from bimguard_core.engines.bimguard_arch_engine import (
    EgressAnalysisEngine,
    SpatialDaylightEngine,
)


def _compiled_obc() -> CompiledRuleset:
    return CompiledRuleset(
        jurisdiction="OBC-2023",
        ruleset_id="BUILDING-CODE-PART9",
        thresholds={
            "egress.max_travel_distance": Threshold(
                key="egress.max_travel_distance",
                value=30.0,
                unit="m",
                reference="OBC 9.9.10.1",
                rule_id="OBC-9.9.10.1",
            ),
            "egress.min_exits_per_floor": Threshold(
                key="egress.min_exits_per_floor",
                value=2.0,
                unit="count",
                reference="OBC 9.9.4.1",
                rule_id="OBC-9.9.4.1",
            ),
            "spatial.min_daylight_ratio": Threshold(
                key="spatial.min_daylight_ratio",
                value=0.05,
                unit="ratio",
                reference="OBC 9.7.2.3",
                rule_id="OBC-9.7.2.3",
            ),
        },
    )


def test_standalone_egress_travel_distance_pass_fail_and_missing() -> None:
    """EgressAnalysisEngine evaluates PASS, FAIL, and NOT_ASSESSED without app."""
    assert "app" not in sys.modules
    engine = EgressAnalysisEngine()
    ruleset = _compiled_obc()
    assert len(ruleset.digest) == 64

    res_pass = engine.evaluate(
        {"space_guid": "S1", "space_name": "Lobby", "travel_distance_m": 12.5},
        rules=ruleset,
    )
    assert res_pass.status == "PASS"

    res_fail = engine.evaluate(
        {"space_guid": "S2", "space_name": "Far Room", "travel_distance_m": 42.0},
        rules=ruleset,
    )
    assert res_fail.status == "FAIL"

    res_missing = engine.evaluate(
        {"space_guid": "S3", "space_name": "Room", "travel_distance_m": 10.0},
        rules=CompiledRuleset(jurisdiction="EMPTY", ruleset_id="EMPTY"),
    )
    assert res_missing.status == "NOT_ASSESSED"
    assert res_missing.details["reason_code"] == "threshold_missing"


def test_standalone_egress_exit_count_and_daylight() -> None:
    """Exit count and daylight checks run purely on CompiledRuleset."""
    ruleset = _compiled_obc()
    egress = EgressAnalysisEngine()
    spatial = SpatialDaylightEngine()

    exit_fail = egress.evaluate({"guid": "ST1", "storey_name": "Level 1", "exit_count": 1}, rules=ruleset)
    assert exit_fail.status == "FAIL"

    exit_pass = egress.evaluate({"guid": "ST1", "storey_name": "Level 1", "exit_count": 2}, rules=ruleset)
    assert exit_pass.status == "PASS"

    daylight_pass = spatial.evaluate(
        {"space_guid": "SP1", "space_name": "Living", "daylight_ratio": 0.12},
        rules=ruleset,
    )
    assert daylight_pass.status == "PASS"
