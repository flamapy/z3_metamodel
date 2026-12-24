"""Counting or listing infinite configurations ends with an error, not never."""
from pathlib import Path

import pytest

from flamapy.core.exceptions import FlamaException
from flamapy.metamodels.configuration_metamodel.models import Configuration
from flamapy.metamodels.fm_metamodel.transformations import UVLReader
from flamapy.metamodels.z3_metamodel.models import Z3Model
from flamapy.metamodels.z3_metamodel.operations import (
    Z3AttributeOptimization, Z3Configurations, Z3ConfigurationsNumber
)
from flamapy.metamodels.z3_metamodel.operations.interfaces import OptimizationGoal
from flamapy.metamodels.z3_metamodel.transformations import FmToZ3

FEATURES = """features
    Root
        optional
            Integer N
            Integer K
            Real R
            String T
            B {Price 5, Weight 2}
constraints
"""


def _model(tmp_path: Path, *constraints: str) -> Z3Model:
    path = tmp_path / 'model.uvl'
    path.write_text(FEATURES + ''.join(f'    {constraint}\n' for constraint in constraints))
    return FmToZ3(UVLReader(str(path)).transform()).transform()


@pytest.mark.parametrize('constraints, feature', [
    (['N > 3', '!K', '!R', '!T'], 'N'),
    (['N < 3', '!K', '!R', '!T'], 'N'),
    (['!N', '!K', 'R != 2', '!T'], 'R'),
    (['!N', '!K', 'R > 0 & R < 1', '!T'], 'R'),  # with limits, and infinite anyway
    (['!N', '!K', 'floor(R) == 2', '!T'], 'R'),
    (['!N', '!K', '!R', 'T'], 'T'),
])
def test_says_which_feature_has_infinite_values(
        tmp_path: Path, constraints: list[str], feature: str) -> None:
    for operation in (Z3Configurations(), Z3ConfigurationsNumber()):
        with pytest.raises(FlamaException, match=f"infinite.*feature '{feature}'"):
            operation.execute(_model(tmp_path, *constraints))


# B doubles them. A number that is not selected is 0 for the constraints, and a text is empty.
@pytest.mark.parametrize('constraints, number', [
    (['!N', '!K', '!R', '!T'], 2),
    (['N >= 0 & N <= 3', '!K', '!R', '!T'], 10),
    (['N == K', 'N >= 0 & N <= 2', '!R', '!T'], 12),
    (['N * N < 10', '!K', '!R', '!T'], 16),
    (['!N', '!K', 'R == 2 | R == 3', '!T'], 4),
    (['!N', '!K', 'R >= 2 & R <= 2', '!T'], 2),
    (['N >= 0 & N <= 4', '!K', 'R * 2 == N', '!T'], 16),
    (['!N', '!K', '!R', "T == 'a' | T == 'b'"], 4),
    (['!N', '!K', '!R', 'len(T) == 0'], 4),
    # N has no limits only where there are no configurations.
    (['!B', 'N >= 0', 'N > 3 => B', '!K', '!R', '!T'], 5),
    (['N > 3', 'N < 2'], 0),
])
def test_counts_typed_features_with_finite_values(
        tmp_path: Path, constraints: list[str], number: int) -> None:
    model = _model(tmp_path, *constraints)
    assert Z3ConfigurationsNumber().execute(model).get_result() == number


def test_a_partial_configuration_can_make_them_finite(tmp_path: Path) -> None:
    operation = Z3ConfigurationsNumber()
    operation.set_partial_configuration(Configuration({'N': 7}))
    assert operation.execute(_model(tmp_path, 'N > 3', '!K', '!R', '!T')).get_result() == 2


@pytest.mark.parametrize('attributes', [
    {'Price': OptimizationGoal.MAXIMIZE},
    {'Price': OptimizationGoal.MAXIMIZE, 'Weight': OptimizationGoal.MINIMIZE},
])
def test_the_best_configurations_can_be_infinite_too(
        tmp_path: Path, attributes: dict[str, OptimizationGoal]) -> None:
    def optimize(*constraints: str) -> int:
        operation = Z3AttributeOptimization()
        operation.set_attributes(attributes)
        return len(operation.execute(_model(tmp_path, *constraints)).get_result())

    with pytest.raises(FlamaException, match="infinite.*feature 'N'"):
        optimize('N > 3', '!K', '!R', '!T')
    with pytest.raises(FlamaException, match="infinite.*feature 'R'"):
        optimize('!N', '!K', 'R > 0 & R < 1', '!T')
    # 3 values of N in the best ones: with B, and also without it when it weighs.
    assert optimize('N >= 1 & N <= 3', '!K', '!R', '!T') == 3 * len(attributes)


def test_the_best_configurations_can_be_finite_in_an_infinite_model(tmp_path: Path) -> None:
    model = _model(tmp_path, 'N >= 1', 'B => N == 2', '!K', '!R', '!T')
    with pytest.raises(FlamaException, match='infinite'):
        Z3ConfigurationsNumber().execute(model)
    operation = Z3AttributeOptimization()
    operation.set_attributes({'Price': OptimizationGoal.MAXIMIZE})
    assert len(operation.execute(model).get_result()) == 1
