"""BIMGUARD AI — SHACL-based semantic compliance engine.

Implements the RuleEvaluator protocol for DB-authored rules that are more
naturally expressed as W3C SHACL shapes (`app.modules.rule_builder.shacl_generator`)
run against a BOT graph (`app.modules.ifc_reader.bot_graph`) than as the
existing per-element operator/threshold comparator path. This is the
"hybrid" bridge from the ontology-integration proposal: geometry stays
computed by the existing pure-Python engines (`ifc_geometry.py`,
`ifc_egress.py`, `ifc_stair.py`) and is written onto the graph
as literals (`bot_graph.enrich_literal`); this engine only validates the
resulting graph.

Unlike the single-element engines in `bimguard_arch_engine.py`, `element`
here is the whole model's BOT data graph -- SHACL validates a graph, not one
element at a time -- matching the whole-graph style `EgressAnalysisEngine`
already uses for building-wide checks.
"""

from __future__ import annotations

from typing import Any

from pyshacl import validate as pyshacl_validate
from rdflib import Graph

from bimguard_core._helpers.logging import get_logger
from bimguard_core._helpers.shacl_generator import compile_shapes
from bimguard_core.contracts import (
    CompiledRuleset,
    RuleEvaluationContext,
    RuleEvaluationRequest,
    RuleEvaluationResult,
    RuleEvaluator,
)

logger = get_logger(__name__)


class ShaclComplianceEngine(RuleEvaluator):
    """Validates a BOT data graph against compiled SHACL shapes."""

    def __init__(
        self,
        *,
        rules_service: Any | None = None,
        rules: CompiledRuleset | None = None,
    ) -> None:
        self.rule_type = "CODE-SHACL"
        self._rules_service = rules_service
        self._compiled_ruleset = rules

    def compile_shapes_for_ruleset(self, ruleset_id: str) -> Graph:
        """Compile SHACL-eligible rules from injected rules_service or CompiledRuleset."""
        if self._compiled_ruleset is not None:
            raw_rules = [
                {
                    "rule_id": r.rule_id,
                    "mechanism": r.mechanism,
                    "target_ifc_class": r.target_ifc_class,
                    "property_name": r.property_name,
                    "operator": r.operator,
                    "check_value": r.check_value,
                    "unit": r.unit,
                    "reference": r.reference,
                }
                for r in self._compiled_ruleset.rules
            ]
            return compile_shapes(raw_rules)
        if self._rules_service is None:
            return Graph()
        rules = self._rules_service.list_by_ruleset(ruleset_id)
        return compile_shapes(rules)

    def evaluate(
        self,
        element: Any,
        *,
        context: RuleEvaluationContext | RuleEvaluationRequest | None = None,
        rules: CompiledRuleset | None = None,
    ) -> RuleEvaluationResult:
        """Validate `element` (a BOT `rdflib.Graph`) against SHACL shapes.

        `context.metadata` (or `context` itself when a `RuleEvaluationRequest`)
        may carry a precompiled `shapes_graph`, or a `ruleset_id` to compile
        one from the DB. Neither present means there is nothing to check --
        that is NOT_ASSESSED, never a silent PASS.
        """
        data_graph = element
        metadata: dict = {}
        if isinstance(context, (RuleEvaluationRequest, RuleEvaluationContext)):
            metadata = context.metadata or {}

        shapes_graph = metadata.get("shapes_graph")
        ruleset_id = metadata.get("ruleset_id")
        active_rules = rules or self._compiled_ruleset

        if shapes_graph is None and active_rules is not None:
            raw_rules = [
                {
                    "rule_id": r.rule_id,
                    "mechanism": r.mechanism,
                    "target_ifc_class": r.target_ifc_class,
                    "property_name": r.property_name,
                    "operator": r.operator,
                    "check_value": r.check_value,
                    "unit": r.unit,
                    "reference": r.reference,
                }
                for r in active_rules.rules
            ]
            shapes_graph = compile_shapes(raw_rules)
            ruleset_id = ruleset_id or active_rules.ruleset_id

        if shapes_graph is None:
            if not ruleset_id:
                return RuleEvaluationResult(
                    rule_type=self.rule_type,
                    status="NOT_ASSESSED",
                    details={"reason": "No shapes_graph or ruleset_id supplied"},
                    action="Provide a compiled SHACL shapes graph or a ruleset_id to compile one",
                )
            shapes_graph = self.compile_shapes_for_ruleset(ruleset_id)

        if len(shapes_graph) == 0:
            return RuleEvaluationResult(
                rule_type=self.rule_type,
                status="NOT_ASSESSED",
                details={"reason": "No SHACL-eligible rules compiled for this ruleset", "ruleset_id": ruleset_id},
                action="No rule in this ruleset compiles to a SHACL shape",
            )

        import concurrent.futures

        def _run_validate():
            return pyshacl_validate(
                data_graph,
                shacl_graph=shapes_graph,
                advanced=True,
                inference="none",
            )
            
        # MTR-02: At least 20 shapes/second, minimum 10s
        timeout_seconds = max(10.0, len(shapes_graph) / 20.0)

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(_run_validate)
            try:
                conforms, results_graph, results_text = future.result(timeout=timeout_seconds)
            except concurrent.futures.TimeoutError:
                logger.error("SHACL evaluation timed out after %s seconds", timeout_seconds)
                return RuleEvaluationResult(
                    rule_type=self.rule_type,
                    status="NOT_ASSESSED",
                    details={"reason": "SHACL evaluation timed out", "timeout_seconds": timeout_seconds},
                    action="Simplify shapes or increase timeout",
                )

        return RuleEvaluationResult(
            rule_type=self.rule_type,
            status="PASS" if conforms else "FAIL",
            band=None if conforms else "High",
            score=0.0 if conforms else 1.0,
            details={"conforms": conforms, "results_text": results_text, "ruleset_id": ruleset_id},
            raw_result=results_graph,
        )
