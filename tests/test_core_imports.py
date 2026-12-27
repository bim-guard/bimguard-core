from bimguard_core import (
    EgressAnalysisEngine,
    GraphTopologyEngine,
    RuleEvaluator,
    ShaclComplianceEngine,
    SpatialDaylightEngine,
)
from bimguard_core.nlp_annotation import DeonticExtractor, DimensionExtractor


def test_engines_implement_protocol():
    for cls in (EgressAnalysisEngine, SpatialDaylightEngine, GraphTopologyEngine, ShaclComplianceEngine):
        instance = cls()
        assert isinstance(instance, RuleEvaluator)
        assert instance.rule_type


def test_nlp_annotation_primitives():
    deontic = DeonticExtractor().extract("Exit doors shall have a clear width of not less than 810 mm.")
    assert deontic is not None
    dims = DimensionExtractor().extract("Clear width shall be not less than 810 mm.")
    assert dims
