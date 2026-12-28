from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, Optional, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field


@dataclass(frozen=True)
class Threshold:
    """Single numeric compliance threshold resolved from a compiled ruleset."""

    key: str
    value: float
    unit: str = ""
    reference: str = ""
    rule_id: str = ""


@dataclass(frozen=True)
class RuleRecord:
    """Immutable normalized rule record inside a CompiledRuleset."""

    rule_id: str
    mechanism: str = "CODE"
    target_ifc_class: str = ""
    property_name: str = ""
    operator: str = ">="
    check_value: Any = None
    unit: str = ""
    reference: str = ""


@dataclass(frozen=True)
class RoomGroup:
    """Which rooms belong together, decided by words in the room's name.

    ``except_words`` win over ``words``. ``otherwise`` answers for a name with neither.
    """

    words: tuple[str, ...] = ()
    except_words: tuple[str, ...] = ()
    otherwise: bool = False

    def includes(self, room_name: str | None) -> bool:
        name = (room_name or "").lower()
        if any(word in name for word in self.except_words):
            return False
        return self.otherwise or any(word in name for word in self.words)


@dataclass(frozen=True)
class RoomVocabulary:
    """How a language and code name rooms. Empty by default: core knows no room words."""

    types: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    groups: Mapping[str, RoomGroup] = field(default_factory=dict)


@dataclass(frozen=True)
class CompiledRuleset:
    """Immutable, digest-stamped ruleset passed into pure core engines."""

    jurisdiction: str
    ruleset_id: str
    thresholds: Mapping[str, Threshold] = field(default_factory=dict)
    rules: tuple[RuleRecord, ...] = ()
    rooms: RoomVocabulary = field(default_factory=RoomVocabulary)
    window_openings: Mapping[str, tuple[float, float]] = field(default_factory=dict)
    digest: str = ""

    def __post_init__(self) -> None:
        if not self.digest:
            object.__setattr__(self, "digest", self.compute_digest())

    def compute_digest(self) -> str:
        """SHA-256 of everything here that can change a result."""
        payload = {
            "jurisdiction": self.jurisdiction,
            "ruleset_id": self.ruleset_id,
            "thresholds": {
                k: {
                    "value": t.value,
                    "unit": t.unit,
                    "reference": t.reference,
                    "rule_id": t.rule_id,
                }
                for k, t in sorted(self.thresholds.items())
            },
            "rules": [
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
                for r in self.rules
            ],
            "room_types": {name: list(phrases) for name, phrases in self.rooms.types.items()},
            "room_groups": {name: asdict(group) for name, group in self.rooms.groups.items()},
            "window_openings": {kind: list(shares) for kind, shares in self.window_openings.items()},
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def get_threshold(self, key: str) -> Threshold | None:
        """Return Threshold for semantic key, or None if not configured."""
        return self.thresholds.get(key)

    def value(self, key: str) -> float | None:
        """The number for a limit, or None if this ruleset does not set it."""
        limit = self.thresholds.get(key)
        return None if limit is None else limit.value

    def reference(self, key: str) -> str:
        """Where a limit comes from, for reports."""
        limit = self.thresholds.get(key)
        return limit.reference if limit else ""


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

    def get(self, item: str, default: Any = None) -> Any:
        """Allow dictionary-style .get() access for backward compatibility."""
        if hasattr(self, item):
            return getattr(self, item)
        return self.__dict__.get(item, default)

    def __contains__(self, item: object) -> bool:
        """Support 'in' operator for backward compatibility."""
        return isinstance(item, str) and (hasattr(self, item) or item in self.__dict__)

    def keys(self):
        """Return dictionary keys for dictionary-style unpacking and inspection."""
        base_keys = {
            "rule_type",
            "band",
            "score",
            "details",
            "status",
            "element_id",
            "mitigation",
            "action",
            "raw_result",
        }
        return base_keys.union(self.__dict__.keys())

    def __eq__(self, other: object) -> bool:
        """Support equality check against dictionaries for backward compatibility."""
        if isinstance(other, dict):
            return all(self.get(k) == v for k, v in other.items())
        return super().__eq__(other)

    def to_dict(self) -> dict[str, Any]:
        """Serialize result to a standard dictionary."""
        return self.model_dump()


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
        rules: CompiledRuleset | None = None,
    ) -> RuleEvaluationResult | dict[str, Any]: ...
