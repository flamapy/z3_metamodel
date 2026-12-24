import logging
from typing import Any, cast, Optional

import z3

from flamapy.core.exceptions import InvalidInput
from flamapy.core.models import VariabilityModel
from flamapy.core.operations import Operation
from flamapy.core.operations.descriptor import OperationDescriptor, Input
from flamapy.metamodels.z3_metamodel.models import Z3Model
from flamapy.metamodels.fm_metamodel.models import FeatureType
from flamapy.metamodels.z3_metamodel.operations.solving import has_solution


LOGGER = logging.getLogger(__name__)


MAX_ANALYSIS_LENGTH_BOUND = 20  # Limit to 20 characters for String length analysis


class Z3FeatureBounds(Operation):
    """Computes the effective bounds (min/max) for numeric features,
    and the length bounds (min_len/max_len) for string features, with safety checks.
    """

    facade = OperationDescriptor(
        doc=(
            'Returns the value bounds for a specific typed attribute feature. The result\n'
            "dict contains 'min', 'max', and 'bounded' keys. Requires the z3 metamodel\n"
            'plugin.'
        ),
        returns='Union[None, Dict[str, Any]]',
        name='feature_bounds', operation='Z3FeatureBounds', default_backend='z3',
        inputs=(Input('variable_name', str, required=True, setter='set_variable_name'),),
    )

    def __init__(self) -> None:
        self._result: dict[str, Any] = {}
        self._variable_name: Optional[str] = None

    def set_variable_name(self, variable_name: str) -> None:
        """Sets the name of the variable (Feature) to analyze."""
        self._variable_name = variable_name

    def get_result(self) -> dict[str, Any]:
        """Returns a dictionary with the found bounds."""
        return self._result

    def execute(self, model: VariabilityModel) -> 'Z3FeatureBounds':
        if self._variable_name is None:
            raise InvalidInput('The variable to analyse is not set: use set_variable_name.')

        z3_model = cast(Z3Model, model)
        self._result = variable_bounds_logic(z3_model, self._variable_name)
        return self


def _get_value_from_z3_model(m: z3.ModelRef, var: z3.ExprRef, ftype: FeatureType) -> float | int:
    """Extrae el valor de una expresión Z3 y lo convierte a tipo Python."""
    return _to_number(m.evaluate(var, model_completion=True), ftype)


def _to_number(val: z3.ExprRef, ftype: FeatureType) -> float | int:
    if ftype == FeatureType.INTEGER:
        if z3.is_int_value(val):
            return val.as_long()
        return int(str(val))

    elif ftype == FeatureType.REAL:
        # Usa is_rational_value para la verificación de valores reales/racionales
        if z3.is_rational_value(val) or z3.is_algebraic_value(val):
            precision = getattr(Z3Model, 'DEFAULT_PRECISION', 6)
            return float(val.as_decimal(precision).rstrip('?'))
        return float(str(val))

    raise TypeError(f"Variable type {ftype} not numeric.")


def _find_bounds(model: Z3Model,
                 var: z3.ExprRef,
                 ftype: FeatureType) -> tuple[float | str, float | str]:
    """The lowest and the highest value of a number. A limit that is not reached, as in T < 5,
    is given by its value, 5."""
    solver = z3.Solver(ctx=model.ctx)
    solver.add(model.constraints)
    if not has_solution(solver):
        return "UNSAT", "UNSAT"
    return _find_bound(model, var, ftype, -1), _find_bound(model, var, ftype, 1)


def _find_bound(model: Z3Model, var: Any, ftype: FeatureType, sign: int) -> float | str:
    optimizer = z3.Optimize(ctx=model.ctx)
    optimizer.add(model.constraints)
    objective = optimizer.maximize(var) if sign > 0 else optimizer.minimize(var)
    if not has_solution(optimizer):
        return "ERROR"

    def is_exceeded(value: Any) -> bool:
        solver = z3.Solver(ctx=model.ctx)  # a new one: Z3 can do more in the first question
        solver.add(model.constraints)
        solver.add(var > value if sign > 0 else var < value)
        return has_solution(solver)

    # The exact value is the one to compare with: a rounded one has others beyond.
    best = optimizer.model().evaluate(var, model_completion=True)
    if not is_exceeded(best):
        return _to_number(best, ftype)
    # Perhaps there is a limit that is not reached. What the optimizer returns is a multiple of
    # infinity, plus a number, plus a multiple of epsilon. With products of variables the number
    # can be far from the limit, so there have to be values as near as the decimals given.
    infinity, limit, _ = (optimizer.upper_values(objective) if sign > 0
                          else optimizer.lower_values(objective))
    near = z3.Q(1, 10 ** Z3Model.DEFAULT_PRECISION, ctx=model.ctx)
    if infinity.as_long() == 0 and not is_exceeded(limit) and is_exceeded(limit - sign * near):
        return _to_number(limit, ftype)
    return sign * float('inf')


