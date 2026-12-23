"""The constraints that decide which features can be selected."""
from collections import defaultdict
from typing import NamedTuple, Optional

import z3

from flamapy.metamodels.z3_metamodel.models import Z3Model


class _Definition(NamedTuple):
    """A constraint `[Not] selection => variable == value`."""
    variable: int  # ids of the Z3 expressions
    selection: int
    negated: bool
    constraint: z3.BoolRef


def relevant_constraints(model: Z3Model) -> tuple[list[z3.BoolRef], bool]:
    """The constraints of the model without the values that cannot affect the selection of the
    features, and whether the constraints left are all Boolean.

    An attribute with a value adds two constraints: what it is worth when its feature is
    selected, and when it is not. If no other constraint mentions the attribute, there is always
    a value for it, whatever the selection, and both can be left out. The same goes for the value
    of a typed feature. On models with many attributes that is most of the constraints.
    """
    selections = {info.sel.get_id() for info in model.features.values()}
    definitions: dict[int, list[_Definition]] = defaultdict(list)
    relevant = []
    for constraint in model.constraints:
        definition = _definition(constraint)
        if definition is None or definition.variable in selections:
            relevant.append(constraint)
        else:
            definitions[definition.variable].append(definition)

    mentioned, is_boolean = _constants(relevant)
    for variable, group in definitions.items():
        if variable in mentioned or not _is_harmless(group):
            relevant += [definition.constraint for definition in group]
            is_boolean = is_boolean and z3.is_bool(group[0].constraint.arg(1).arg(0))
    return relevant, is_boolean


def _is_variable(expression: z3.ExprRef) -> bool:
    return z3.is_const(expression) and expression.decl().kind() == z3.Z3_OP_UNINTERPRETED


def _definition(constraint: z3.BoolRef) -> Optional[_Definition]:
    if not z3.is_implies(constraint):
        return None
    condition, equality = constraint.children()
    negated = z3.is_not(condition)
    selection = condition.arg(0) if negated else condition
    if not z3.is_eq(equality) or not _is_variable(selection):
        return None
    variable, value = equality.children()
    if _is_variable(value):  # Z3 writes the numbers first
        variable, value = value, variable
    if not _is_variable(variable) or _is_variable(value) or not z3.is_const(value):
        return None
    return _Definition(variable.get_id(), selection.get_id(), negated, constraint)


def _is_harmless(definitions: list[_Definition]) -> bool:
    """Whether the variable always has a value: at most one definition applies at a time, so
    they are for the same selection and one is negated. A constraint of the user can look like
    a definition (`A => B.Price == 5`), but then this does not hold."""
    return (len({definition.selection for definition in definitions}) == 1
            and len({definition.negated for definition in definitions}) == len(definitions))


def _constants(constraints: list[z3.BoolRef]) -> tuple[set[int], bool]:
    """The ids of the expressions in the constraints, and whether all of them are Boolean."""
    seen: set[int] = set()
    is_boolean = True
    pending: list[z3.ExprRef] = list(constraints)
    while pending:
        expression = pending.pop()
        if expression.get_id() not in seen:
            seen.add(expression.get_id())
            is_boolean = is_boolean and z3.is_bool(expression)
            pending.extend(expression.children())
    return seen, is_boolean
