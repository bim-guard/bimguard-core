from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, Field


class RuleEvaluationRequest(BaseModel):
    rule_id: str = ""
    rule_type: str = ""
    rule: dict[str, Any] = Field(default_factory=dict)
    element: dict[str, Any] = Field(default_factory=dict)
    model_context: dict[str, Any] = Field(default_factory=dict)


class RuleEvaluationResult(BaseModel):
    passed: bool = True
    rule_id: str = ""
    rule_type: str = ""
    status: str = "PASS"
    message: str = ""
    measured_value: Any = None
    expected_value: Any = None
    evidence: dict[str, Any] = Field(default_factory=dict)


@dataclass(frozen=True)
class RuleEvaluationContext:
    rule_type: str
    element: Any
    metadata: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class RuleEvaluator(Protocol):
    rule_type: str

    def evaluate(
        self,
        element: Any,
        *,
        context: RuleEvaluationContext | RuleEvaluationRequest | None = None,
    ) -> RuleEvaluationResult | dict[str, Any]: ...
