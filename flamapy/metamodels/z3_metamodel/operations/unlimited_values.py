"""Whether a model has infinite configurations, to say so instead of listing them forever.

Only certain cases are reported: with products of variables, or when the solver does not know,
the answer is None and the enumeration goes on as if there were no problem.
"""
from collections.abc import Iterator
from typing import Any, Optional, cast

import z3

from flamapy.core.exceptions import FlamaException
from flamapy.metamodels.fm_metamodel.models import FeatureType
from flamapy.metamodels.z3_metamodel.models.z3_model import FeatureInfo
from flamapy.metamodels.z3_metamodel.operations.z3_feature_bounds import (
    MAX_ANALYSIS_LENGTH_BOUND,
)

# Looking for the limits of a hard model must not take longer than listing its configurations.
_OPTIMIZE_TIMEOUT_MS = 10_000

_COMPARISONS = {z3.Z3_OP_LE, z3.Z3_OP_LT, z3.Z3_OP_GE, z3.Z3_OP_GT, z3.Z3_OP_EQ,
                z3.Z3_OP_DISTINCT}
_BINARY = 2
_DIVISIONS = {z3.Z3_OP_DIV, z3.Z3_OP_IDIV, z3.Z3_OP_MOD, z3.Z3_OP_REM}


class UnlimitedValues:
    """Finds a feature that takes infinite values in the configurations of some constraints."""

    def __init__(self, constraints: list[z3.BoolRef], features: list[FeatureInfo],
                 ctx: z3.Context) -> None:
        self._constraints = constraints
        self._features = features
        self._ctx = ctx
        self._reals = [f for f in features if f.ftype == FeatureType.REAL]
        typed = any(f.ftype != FeatureType.BOOLEAN for f in features)
        self._terms = list(_subterms(constraints)) if typed else []
        self._is_linear = not any(_is_nonlinear(term) for term in self._terms)

    def check(self) -> None:
        """Raise a FlamaException if a feature has no limits. To call before listing."""
        _refuse(self.without_limits())

    def check_solution(self, solution: z3.ModelRef) -> None:
        """Raise a FlamaException if there are infinite solutions like this one. To call with
        each one that is listed."""
        _refuse(self.around(solution))

    def without_limits(self) -> Optional[FeatureInfo]:
        """A selected number that can be as large or as small as wanted, or a text that can be
        too long."""
        for feature in self._features:
            if feature.ftype == FeatureType.STRING:
                solver = z3.Solver(ctx=self._ctx)
                solver.add(self._constraints)
                solver.add(feature.sel, z3.Length(feature.val) > MAX_ANALYSIS_LENGTH_BOUND)
                if solver.check() == z3.sat:
                    return feature
            elif feature.ftype != FeatureType.BOOLEAN and self._is_linear:
                if self._is_unbounded(feature, 1) or self._is_unbounded(feature, -1):
                    return feature
        return None

    def _is_unbounded(self, feature: FeatureInfo, sign: int) -> bool:
        optimizer = z3.Optimize(ctx=self._ctx)
        optimizer.set('timeout', _OPTIMIZE_TIMEOUT_MS)
        optimizer.add(self._constraints)
        optimizer.add(feature.sel)
        objective = optimizer.maximize(sign * cast(Any, feature.val))
        if optimizer.check() != z3.sat:
            return False
        # What it returns is a multiple of infinity, plus a number, plus a multiple of epsilon.
        infinity = optimizer.upper_values(objective)[0]
        return bool(infinity.as_long() > 0)

    def around(self, solution: z3.ModelRef) -> Optional[FeatureInfo]:
        """A real feature that can change its value in this solution with everything else that
        the constraints look at as it is.

        All the comparisons are linear, so those solutions are a convex set: with two values
        for the feature, it also has the infinite ones in between.
        """
        selected = [f for f in self._reals
                    if z3.is_true(solution.evaluate(f.sel, model_completion=True))]
        if not selected or not self._is_linear:
            return None
        solver = z3.Solver(ctx=self._ctx)
        solver.add(self._constraints)
        solver.add([f.sel for f in selected])
        solver.add(list(self._as_in(solution)))
        for feature in selected:
            value = solution.evaluate(feature.val, model_completion=True)
            if solver.check(feature.val != value) == z3.sat:
                return feature
        return None

    def _as_in(self, solution: z3.ModelRef) -> Iterator[z3.BoolRef]:
        for term in self._terms:
            if _is_comparison(term):
                left, right = term.children()
                if z3.is_true(solution.evaluate(left < right, model_completion=True)):
                    yield left < right
                elif z3.is_true(solution.evaluate(left > right, model_completion=True)):
                    yield left > right
                else:
                    yield left == right
            elif (z3.is_const(term) and not z3.is_real(term)) or z3.is_to_int(term):
                yield term == solution.evaluate(term, model_completion=True)


def _refuse(feature: Optional[FeatureInfo]) -> None:
    if feature is not None:
        raise FlamaException(_why_infinite(feature))


def _why_infinite(feature: FeatureInfo) -> str:
    if feature.ftype == FeatureType.STRING:
        # It may have a limit, but the texts under it are more than anybody can list.
        return (f"The model has too many configurations, or infinite, because the String feature "
                f"'{feature.name}' can have texts of more than {MAX_ANALYSIS_LENGTH_BOUND} "
                "characters. Limit them with a constraint to list or count the configurations.")
    return (f"The model has infinite configurations, because the {feature.ftype.value} feature "
            f"'{feature.name}' can have infinite values. Limit them with a constraint to list or "
            "count the configurations.")


def _subterms(expressions: list[Any]) -> Iterator[Any]:
    """Every different expression inside the given ones, themselves included."""
    pending, seen = list(expressions), set()
    while pending:
        term = pending.pop()
        if term.get_id() not in seen:
            seen.add(term.get_id())
            yield term
            pending.extend(term.children())


def _is_comparison(term: Any) -> bool:
    return bool(z3.is_app(term) and term.decl().kind() in _COMPARISONS
                and term.num_args() == _BINARY and z3.is_arith(term.arg(0)))


def _is_nonlinear(term: Any) -> bool:
    if not z3.is_app(term):
        return True  # quantifiers
    kind = term.decl().kind()
    if kind == z3.Z3_OP_MUL:
        return sum(not _is_number(factor) for factor in term.children()) > 1
    if kind in _DIVISIONS:
        return not _is_number(term.arg(1))
    if kind == z3.Z3_OP_DISTINCT:
        return bool(term.num_args() != _BINARY)
    return bool(kind == z3.Z3_OP_POWER)


def _is_number(term: Any) -> bool:
    return bool(z3.is_rational_value(z3.simplify(term)) or z3.is_int_value(z3.simplify(term)))
