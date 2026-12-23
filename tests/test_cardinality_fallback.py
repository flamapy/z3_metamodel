"""Relations outside the standard shapes still need cardinality constraints."""

import itertools
import math
import time

import pytest

from flamapy.metamodels.fm_metamodel.models import ClauseSet, Feature, FeatureModel, Relation
from flamapy.metamodels.fm_metamodel.transformations import UVLReader
from flamapy.metamodels.z3_metamodel.operations import (
    Z3Configurations,
    Z3ConfigurationsNumber,
    Z3DeadFeatures,
    Z3Satisfiable,
)
from flamapy.metamodels.z3_metamodel.transformations import FmToZ3


def _model(card_min: int, card_max: int, children: int = 1,
           optional_parent: bool = False) -> FeatureModel:
    root = Feature("Root")
    parent = root
    if optional_parent:
        parent = Feature("Parent", parent=root)
        root.add_relation(Relation(root, [parent], 0, 1))
    members = [Feature(f"F{i}", parent=parent) for i in range(children)]
    parent.add_relation(Relation(parent, members, card_min, card_max))
    return FeatureModel(root)


@pytest.mark.parametrize("card_min,card_max,children,expected", [
    (0, 0, 1, 1),  # Reported [0..0] case.
    (0, 1, 1, 2),  # Standard optional relation.
    (1, 1, 1, 1),  # Standard mandatory relation.
    (1, 2, 1, 1),  # Upper bound above child count.
    (2, 2, 1, 0),  # Impossible lower bound: the model is void.
    (0, 3, 1, 2),  # Extra upper range must not cause an error.
    (0, -1, 1, 2),  # Internal unbounded upper-bound sentinel.
    (0, 0, 2, 1),  # Ordinary two-child cardinality group.
    (0, 0, 0, 1),  # Empty, vacuous relation.
    (1, 1, 0, 0),  # Empty, impossible relation.
])
def test_cardinality_counts(card_min, card_max, children, expected):
    z3_model = FmToZ3(_model(card_min, card_max, children)).transform()
    assert Z3ConfigurationsNumber().execute(z3_model).get_result() == expected
    assert Z3Satisfiable().execute(z3_model).get_result() == (expected > 0)


@pytest.mark.parametrize("cardinality, expected", [
    ("0..0", 1),  # z3_metamodel#2: the child can never be selected
    ("1..2", 1),  # the child is required
    ("2..2", 0),  # impossible: the model is void
    ("0..3", 2),  # the child is optional
])
def test_one_child_cardinality_groups_from_uvl(tmp_path, cardinality, expected):
    path = tmp_path / "one_child.uvl"
    path.write_text(f"features\n    Root\n        [{cardinality}]\n            F0\n")
    z3_model = FmToZ3(UVLReader(str(path)).transform()).transform()
    assert Z3ConfigurationsNumber().execute(z3_model).get_result() == expected
    assert Z3Satisfiable().execute(z3_model).get_result() == (expected > 0)


def test_unary_zero_group_under_optional_parent() -> None:
    z3_model = FmToZ3(_model(0, 0, optional_parent=True)).transform()
    assert Z3ConfigurationsNumber().execute(z3_model).get_result() == 2
    assert Z3DeadFeatures().execute(z3_model).get_result() == ["F0"]


def _expected_count(card_min: int, card_max: int, children: int) -> int:
    """Brute-force oracle for ``_model(..., optional_parent=True)``: Parent off, or on with
    any allowed number of selected children."""
    upper = children if card_max == -1 else min(card_max, children)
    return 1 + sum(math.comb(children, k) for k in range(card_min, upper + 1))


@pytest.mark.parametrize("card_min,card_max,children", [
    (0, 0, 1), (1, 2, 1), (2, 3, 4), (0, 2, 5), (3, 3, 5),
    (1, 4, 6), (6, 7, 5), (2, -1, 5), (0, 0, 0), (1, 1, 0),
])
def test_cardinality_counts_match_oracle(card_min, card_max, children):
    z3_model = FmToZ3(_model(card_min, card_max, children, optional_parent=True)).transform()
    assert (Z3ConfigurationsNumber().execute(z3_model).get_result()
            == _expected_count(card_min, card_max, children))


def test_cardinality_group_is_not_encoded_per_subset() -> None:
    # [2..*] of 12 forbids 13 selections; the children->parent part must stay linear
    # (one constraint per child), not one constraint per non-empty subset (4095).
    z3_model = FmToZ3(_model(2, -1, 12, optional_parent=True)).transform()
    assert len(z3_model.constraints) < 50


def test_large_at_least_group_transforms_quickly() -> None:
    start = time.perf_counter()
    z3_model = FmToZ3(_model(2, -1, 25, optional_parent=True)).transform()
    assert time.perf_counter() - start < 5
    assert len(z3_model.constraints) < 100
    assert Z3Satisfiable().execute(z3_model).get_result()


@pytest.mark.parametrize("card_min,card_max", [(1, 3), (0, 6), (1, 1), (0, 1), (150, 150)])
def test_large_bounded_group_transforms_quickly(card_min, card_max) -> None:
    # One clause per forbidden selection would need about 2^300 of them.
    start = time.perf_counter()
    z3_model = FmToZ3(_model(card_min, card_max, 300, optional_parent=True)).transform()
    assert time.perf_counter() - start < 2
    assert len(z3_model.constraints) < 310
    assert Z3Satisfiable().execute(z3_model).get_result()


@pytest.mark.parametrize("optional_parent", [False, True])
@pytest.mark.parametrize("children", range(1, 5))
def test_groups_admit_the_same_configurations_as_the_sat_encoding(children,
                                                                  optional_parent) -> None:
    """Every [min..max], out-of-range bounds included, against the clauses of ClauseSet."""
    for card_min in range(children + 2):
        for card_max in (-1, *range(card_min, children + 3)):
            model = _model(card_min, card_max, children, optional_parent)
            clause_set = ClauseSet.from_feature_model(model)
            names = clause_set.features
            expected = set()
            for values in itertools.product((False, True), repeat=len(names)):
                chosen = dict(zip(names, values))
                if all(any(chosen[abs(literal)] == (literal > 0) for literal in clause)
                       for clause in clause_set.clauses):
                    expected.add(frozenset(names[var] for var, on in chosen.items() if on))
            found = Z3Configurations().execute(FmToZ3(model).transform()).get_result()
            assert {frozenset(name for name, on in configuration.elements.items() if on)
                    for configuration in found} == expected, (card_min, card_max)
