from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field


class RuleEvaluationRequest(BaseModel):
    """Typed request payload for evaluating an element against a physics/compliance engine."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    rule_type: str = Field(..., description="Target rule code (e.g. ARCH-EGRESS-001, ARCH-SPATIAL-001)")
    element: Any = Field(..., description="Target IFC element, element pair, or dictionary data")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Contextual evaluation metadata")


class RuleEvaluationResult(BaseModel):
    """Typed result payload produced by an engine implementing RuleEvaluator."""

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="allow")

    rule_type: str = Field(..., description="Evaluated rule identifier")
    band: Optional[str] = Field(None, description="Assessed risk band (Low, Medium, High, Critical)")
    score: float = Field(0.0, description="Calculated composite risk score [0.0, 1.0]")
    details: dict[str, Any] = Field(default_factory=dict, description="Mechanism-specific engineering metrics")
    status: str = Field(
        "PASS",
        description="Compliance status: PASS, FAIL, NOT_ASSESSED, or NOT_APPLICABLE (outside rule scope)",
    )
    element_id: Optional[str] = Field(None, description="GlobalId or identifier of the evaluated element")
    mitigation: Optional[str] = Field(None, description="Remediation guidance")
    action: Optional[str] = Field(None, description="Operational compliance action")
    raw_result: Optional[Any] = Field(None, description="Underlying physics engine result dataclass instance")

    def __getitem__(self, item: str) -> Any:
        """Allow dictionary-style subscripting for backward compatibility."""
        if hasattr(self, item):
            return getattr(self, item)
        if item in self.__dict__:
            return self.__dict__[item]
        raise KeyError(item)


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
