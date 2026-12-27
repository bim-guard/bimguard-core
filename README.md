# bimguard-core

Framework-agnostic OpenBIM compliance engines, IFC readers, and building-code NLP annotation primitives for Python (`Apache-2.0`).

## Included Modules

- **`bimguard_core.engines`**:
  - `EgressAnalysisEngine` (`ARCH-EGRESS-001`)
  - `SpatialDaylightEngine` (`ARCH-SPATIAL-001`)
  - `ShaclComplianceEngine` (`CODE-SHACL`)
  - `GraphTopologyEngine` (`GRAPH-TOPOLOGY-001`)
- **`bimguard_core.ifc_reader`**: IfcOpenShell `0.9+` spatial, egress, stair, room, penetration, BOT/RDF, and IFC quality-check modules.
- **`bimguard_core.nlp_annotation`**: Deterministic building-code deontic, condition, dimension, cross-reference, IFC entity mapping, and DocLang XML annotation primitives.

## Installation

```bash
pip install bimguard-core
```

## License & Attribution

Licensed under **Apache-2.0** (see [`LICENSE`](./LICENSE) and [`NOTICE`](./NOTICE)).
For the full ISO 19650 CDE + Svelte 5 + FastAPI platform, see [`bim-guard/bim-guard`](https://github.com/bim-guard/bim-guard).
