import logging
from typing import Any, cast, Optional

import z3

from flamapy.core.exceptions import FlamaException
from flamapy.core.models import VariabilityModel
from flamapy.core.operations import Configurations
from flamapy.metamodels.configuration_metamodel.models import Configuration
from flamapy.metamodels.z3_metamodel.models import Z3Model
from flamapy.metamodels.z3_metamodel.operations.unlimited_values import (
    UnlimitedValues, why_infinite
)
from flamapy.metamodels.fm_metamodel.models import FeatureType


LOGGER = logging.getLogger(__name__)


class Z3Configurations(Configurations):
    """Compute all solutions of a z3 model.

    It raises a FlamaException when they are infinite.
    """

    def __init__(self) -> None:
        self._result: list[Configuration] = []
        self._partial_configuration: Optional[Configuration] = None

    def set_partial_configuration(self, configuration: Optional[Configuration]) -> None:
        self._partial_configuration = configuration

    def get_result(self) -> list[Configuration]:
        return self._result

    def get_configurations(self) -> list[Configuration]:
        return self.get_result()

    def execute(self, model: VariabilityModel) -> 'Z3Configurations':
        z3_model = cast(Z3Model, model)
        self._result = configurations(z3_model, self._partial_configuration)
        return self


def _extract_feature_value(feature: str,
                           feature_info: Any,
                           m: z3.ModelRef,
                           block: list[Any]) -> Any:
    """Extract the value of a feature from a Z3 model, appending blocking clauses."""
    sel = feature_info.sel
    selected = m.evaluate(sel, model_completion=True)
    block.append(sel != selected)
    if feature_info.ftype == FeatureType.BOOLEAN:
        return z3.is_true(selected)
    if z3.is_true(selected):
        val_expr = feature_info.val
        if val_expr is None:
            raise ValueError(f'Feature {feature} has no value expression.')
        value = m.evaluate(val_expr, model_completion=True)
        block.append(val_expr != value)
        if feature_info.ftype == FeatureType.INTEGER:
            return value.as_long()
        if feature_info.ftype == FeatureType.REAL:
            return value.as_decimal(Z3Model.DEFAULT_PRECISION)
        if feature_info.ftype == FeatureType.STRING:
            return value.as_string()
    return False


def configurations(model: Z3Model,
                   partial_configuration: Optional[Configuration] = None) -> list[Configuration]:
    solver = z3.Solver(ctx=model.ctx)

    # 1. Add the model constraints to the solver
    solver.add(model.constraints)

    # 2. Create constraints for the given partial configuration (if any)
    if partial_configuration is not None:
        if partial_configuration.is_full:
            LOGGER.warning("Full configuration provided.")
            return []  # Full configuration provided
        partial_configuration.check_elements(model.features)
        config_constraints = []
        for feature_name, feature_value in partial_configuration.elements.items():
            feature_info = model.features[feature_name]
            constraints = Z3Model.create_feature_constraints(feature_value,
                                                             feature_info,
                                                             model.ctx)
            config_constraints.extend(constraints)
        solver.add(config_constraints)

    # 3. Infinite solutions cannot be enumerated
    unlimited_values = UnlimitedValues(list(solver.assertions()), list(model.features.values()),
                                       model.ctx)
    unlimited = unlimited_values.without_limits()
    if unlimited is not None:
        raise FlamaException(why_infinite(unlimited))

    # 4. Enumerate all solutions
    configurations = []
    while solver.check() == z3.sat:
        m = solver.model()
        unlimited = unlimited_values.around(m)
        if unlimited is not None:
            raise FlamaException(why_infinite(unlimited))
        config_elements = {}
        block: list[Any] = []
        for feature, feature_info in model.features.items():
            config_elements[feature] = _extract_feature_value(feature, feature_info, m, block)
        configurations.append(Configuration(config_elements))
        solver.add(z3.Or(block))  # block this solution
    return configurations
