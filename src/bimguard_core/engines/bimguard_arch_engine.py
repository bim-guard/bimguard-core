"""BIMGUARD AI — Architectural Compliance Compute Engines.

Implements the RuleEvaluator protocol directly for complex architectural,
topological circulation, and spatial daylighting evaluations that buildingSMART IDS
cannot express.

Engines:
1. EgressAnalysisEngine (ARCH-EGRESS-001):
   NetworkX space-connectivity graph egress travel distance & storey exit counts.
2. SpatialDaylightEngine (ARCH-SPATIAL-001):
   IfcRelSpaceBoundary spatial daylighting window glazing-to-floor area ratios.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from bimguard_core._helpers.logging import get_logger
from bimguard_core.contracts import (
    CompiledRuleset,
    RuleEvaluationContext,
    RuleEvaluationRequest,
    RuleEvaluationResult,
    RuleEvaluator,
)

if TYPE_CHECKING:
    from app.services.rules_service import RuleService

logger = get_logger(__name__)


def _resolve_rules_arg(
    rules: CompiledRuleset | None,
    context: RuleEvaluationContext | RuleEvaluationRequest | None,
    default_rules: CompiledRuleset | None,
) -> CompiledRuleset | None:
    if rules is not None:
        return rules
    if context is not None and isinstance(context.metadata, dict):
        ctx_rules = context.metadata.get("compiled_ruleset")
        if isinstance(ctx_rules, CompiledRuleset):
            return ctx_rules
    return default_rules


class EgressAnalysisEngine(RuleEvaluator):
    """Egress travel distance and exit count evaluation engine conforming to RuleEvaluator."""

    def __init__(
        self,
        *,
        rules_service: RuleService | None = None,
        rules: CompiledRuleset | None = None,
    ) -> None:
        """Initialize with optional compiled ruleset or legacy rules_service."""
        self.rule_type = "ARCH-EGRESS-001"
        self._rules_service = rules_service
        self._compiled_ruleset = rules

    def _get_max_travel_distance(self, rules: CompiledRuleset | None = None) -> float | None:
        """Resolve maximum permissible travel distance from CompiledRuleset or legacy rules_service."""
        if rules is not None:
            t = rules.get_threshold("egress.max_travel_distance")
            return float(t.value) if t is not None else None
        if self._rules_service is None:
            return None
        try:
            for r in self._rules_service.list_by_ruleset("BUILDING-CODE-PART9"):
                if "9.9.10.1" in str(r.get("reference") or ""):
                    val = r.get("check_value")
                    if val is not None:
                        return float(val)
        except Exception:
            logger.exception("Could not resolve max travel distance threshold (ref 9.9.10.1)")
        return None

    def _get_min_exits_per_floor(self, rules: CompiledRuleset | None = None) -> int | None:
        """Resolve minimum required exits per storey from CompiledRuleset or legacy rules_service."""
        if rules is not None:
            t = rules.get_threshold("egress.min_exits_per_floor")
            return int(float(t.value)) if t is not None else None
        if self._rules_service is None:
            return None
        try:
            for r in self._rules_service.list_by_ruleset("BUILDING-CODE-PART9"):
                if "9.9.4.1" in str(r.get("reference") or ""):
                    val = r.get("check_value")
                    if val is not None:
                        return int(float(val))
        except Exception:
            logger.exception("Could not resolve min exits per floor threshold (ref 9.9.4.1)")
        return None

    def _get_egress_window_thresholds(
        self, rules: CompiledRuleset | None = None
    ) -> dict[str, float | None]:
        """Resolve the four egress-window thresholds from CompiledRuleset or legacy rules_service."""
        thresholds: dict[str, float | None] = {
            "clear_area_m2": None,
            "clear_width_mm": None,
            "clear_height_mm": None,
            "max_sill_height_mm": None,
        }
        if rules is not None:
            semantic_map = {
                "clear_area_m2": "egress.window.clear_area_m2",
                "clear_width_mm": "egress.window.clear_width_mm",
                "clear_height_mm": "egress.window.clear_height_mm",
                "max_sill_height_mm": "egress.window.max_sill_height_mm",
            }
            for field_key, sem_key in semantic_map.items():
                t = rules.get_threshold(sem_key)
                if t is not None:
                    thresholds[field_key] = float(t.value)
            return thresholds

        if self._rules_service is None:
            return thresholds

        prop_map = {
            "EgressWindowClearArea": "clear_area_m2",
            "EgressWindowClearWidth": "clear_width_mm",
            "EgressWindowClearHeight": "clear_height_mm",
            "EgressWindowMaxSillHeight": "max_sill_height_mm",
        }
        try:
            for r in self._rules_service.list_by_ruleset("BUILDING-CODE-PART9"):
                key = prop_map.get(str(r.get("property_name") or ""))
                if key is None or thresholds[key] is not None:
                    continue
                val = r.get("check_value")
                if val is not None:
                    thresholds[key] = float(val)
        except Exception:
            logger.exception("Could not resolve egress window thresholds")
        return thresholds

    def _evaluate_egress_window(
        self,
        data: dict,
        guid: str,
        space_name: str,
        storey_name: str,
        *,
        rules: CompiledRuleset | None = None,
    ) -> RuleEvaluationResult:
        """Evaluate one sleeping room's emergency-escape-and-rescue-opening record."""
        thresholds = self._get_egress_window_thresholds(rules)
        best = data.get("best_window")
        window_count = int(data.get("window_count") or 0)

        if not any(v is not None for v in thresholds.values()):
            return RuleEvaluationResult(
                rule_type=self.rule_type,
                band=None,
                score=0.0,
                details={
                    "check_type": "egress_window",
                    "reason_code": "threshold_missing",
                    "space_name": space_name,
                    "storey": storey_name,
                    "window_count": window_count,
                    "best_window": best,
                    "thresholds": thresholds,
                    "passes": None,
                    "code_reference": "CODE 9.9 (emergency escape and rescue opening)",
                },
                status="NOT_ASSESSED",
                element_id=guid,
                action="No rule was found for the emergency escape and rescue window opening",
            )

        checks: dict[str, bool] = {}
        if best is not None:
            if thresholds["clear_area_m2"] is not None:
                checks["clear_area"] = (
                    best.get("clear_area_m2") is not None
                    and best["clear_area_m2"] >= thresholds["clear_area_m2"]
                )
            if thresholds["clear_width_mm"] is not None:
                checks["clear_width"] = (
                    best.get("clear_width_mm") is not None
                    and best["clear_width_mm"] >= thresholds["clear_width_mm"]
                )
            if thresholds["clear_height_mm"] is not None:
                checks["clear_height"] = (
                    best.get("clear_height_mm") is not None
                    and best["clear_height_mm"] >= thresholds["clear_height_mm"]
                )
            if thresholds["max_sill_height_mm"] is not None:
                checks["sill_height"] = (
                    best.get("sill_height_mm") is not None
                    and best["sill_height_mm"] <= thresholds["max_sill_height_mm"]
                )

        passes = bool(checks) and all(checks.values())
        failed = [k for k, ok in checks.items() if not ok]

        if passes:
            band, score, status, action = "Low", 0.1, "PASS", "Compliant"
        elif data.get("undetermined"):
            # Some of the model's windows could not be placed in any room, so
            # this room's missing window is missing evidence, not a failure.
            band, score, status = None, 0.0, "NOT_ASSESSED"
            action = str(data.get("reason") or "This room's windows could not be determined")
            passes = None
        else:
            band, score, status = "High", 0.8, "FAIL"
            if best is None:
                action = (
                    "No sleeping-room window with a determinable operable clear "
                    "opening was found; verify an egress window exists and its "
                    "operation type is declared"
                    if window_count
                    else "No window found in this sleeping room; provide a "
                    "compliant emergency escape and rescue opening"
                )
            else:
                action = f"Egress window opening fails: {', '.join(failed)} below required minimum"

        return RuleEvaluationResult(
            rule_type=self.rule_type,
            band=band,
            score=score,
            details={
                "check_type": "egress_window",
                "space_name": space_name,
                "storey": storey_name,
                "window_count": window_count,
                "best_window": best,
                "thresholds": thresholds,
                "checks": checks,
                "passes": passes,
                "code_reference": "CODE 9.9 (emergency escape and rescue opening)",
            },
            status=status,
            element_id=guid,
            action=action,
        )

    def evaluate(
        self,
        element: Any,
        *,
        context: RuleEvaluationContext | RuleEvaluationRequest | None = None,
        rules: CompiledRuleset | None = None,
    ) -> RuleEvaluationResult:
        """Evaluate an egress check candidate (space or storey record) against building code limits."""
        data = element if isinstance(element, dict) else getattr(element, "__dict__", {})
        resolved_rules = _resolve_rules_arg(rules, context, self._compiled_ruleset)
        max_dist = self._get_max_travel_distance(resolved_rules)
        min_exits = self._get_min_exits_per_floor(resolved_rules)

        guid = str(data.get("space_guid") or data.get("guid") or data.get("id") or "UNKNOWN")
        space_name = str(data.get("space_name") or data.get("name") or "Unnamed Space")
        storey_name = str(data.get("storey_name") or data.get("storey") or "—")

        # Check if evaluating an emergency-escape-and-rescue window record
        if data.get("check") == "egress_window_opening" or "best_window" in data:
            return self._evaluate_egress_window(
                data, guid, space_name, storey_name, rules=resolved_rules
            )

        # Check if evaluating an exit count record
        if "exit_count" in data:
            count = int(data.get("exit_count", 0))
            if min_exits is None:
                return RuleEvaluationResult(
                    rule_type=self.rule_type,
                    band=None,
                    score=0.0,
                    details={
                        "check_type": "exit_count",
                        "reason_code": "threshold_missing",
                        "storey": storey_name,
                        "exit_count": count,
                        "required_min": None,
                        "passes": None,
                        "code_reference": "CODE 9.9.4.1",
                    },
                    status="NOT_ASSESSED",
                    element_id=guid,
                    action="No rule was found for minimum exits per storey",
                )
            passes = count >= min_exits
            band = "Low" if passes else "High"
            score = 0.0 if passes else 0.8
            status = "PASS" if passes else "FAIL"
            return RuleEvaluationResult(
                rule_type=self.rule_type,
                band=band,
                score=score,
                details={
                    "check_type": "exit_count",
                    "storey": storey_name,
                    "exit_count": count,
                    "required_min": min_exits,
                    "passes": passes,
                    "code_reference": "CODE 9.9.4.1",
                },
                status=status,
                element_id=guid,
                action="Provide at least one compliant exterior exit" if not passes else "Compliant",
            )

        # Evaluating a travel distance record
        travel_m = data.get("travel_distance_m")
        no_path = bool(data.get("no_path", False)) or travel_m is None

        if max_dist is None:
            return RuleEvaluationResult(
                rule_type=self.rule_type,
                band=None,
                score=0.0,
                details={
                    "check_type": "travel_distance",
                    "reason_code": "threshold_missing",
                    "space_name": space_name,
                    "storey": storey_name,
                    "travel_distance_m": travel_m,
                    "required_max_m": None,
                    "nearest_exit": data.get("nearest_exit"),
                    "no_path": no_path,
                    "passes": None,
                    "code_reference": "CODE 9.9.10.1",
                },
                status="NOT_ASSESSED",
                element_id=guid,
                action="No rule was found for maximum egress travel distance",
            )
        elif no_path:
            passes = False
            band = "Critical"
            score = 1.0
            status = "FAIL"
            action = "No path from space to exterior exit; verify door boundaries and egress corridors"
        else:
            travel_val = float(travel_m)
            passes = travel_val <= max_dist
            if passes:
                band = "Low"
                score = round(travel_val / max_dist * 0.25, 3)
                status = "PASS"
                action = "Compliant"
            else:
                band = "High"
                score = round(min(1.0, 0.5 + (travel_val - max_dist) / max_dist), 3)
                status = "FAIL"
                action = f"Travel distance ({travel_val:.1f} m) exceeds maximum allowable limit ({max_dist:.1f} m)"

        return RuleEvaluationResult(
            rule_type=self.rule_type,
            band=band,
            score=score,
            details={
                "check_type": "travel_distance",
                "space_name": space_name,
                "storey": storey_name,
                "travel_distance_m": travel_m,
                "required_max_m": max_dist,
                "nearest_exit": data.get("nearest_exit"),
                "no_path": no_path,
                "passes": passes,
                "code_reference": "CODE 9.9.10.1",
            },
            status=status,
            element_id=guid,
            action=action,
        )


