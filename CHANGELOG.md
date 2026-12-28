# Changelog

## Unreleased

- Rules, limits, room words and window opening factors now come from rule packs. See `compile_ruleset` and `LIMITS`.
- `IFCReader` takes the compiled ruleset. Egress, daylight, fire separation and escape window checks work again; they had returned nothing since the platform imports were removed.
- The garage separation check no longer has fixed 30 and 20 minute limits.
- A room with no route to an exit is reported as not assessed instead of failed.
- Repairing a model no longer adds invented property values.
- Removed: `rules_service` arguments, `ROOM_TYPES`, `ROOM_TYPE_KEYWORDS`, `CODE_TO_IFC_MAP`. Pass the words you need.
