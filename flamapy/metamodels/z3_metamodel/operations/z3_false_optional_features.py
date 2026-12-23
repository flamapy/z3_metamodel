import logging
from typing import Any, cast

import z3

from flamapy.core.models import VariabilityModel
from flamapy.core.operations import FalseOptionalFeatures
from flamapy.core.exceptions import FlamaException
from flamapy.metamodels.fm_metamodel.models import Feature, FeatureModel
from flamapy.metamodels.z3_metamodel.models import Z3Model
from flamapy.metamodels.z3_metamodel.operations.impossible_formulas import impossible_formulas


LOGGER = logging.getLogger('Z3FalseOptionalFeatures')


class Z3FalseOptionalFeatures(FalseOptionalFeatures):

    def __init__(self) -> None:
        self._result: list[Any] = []

    def get_false_optional_features(self) -> list[Any]:
        return self.get_result()

    def get_result(self) -> list[Any]:
        return self._result

    def execute(self, model: VariabilityModel) -> 'Z3FalseOptionalFeatures':
        z3_model = cast(Z3Model, model)
        original_model = getattr(model, 'original_model', None)
        if original_model is None:
            raise FlamaException("The transformation didn't attach the source model, "
                                 "which is required for this operation.")
        feature_model = cast(FeatureModel, original_model)
        self._result = get_false_optional_features(z3_model, feature_model)
        return self


def _selection(model: Z3Model, feature: Feature) -> z3.BoolRef:
    info = model.features.get(feature.name)
    if info is None:
        raise FlamaException(f'Unsupported feature: {feature.name}')
    return info.sel


def get_false_optional_features(model: Z3Model, feature_model: FeatureModel) -> list[Any]:
    """The optional features that no configuration leaves out while selecting their parent.
    Without configurations, that is every optional feature."""
    return impossible_formulas(model, {
        feature.name: z3.And(_selection(model, feature.get_parent()),
                             z3.Not(_selection(model, feature)))
        for feature in feature_model.get_features()
        if not feature.is_root() and not feature.is_mandatory()})