def _find_string_length_bounds_safe(model: Z3Model,
                                    str_var: z3.ExprRef) -> tuple[float | str, float | str, bool]:
    """
    Determina los límites de longitud de STRING con chequeo de seguridad.
    Retorna (min_len, max_len_reportado, was_capped).
    """
    len_var = z3.Length(str_var)
    was_capped = False

    # Búsqueda del Mínimo
    opt_min = z3.Optimize(ctx=model.ctx)
    opt_min.add(model.constraints)
    opt_min.minimize(len_var)
    min_bound: float | str = "ERROR"
    if has_solution(opt_min):
        min_bound = max(0, _get_value_from_z3_model(opt_min.model(), len_var, FeatureType.INTEGER))
    else:
        return "UNSAT", "UNSAT", False

    # Búsqueda del Máximo (APLICANDO EL LÍMITE)
    opt_max = z3.Optimize(ctx=model.ctx)
    opt_max.add(model.constraints)
    opt_max.add(len_var <= MAX_ANALYSIS_LENGTH_BOUND) # Restricción de seguridad
    opt_max.maximize(len_var)

    max_bound: float | str = "ERROR"

    if has_solution(opt_max):
        max_val_candidate = _get_value_from_z3_model(opt_max.model(), len_var, FeatureType.INTEGER)

        # PRUEBA DE ILIMITACIÓN: ¿Permite el modelo una longitud mayor al límite?
        test_unbounded_solver = z3.Solver(ctx=model.ctx)
        test_unbounded_solver.add(model.constraints)
        test_unbounded_solver.add(len_var > MAX_ANALYSIS_LENGTH_BOUND)

        if has_solution(test_unbounded_solver):
            max_bound = float('inf')
            was_capped = True
        else:
            max_bound = max_val_candidate
            if max_bound == MAX_ANALYSIS_LENGTH_BOUND:
                 was_capped = True

    return min_bound, max_bound, was_capped


def variable_bounds_logic(model: Z3Model, variable_name: str) -> dict[str, Any]:
    """
    Lógica principal unificada para computar límites.
    Salida: {'min': Any, 'max': Any, 'bounded': bool}
    """
    if variable_name not in model.features:
        return {'error': f"Feature '{variable_name}' not found."}

    feature_info = model.features[variable_name]
    var_expr = feature_info.val
    ftype = feature_info.ftype

    if var_expr is None or ftype == FeatureType.BOOLEAN:
        return {'error': "Operation not applicable to this feature type."}

    final_min: Any = 'N/A'
    final_max: Any = 'N/A'
    is_bounded: bool = False

    # 1. Lógica para NUMÉRICOS (INTEGER/REAL)
    if ftype in (FeatureType.INTEGER, FeatureType.REAL):
        min_b, max_b = _find_bounds(model, var_expr, ftype)

        final_min = min_b
        final_max = max_b

        if min_b == 'UNSAT' or max_b == 'UNSAT':
            is_bounded = False
        else:
            is_bounded = not (min_b == float('-inf') or max_b == float('inf'))

    # 2. Lógica para STRINGS (basada en longitud)
    elif ftype == FeatureType.STRING:
        min_len, max_len, was_capped = _find_string_length_bounds_safe(model, var_expr)

        if min_len == 'UNSAT':
            final_min = 'UNSAT'
            final_max = 'UNSAT'
            is_bounded = False
        else:
            final_min = min_len # Mínimo de la longitud

            is_length_unbounded_model = max_len == float('inf')

            if is_length_unbounded_model:
                final_max = float('inf')
                is_bounded = False
            elif was_capped:
                # Si se alcanzó el tope de seguridad, la acotación real es incierta.
                final_max = f'CAPPED ({MAX_ANALYSIS_LENGTH_BOUND})'
                is_bounded = False
            else:
                final_max = max_len # Máximo de la longitud
                is_bounded = True

    # Formato de salida unificado
    return {
        'variable_name': variable_name,
        'feature_type': ftype.name,
        'min': final_min,
        'max': final_max,
        'bounded': is_bounded,
    }
