from flamapy.core.manifest import OperationCapability, PluginManifest
from flamapy.core.models.language_level import LanguageLevel, MajorLevel, MinorLevel

# The SMT backend for typed/attributed feature models (TYPE major level).
# Costs are estimated milliseconds from the 2026-12-20 calibration: 1,597 models (the SoSyM
# benchmark corpus plus betty synthetic models, 3-18,616 features) on Linux, 300 s cap per step.
# Each value is the 90th percentile of its size bin, counting a failure as the cap, and never
# decreases with the size; the failure curves give the share of the bin that did not finish.
# Listing or counting configurations enumerates the solver's models one by one.
MANIFEST = PluginManifest(
    name='z3',
    calibration='2026-12-20',
    extension='z3',
    supported_level=LanguageLevel(MajorLevel.TYPE, {
        MinorLevel.STRING_CONSTRAINTS, MinorLevel.AGGREGATE_FUNCTION,
        MinorLevel.GROUP_CARDINALITY}),
    transformation_cost_curve=((25, 14), (50, 20), (100, 24), (200, 38), (500, 76), (2000, 450),
                               (5000, 500), (10000, 1200), (18616, 28000)),
    transformation_failure_curve=((500, 0.0), (18616, 0.02)),
    operations={
        'satisfiable': OperationCapability(
            cost_curve=((25, 2), (50, 3), (100, 4), (200, 7), (500, 28), (1000, 92), (2000, 110),
                        (5000, 220), (10000, 680), (18616, 2100))),
        'satisfiable_configuration': OperationCapability(
            cost_curve=((50, 2), (100, 3), (200, 5), (500, 15), (1000, 34), (2000, 41),
                        (5000, 79), (10000, 190), (18616, 710))),
        'core_features': OperationCapability(
            cost_curve=((25, 2), (50, 3), (100, 4), (200, 12), (500, 22), (2000, 180),
                        (5000, 300), (10000, 600), (18616, 4600))),
        'dead_features': OperationCapability(
            cost_curve=((25, 2), (50, 3), (100, 4), (200, 12), (500, 22), (2000, 180),
                        (5000, 300), (10000, 610), (18616, 4600))),
        'false_optional_features': OperationCapability(
            cost_curve=((25, 2), (50, 5), (100, 9), (200, 22), (500, 150), (2000, 370),
                        (5000, 3500), (10000, 24000), (18616, 300000)),
            failure_curve=((10000, 0.0), (18616, 0.8))),
        'configurations_number': OperationCapability(
            max_features=30, cost_curve=((25, 3500), (30, 300000)),
            failure_curve=((25, 0.02), (30, 0.48))),
        'configurations': OperationCapability(max_features=30, cost=900),
        'feature_bounds': OperationCapability(),
        'all_feature_bounds': OperationCapability(),
        # Single- and multi-objective (Pareto) optimization over typed attributes.
        'attribute_optimization': OperationCapability(),
    },
)
