from typing import Any, cast

import z3

from flamapy.core.models import VariabilityModel
from flamapy.core.operations import Operation
from flamapy.metamodels.z3_metamodel.models import Z3Model
from flamapy.metamodels.z3_metamodel.operations.impossible_formulas import impossible_formulas


class Z3Backbone(Operation):

    def __init__(self) -> None:
        self._result: dict[str, list[Any]] = {"core": [], "dead": []}

    def get_backbone(self) -> dict[str, list[Any]]:
        return self.get_result()

    def get_result(self) -> dict[str, list[Any]]:
        return self._result

    def execute(self, model: VariabilityModel) -> 'Z3Backbone':
        z3_model = cast(Z3Model, model)
        self._result = get_backbone(z3_model)
        return self


def get_backbone(model: Z3Model) -> dict[str, list[Any]]:
    """Core and dead features: those that no configuration deselects, or selects.

    An unsatisfiable model has no core features and every feature dead, as in the SAT plugin.
    """
    literals = {}
    for name, info in model.features.items():
        literals[name, "core"] = z3.Not(info.sel)
        literals[name, "dead"] = info.sel
    impossible = impossible_formulas(model, literals)
    if len(impossible) == len(literals):  # no configurations
        return {"core": [], "dead": list(model.features.keys())}
    result: dict[str, list[Any]] = {"core": [], "dead": []}
    for name, kind in impossible:
        result[kind].append(name)
    return result
