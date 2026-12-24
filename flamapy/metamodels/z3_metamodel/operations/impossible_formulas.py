from typing import Mapping, TypeVar

import z3

from flamapy.metamodels.z3_metamodel.models import Z3Model
from flamapy.metamodels.z3_metamodel.operations.relevant_constraints import (
    relevant_constraints,
)
from flamapy.metamodels.z3_metamodel.operations.solving import has_solution

Key = TypeVar('Key')
RANDOM_PHASES = 5  # the value of Z3's phase_selection


def impossible_formulas(model: Z3Model, formulas: Mapping[Key, z3.BoolRef]) -> list[Key]:
    """The keys of the formulas that no configuration of the model satisfies, in order: all of
    them if the model has no configurations. The formulas can only have selection variables.

    On Boolean models, `Solver.consequences` finds them in one call. On models with numbers or
    strings it misses some, and the solver can give wrong answers afterwards (seen with Z3
    4.14.1), so those models are only solved with plain checks. The values that no constraint
    uses are left out first, which makes many models Boolean and the others smaller.
    """
    constraints, is_boolean = _constraints(model)
    if is_boolean:
        return _by_consequences(constraints, model.ctx, formulas)
    return _by_models(constraints, model.ctx, formulas)


def _constraints(model: Z3Model) -> tuple[list[z3.BoolRef], bool]:
    if (not model.attributes
            and all(feature.val is None for feature in model.features.values())):
        return model.constraints, True  # nothing to leave out
    return relevant_constraints(model)


def _solver(constraints: list[z3.BoolRef], ctx: z3.Context) -> z3.Solver:
    solver = z3.Solver(ctx=ctx)
    solver.add(constraints)
    return solver


def _by_consequences(constraints: list[z3.BoolRef], ctx: z3.Context,
                     formulas: Mapping[Key, z3.BoolRef]) -> list[Key]:
    """The literals that the solver implies to be false, with an auxiliary variable for each
    formula that is not a literal."""
    solver = _solver(constraints, ctx)
    literals: dict[Key, z3.BoolRef] = {}
    for key, formula in formulas.items():
        literals[key] = formula
        if not z3.is_const(formula.arg(0) if z3.is_not(formula) else formula):
            literals[key] = z3.FreshBool('formula', ctx=solver.ctx)
            solver.add(literals[key] == formula)
    variables = {variable.get_id(): variable for variable in (
        literal.arg(0) if z3.is_not(literal) else literal for literal in literals.values())}
    status, implied = solver.consequences([], list(variables.values()))
    if status == z3.unsat:
        return list(formulas)
    if status != z3.sat:
        return _by_models(constraints, ctx, formulas)
    holds = {}  # variable -> the value it has in every configuration
    for consequence in implied:
        literal = consequence.arg(1)  # Implies(And(<assumptions>), literal)
        negated = z3.is_not(literal)
        holds[(literal.arg(0) if negated else literal).get_id()] = not negated
    impossible = []
    for key, literal in literals.items():
        negated = z3.is_not(literal)
        if holds.get((literal.arg(0) if negated else literal).get_id()) is negated:
            impossible.append(key)
    return impossible


def _by_models(constraints: list[z3.BoolRef], ctx: z3.Context,
               formulas: Mapping[Key, z3.BoolRef]) -> list[Key]:
    """Each call asks for a model of at least one pending formula and discards all those that the
    model satisfies; random phases make the models differ. When there is none, the formulas left
    are proven, all at once. If Z3 cannot decide them together, each one is tried alone.
    """
    solver = _solver(constraints, ctx)
    solver.set('phase_selection', RANDOM_PHASES)
    pending = dict(formulas)
    while pending:
        solver.push()
        solver.add(z3.Or(list(pending.values())))
        status = solver.check()
        if status == z3.sat:
            found = solver.model()
            pending = {key: formula for key, formula in pending.items()
                       if not z3.is_true(found.eval(formula, model_completion=True))}
        solver.pop()
        if status == z3.unsat:
            break
        if status == z3.unknown:
            return [key for key, formula in pending.items() if not has_solution(solver, formula)]
    return list(pending)
