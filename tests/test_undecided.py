"""Z3 may stop without an answer: that is an error, and not a model without configurations."""
from collections.abc import Iterator
from pathlib import Path

import pytest
import z3

from flamapy.core.exceptions import FlamaException
from flamapy.core.operations import Operation
from flamapy.metamodels.fm_metamodel.transformations import UVLReader
from flamapy.metamodels.z3_metamodel.operations import (
    Z3AttributeOptimization, Z3Configurations, Z3ConfigurationsNumber, Z3CoreFeatures,
    Z3DeadFeatures, Z3FeatureBounds, Z3Satisfiable)
from flamapy.metamodels.z3_metamodel.operations.interfaces import OptimizationGoal
from flamapy.metamodels.z3_metamodel.transformations import FmToZ3

# Fermat's last theorem for cubes: with no solutions, and too hard for Z3.
HARD = '''features
    S
        mandatory
            Integer X
            Integer Y
            Integer Z
        optional
            P {Price 1, Weight 2}
constraints
    X*X*X + Y*Y*Y == Z*Z*Z
    X > 0
    Y > 0
    Z > 0
    P => X < Y
'''


@pytest.fixture(autouse=True)
def short_time() -> Iterator[None]:
    z3.set_param('timeout', 200)
    yield
    z3.set_param('timeout', 4294967295)


def _optimization(*attributes: str) -> Operation:
    operation = Z3AttributeOptimization()
    operation.set_attributes({name: OptimizationGoal.MAXIMIZE for name in attributes})
    return operation


def _bounds() -> Operation:
    operation = Z3FeatureBounds()
    operation.set_variable_name('X')
    return operation


@pytest.mark.parametrize('operation', [
    Z3Satisfiable(), Z3Configurations(), Z3ConfigurationsNumber(), Z3CoreFeatures(),
    Z3DeadFeatures(), _optimization('Price'), _optimization('Price', 'Weight'), _bounds(),
], ids=lambda operation: type(operation).__name__)
def test_no_answer_is_an_error(tmp_path: Path, operation: Operation) -> None:
    path = tmp_path / 'hard.uvl'
    path.write_text(HARD)
    model = FmToZ3(UVLReader(str(path)).transform()).transform()
    with pytest.raises(FlamaException, match='Z3 could not decide'):
        operation.execute(model)
