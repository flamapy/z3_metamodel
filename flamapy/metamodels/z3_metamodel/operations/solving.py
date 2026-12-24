"""Asking Z3, which has a third answer besides yes and no."""
from typing import Any

import z3

from flamapy.core.exceptions import FlamaException


def has_solution(solver: z3.Solver | z3.Optimize, *assumptions: Any) -> bool:
    """Whether the constraints of the solver can hold together.

    Raises a FlamaException when Z3 does not know, because it stopped before the end or the
    constraints are too hard for it (products of variables, for example). Taken as a no, it would
    be a model without configurations, or a list that ends too soon.
    """
    status = solver.check(*assumptions)
    if status == z3.unknown:
        raise undecided(solver)
    return bool(status == z3.sat)


def undecided(solver: z3.Solver | z3.Optimize) -> FlamaException:
    return FlamaException("Z3 could not decide whether the constraints of the model can hold "
                          f"together ({solver.reason_unknown()}), so there is no answer.")
