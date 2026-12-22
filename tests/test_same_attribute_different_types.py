"""flamapy/z3_metamodel#14: an attribute declared with different types in several features."""
import pytest

from flamapy.core.exceptions import FlamaException
from flamapy.core.operations import OptimizationGoal
from flamapy.metamodels.fm_metamodel.transformations import UVLReader
from flamapy.metamodels.z3_metamodel.operations import Z3AttributeOptimization, Z3Satisfiable
from flamapy.metamodels.z3_metamodel.transformations import FmToZ3


def _z3(tmp_path, features, constraint=None):
    lines = ['features', '    R', '        mandatory', *(f'            {f}' for f in features)]
    if constraint:
        lines += ['constraints', f'    {constraint}']
    path = tmp_path / 'm.uvl'
    path.write_text('\n'.join(lines) + '\n')
    return FmToZ3(UVLReader(str(path)).transform()).transform()


def _optimize(model):
    operation = Z3AttributeOptimization()
    operation.set_attributes({'c': OptimizationGoal.MAXIMIZE})
    return operation.execute(model).get_result()


@pytest.mark.parametrize('features', [("A {c 3}", "B {c 'x'}"), ("B {c 'x'}", "A {c 3}")])
def test_text_and_numbers_do_not_mix_in_any_order(tmp_path, features):
    with pytest.raises(FlamaException, match='"c" of feature "B" is String'):
        _optimize(_z3(tmp_path, features))
    with pytest.raises(FlamaException, match="'c' of feature 'B' is String"):
        _z3(tmp_path, features, 'sum(c) > 1')
    # An analysis that does not use the attribute is not affected.
    assert Z3Satisfiable().execute(_z3(tmp_path, features)).get_result()


@pytest.mark.parametrize('features', [("A {c 3}", "B {c 2.5}"), ("B {c 2.5}", "A {c 3}")])
def test_integer_and_real_are_added_as_real(tmp_path, features):
    (_, values), = _optimize(_z3(tmp_path, features, 'sum(c) > 5'))
    assert values == {'c': 5.5}
