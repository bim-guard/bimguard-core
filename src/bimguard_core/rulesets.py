"""Turn rule packs into the immutable ruleset the engines run.

A rule pack is plain data. Core never ships one. It may contain:

``rules``
    A list of rules, each with a reference, target class, property and operator.
``limits``
    Values for the quantities in :data:`LIMITS`. A limit is given directly
    (``{"value": 30, "unit": "m", "reference": "..."}``) or taken from one of the
    pack's rules (``{"rule": {"reference": "..."}}``), so that editing the rule
    changes the limit.
``rooms``
    How this language and code name rooms: ``types`` maps a room type to its
    phrases, and ``groups`` says which rooms count as, for example, habitable.
``window_openings``
    How much of a window's width and height is clear when it is open, for each
    IFC operation type.

A pack for another code, country or language needs no change to this package.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from bimguard_core.contracts import (
    CompiledRuleset,
    RoomGroup,
    RoomVocabulary,
    RuleRecord,
    Threshold,
)

#: Every limit the built-in checks can use, with the unit it must be given in.
LIMITS: dict[str, str] = {
    "egress.max_travel_distance": "m",
    "egress.min_exits_per_floor": "count",
    "egress.window.clear_area_m2": "m2",
    "egress.window.clear_width_mm": "mm",
    "egress.window.clear_height_mm": "mm",
    "egress.window.max_sill_height_mm": "mm",
    "spatial.min_daylight_ratio": "ratio",
    "spatial.min_fire_rating": "min",
    "garage.min_wall_fire_rating": "min",
    "garage.min_door_fire_rating": "min",
}

#: Room groups the built-in checks ask about.
ROOM_GROUPS = ("habitable", "sleeping", "garage")

_SPELLINGS = {
    "reference": ("reference", "ref"),
    "target_ifc_class": ("target_ifc_class", "target"),
}


class RulesetError(ValueError):
    """A rule pack that cannot be used, with the reason."""


def _field(rule: Mapping[str, Any], name: str) -> Any:
    return next((rule[key] for key in _SPELLINGS.get(name, (name,)) if rule.get(key) not in (None, "")), None)


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _limit(key: str, spec: Mapping[str, Any], rules: list[Mapping[str, Any]]) -> Threshold | None:
    """Resolve one limit. None when the rule it points to is gone or has no number."""
    if key not in LIMITS:
        raise RulesetError(f"Unknown limit {key!r}. Known limits: {', '.join(LIMITS)}.")
    if "rule" in spec:
        wanted = spec["rule"]
        found = [r for r in rules if all(str(_field(r, name)) == str(value) for name, value in wanted.items())]
        if len(found) > 1:
            raise RulesetError(f"Limit {key!r} matches {len(found)} rules; it must match one.")
        if not found:
            return None
        value, unit = _number(_field(found[0], "check_value")), str(_field(found[0], "unit") or LIMITS[key])
        reference = str(_field(found[0], "reference") or "")
    else:
        value, unit, reference = _number(spec.get("value")), str(spec.get("unit") or ""), str(spec.get("reference") or "")
    if value is None:
        return None
    if unit != LIMITS[key]:
        raise RulesetError(f"Limit {key!r} must be given in {LIMITS[key]!r}, not {unit!r}.")
    if LIMITS[key] == "ratio" and not 0 < value <= 1:
        raise RulesetError(f"Limit {key!r} is a ratio, so it must be above 0 and at most 1, not {value}.")
    return Threshold(key=key, value=value, unit=unit, reference=reference, rule_id=reference)


def _merge(into: dict[str, Any], new: Mapping[str, Any], what: str) -> None:
    for key, value in new.items():
        if key in into and into[key] != value:
            raise RulesetError(f"Two packs define {what} {key!r} differently. Choose one of them.")
        into[key] = value


def compile_ruleset(
    packs: Iterable[Mapping[str, Any]],
    *,
    rules: Mapping[str, Iterable[Mapping[str, Any]]] | None = None,
) -> CompiledRuleset:
    """Combine packs into one ruleset.

    ``rules`` replaces the rules of a pack, by ruleset id. Pass it when rules are
    edited after import, for example in a database.

    Raises RulesetError when a pack is wrong, or when two packs disagree.
    """
    ids: list[str] = []
    jurisdictions: list[str] = []
    thresholds: dict[str, Threshold] = {}
    types: dict[str, tuple[str, ...]] = {}
    groups: dict[str, RoomGroup] = {}
    openings: dict[str, tuple[float, float]] = {}
    records: list[RuleRecord] = []

    for pack in packs:
        ruleset_id = str(pack.get("ruleset_id") or "")
        if ruleset_id:
            ids.append(ruleset_id)
        if pack.get("jurisdiction") and pack["jurisdiction"] not in jurisdictions:
            jurisdictions.append(pack["jurisdiction"])
        own = list((rules or {}).get(ruleset_id, pack.get("rules", ())))
        records += [
            RuleRecord(
                rule_id=str(rule.get("rule_id") or _field(rule, "reference") or ""),
                mechanism=str(rule.get("mechanism") or pack.get("mechanism") or ""),
                target_ifc_class=str(_field(rule, "target_ifc_class") or ""),
                property_name=str(rule.get("property_name") or ""),
                operator=str(rule.get("operator") or ""),
                check_value=rule.get("check_value"),
                unit=str(rule.get("unit") or ""),
                reference=str(_field(rule, "reference") or ""),
            )
            for rule in own
        ]
        limits = {key: _limit(key, spec, own) for key, spec in pack.get("limits", {}).items()}
        _merge(thresholds, {key: limit for key, limit in limits.items() if limit}, "limit")
        rooms = pack.get("rooms", {})
        _merge(types, {name: tuple(phrases) for name, phrases in rooms.get("types", {}).items()}, "room type")
        _merge(
            groups,
            {
                name: RoomGroup(
                    words=tuple(group.get("words", ())),
                    except_words=tuple(group.get("except_words", ())),
                    otherwise=bool(group.get("otherwise", False)),
                )
                for name, group in rooms.get("groups", {}).items()
            },
            "room group",
        )
        _merge(
            openings,
            {
                kind.upper().replace("_", ""): (float(width), float(height))
                for kind, (width, height) in pack.get("window_openings", {}).items()
            },
            "window opening",
        )

    return CompiledRuleset(
        jurisdiction="+".join(jurisdictions),
        ruleset_id="+".join(ids),
        thresholds=thresholds,
        rules=tuple(records),
        rooms=RoomVocabulary(types=types, groups=groups),
        window_openings=openings,
    )
