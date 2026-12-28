# bimguard-core

Framework-agnostic OpenBIM compliance engines, IFC readers, and building-code NLP annotation primitives for Python (`Apache-2.0`).

## Included Modules

- **`bimguard_core.engines`**:
  - `EgressAnalysisEngine` (`ARCH-EGRESS-001`)
  - `SpatialDaylightEngine` (`ARCH-SPATIAL-001`)
  - `ShaclComplianceEngine` (`CODE-SHACL`)
  - `GraphTopologyEngine` (`GRAPH-TOPOLOGY-001`)
- **`bimguard_core.ifc_reader`**: IfcOpenShell `0.9+` spatial, egress, stair, room, BOT/RDF, and IFC quality-check modules.
- **`bimguard_core.nlp_annotation`**: Deterministic building-code deontic, condition, dimension, cross-reference, and DocLang XML annotation primitives.

## Installation

```bash
pip install bimguard-core
```

## Rules are data, and you bring them

This package holds the engine only. It contains no building code, limit or room word. You supply them as a **rule pack**, a plain dictionary you can keep in JSON:

```python
import json
from bimguard_core import compile_ruleset
from bimguard_core.ifc_reader import IFCReader

pack = json.load(open("my-code.json"))
reader = IFCReader("model.ifc", compile_ruleset([pack]))

reader.extract_egress_checks()                  # exits, travel distance
reader.extract_spatial_checks()                 # daylight, fire separation, garages, escape windows
reader.extract_for_compliance(pack["rules"])    # the property each rule asks about
```

| Part of a pack | What it does |
| --- | --- |
| `rules` | Property rules: reference, target class, property, operator, value |
| `limits` | Values for the built-in checks. `bimguard_core.LIMITS` lists them with their units. A limit is a number, or points to one of the rules |
| `rooms` | Words that identify room types, and which rooms count as habitable, sleeping or garage |
| `window_openings` | The share of a window that is clear when open, for each IFC operation type |

Combine packs to separate a language from a code: `compile_ruleset([code, english])`. Packs that disagree are refused. A check without a limit reports that no rule was found; it never uses a default.

`tests/sample.py` has a small working pack.

## License & Attribution

Licensed under **Apache-2.0** (see [`LICENSE`](./LICENSE) and [`NOTICE`](./NOTICE)).
For the full ISO 19650 CDE + Svelte 5 + FastAPI platform, see [`bim-guard/bim-guard`](https://github.com/bim-guard/bim-guard).
