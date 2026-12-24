"""sum and avg of an attribute that is inside another one: {cost {price 3}} is cost.price."""
from pathlib import Path

import pytest

from flamapy.core.exceptions import FlamaException
from flamapy.metamodels.fm_metamodel.transformations import UVLReader
from flamapy.metamodels.z3_metamodel.operations import Z3Configurations
from flamapy.metamodels.z3_metamodel.transformations import FmToZ3

MODEL = '''features
    S
        optional
            A {cost {price 3, tax {vat 1}}}
            B {cost {price 5, tax {vat 2}}}
            C {price 7}
constraints
    '''


def _products(tmp_path: Path, constraint: str, model: str = MODEL) -> set[str]:
    path = tmp_path / 'model.uvl'
    path.write_text(f'{model}{constraint}\n')
    z3_model = FmToZ3(UVLReader(str(path)).transform()).transform()
    return {''.join(sorted(name for name, value in configuration.elements.items() if value))
            for configuration in Z3Configurations().execute(z3_model).get_result()}


@pytest.mark.parametrize('constraint, products', [
    ('sum(cost.price) <= 4', {'S', 'CS', 'AS', 'ACS'}),
    ('sum(cost.price) == 8', {'ABS', 'ABCS'}),
    ('sum(cost.price, A) == 3', {'AS', 'ACS', 'ABS', 'ABCS'}),
    ('sum(cost.tax.vat) == 3', {'ABS', 'ABCS'}),
    ('avg(cost.price) == 4', {'ABS', 'ABCS'}),
    ('sum(cost.price) + sum(price) == 10', {'ACS'}),
    ('A.cost.price == 3', {'AS', 'ACS', 'ABS', 'ABCS'}),
])
def test_nested_attributes_are_added(tmp_path: Path, constraint: str, products: set[str]) -> None:
    assert _products(tmp_path, constraint) == products


@pytest.mark.parametrize('constraint', ['sum(cost.nothing) > 0', 'sum(cost) > 0'])
def test_only_numbers_are_added(tmp_path: Path, constraint: str) -> None:
    with pytest.raises(FlamaException):
        _products(tmp_path, constraint)
