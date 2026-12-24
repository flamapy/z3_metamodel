"""The limits of a number are compared exactly, although they are given with four decimals."""
from math import inf
from pathlib import Path

import pytest

from flamapy.metamodels.fm_metamodel.transformations import UVLReader
from flamapy.metamodels.z3_metamodel.operations import Z3FeatureBounds
from flamapy.metamodels.z3_metamodel.operations.z3_variable_bounds_complex import (
    Z3VariableBounds)
from flamapy.metamodels.z3_metamodel.transformations import FmToZ3


@pytest.mark.parametrize('kind, constraints, low, high', [
    ('Real', ['T == 5.12345678'], 5.1234, 5.1234),
    ('Real', ['T >= 1.23456789', 'T <= 5.12345678'], 1.2345, 5.1234),
    ('Real', ['T >= -1.23456789', 'T <= 2'], -1.2345, 2),
    ('Real', ['3*T == 1'], 0.3333, 0.3333),
    ('Real', ['T > 1', 'T < 5'], 1, 5),
    ('Real', ['T > 0'], 0, inf),
    ('Real', ['T < 5.5'], -inf, 5.5),
    ('Real', ['T*T == 2', 'T > 0'], 1.4142, 1.4142),
    ('Integer', ['T > 1', 'T < 5'], 2, 4),
    ('Integer', ['T >= 1.23456789'], 2, inf),
    ('Integer', ['T*T*T <= 10', 'T > 0'], 1, 2),
])
def test_limits(tmp_path: Path, kind: str, constraints: list[str], low: float,
                high: float) -> None:
    path = tmp_path / 'model.uvl'
    path.write_text(f'features\n    S\n        mandatory\n            {kind} T\nconstraints\n    '
                    + '\n    '.join(constraints) + '\n')
    model = FmToZ3(UVLReader(str(path)).transform()).transform()

    bounds = Z3FeatureBounds()
    bounds.set_variable_name('T')
    result = bounds.execute(model).get_result()
    assert (result['min'], result['max']) == (low, high)
    assert result['bounded'] is (inf not in (-low, high))

    variable = Z3VariableBounds()
    variable.set_variable_name('T')
    result = variable.execute(model).get_result()
    assert (result['min_bound'], result['max_bound']) == (low, high)