class SpatialDaylightEngine(RuleEvaluator):
    """Spatial daylighting and boundary evaluation engine conforming to RuleEvaluator."""

    def __init__(
        self,
        *,
        rules_service: RuleService | None = None,
        rules: CompiledRuleset | None = None,
    ) -> None:
        """Initialize with optional compiled ruleset or legacy rules_service."""
        self.rule_type = "ARCH-SPATIAL-001"
        self._rules_service = rules_service
        self._compiled_ruleset = rules

    def _get_min_daylight_ratio(self, rules: CompiledRuleset | None = None) -> float | None:
        """Resolve minimum daylight ratio from CompiledRuleset or legacy rules_service."""
        if rules is not None:
            t = rules.get_threshold("spatial.min_daylight_ratio")
            if t is not None and 0.0 < float(t.value) <= 1.0:
                return float(t.value)
            return None
        if self._rules_service is None:
            return None
        try:
            for r in self._rules_service.list_by_ruleset("BUILDING-CODE-PART9"):
                ref = str(r.get("reference") or "")
                prop = str(r.get("property_name") or "")
                unit = str(r.get("unit") or "").lower()
                if "9.7.2.3" in ref or prop == "DaylightRatio" or (unit == "ratio" and "9.7.2" in ref):
                    val = r.get("check_value")
                    if val is not None and 0.0 < float(val) <= 1.0:
                        return float(val)
        except Exception:
            logger.exception("Could not resolve min daylight ratio threshold (ref 9.7.2.3)")
        return None

    def _get_min_fire_rating(self, rules: CompiledRuleset | None = None) -> float | None:
        """Resolve party-wall fire separation rating from CompiledRuleset or legacy rules_service."""
        if rules is not None:
            t = rules.get_threshold("spatial.min_fire_rating")
            if t is not None and float(t.value) > 1.0:
                return float(t.value)
            return None
        if self._rules_service is None:
            return None
        try:
            for r in self._rules_service.list_by_ruleset("BUILDING-CODE-PART9"):
                if "9.10.9" in str(r.get("reference") or "") and str(r.get("target_ifc_class") or "") == "IfcWall":
                    val = r.get("check_value")
                    if val is not None and float(val) > 1.0:
                        return float(val)
        except Exception:
            logger.exception("Could not resolve min fire separation rating threshold (ref 9.10.9)")
        return None

    def evaluate(
        self,
        element: Any,
        *,
        context: RuleEvaluationContext | RuleEvaluationRequest | None = None,
        rules: CompiledRuleset | None = None,
    ) -> RuleEvaluationResult:
        """Evaluate a spatial daylight or party-wall record against building code limits."""
        data = element if isinstance(element, dict) else getattr(element, "__dict__", {})
        resolved_rules = _resolve_rules_arg(rules, context, self._compiled_ruleset)
        min_ratio = self._get_min_daylight_ratio(resolved_rules)
        min_fire = self._get_min_fire_rating(resolved_rules)

        guid = str(data.get("space_guid") or data.get("wall_guid") or data.get("guid") or "UNKNOWN")

        # Check if evaluating party wall fire separation
        if "fire_rating_min" in data or "wall_guid" in data:
            wall_name = str(data.get("wall_name") or "Unnamed Party Wall")
            numeric_rating = data.get("fire_rating_min")
            missing = data.get("missing_rating") or numeric_rating is None

            if missing:
                passes = False
                band = "High"
                score = 0.75
                status = "FAIL"
                action = "Declare FireRating property on party wall"
            elif min_fire is None:
                passes = None
                band = None
                score = 0.0
                status = "NOT_ASSESSED"
                action = "No rule was found for party-wall fire rating"
            else:
                rating_val = float(numeric_rating)
                passes = rating_val >= min_fire
                band = "Low" if passes else "High"
                score = 0.0 if passes else 0.75
                status = "PASS" if passes else "FAIL"
                action = "Compliant" if passes else f"Party wall fire rating ({rating_val} min) below {min_fire} min"

            return RuleEvaluationResult(
                rule_type=self.rule_type,
                band=band,
                score=score,
                details={
                    "check_type": "fire_separation",
                    "wall_name": wall_name,
                    "adjacent_spaces": data.get("adjacent_spaces", []),
                    "fire_rating_min": numeric_rating,
                    "required_min": min_fire,
                    "missing_rating": missing,
                    "passes": passes,
                    "code_reference": "CODE 9.10.9",
                },
                status=status,
                element_id=guid,
                action=action,
            )

        # Evaluating daylight ratio
        space_name = str(data.get("space_name") or "Unnamed Space")
        storey_name = str(data.get("storey_name") or "—")
        floor_area = float(data.get("floor_area_m2") or 0.0)
        window_area = float(data.get("total_window_area_m2") or 0.0)

        ratio = (window_area / floor_area) if floor_area > 0 else float(data.get("daylight_ratio") or 0.0)

        if min_ratio is None:
            passes = None
            band = None
            score = 0.0
            status = "NOT_ASSESSED"
            action = "No rule was found for daylight ratio"
        elif data.get("undetermined"):
            # The room's windows could not all be placed, so a shortfall here
            # is missing evidence, not a measured failure.
            passes = None
            band = None
            score = 0.0
            status = "NOT_ASSESSED"
            action = str(data.get("undetermined_reason") or "Window area for this room could not be determined")
        else:
            passes = ratio >= min_ratio
            if passes:
                band = "Low"
                score = 0.1
                status = "PASS"
                action = "Compliant"
            else:
                band = "Medium"
                score = round(min(1.0, 0.4 + (min_ratio - ratio) * 5), 3)
                status = "FAIL"
                action = f"Daylight ratio ({ratio:.3f}) below required minimum 1/{int(round(1 / min_ratio))} ({min_ratio:.2f})"

        return RuleEvaluationResult(
            rule_type=self.rule_type,
            band=band,
            score=score,
            details={
                "check_type": "daylight_ratio",
                "space_name": space_name,
                "storey": storey_name,
                "floor_area_m2": floor_area,
                "total_window_area_m2": window_area,
                "daylight_ratio": round(ratio, 4),
                "required_ratio": min_ratio,
                "passes": passes,
                "code_reference": "CODE 9.7.2",
            },
            status=status,
            element_id=guid,
            action=action,
        )
