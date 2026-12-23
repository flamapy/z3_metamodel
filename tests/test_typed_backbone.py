"""Core, dead and false-optional features that `Solver.consequences` misses on typed models."""
import pytest
import z3

from flamapy.metamodels.fm_metamodel.transformations import UVLReader
from flamapy.metamodels.z3_metamodel.operations import Z3Backbone, Z3FalseOptionalFeatures
from flamapy.metamodels.z3_metamodel.operations.relevant_constraints import relevant_constraints
from flamapy.metamodels.z3_metamodel.transformations import FmToZ3

VARIANTS = {
    "variant_1": """features
    Pizza {abstract}
        optional
            CheesyCrust {Kcal 370, Price 1.00}
            Integer SpicyLvl
            String Name
            Topping {abstract}
                [2..4]
                    Salami {Kcal 462}
                    Ham {Kcal 115}
                    Mozzarella {Kcal 310}
                    Anchovies {Kcal 210, Price 0.50}
                    Mushrooms
                    Pinnaple
                        optional
                            RoastedPinnaple
                    Olives
                        alternative
                            BlackOlives
                            GreenOlives
                    Corn
                    Jalapinos
                    Tuna
        mandatory
            Size {abstract}
                alternative
                    Normal {Price 8.00}
                    Big {Price 12.00}
            Dough {abstract}
                alternative
                    Neapolitan 
                    Sicilian {Price 0.50}
            Vegetarian
constraints
    (CheesyCrust & Sicilian) => Big
    Neapolitan => (!Salami & !Ham)
    sum(Price) < 12
    SpicyLvl >= 1 & SpicyLvl <= 5
    SpicyLvl==5 => SpicyLvl.Price==1.00
    (SpicyLvl>=1 & SpicyLvl<5) => SpicyLvl.Price==0
    Vegetarian => (!Ham & !Salami)
    SpicyLvl == 5 => Jalapinos
    sum(Price) <= 12.5
    sum(Kcal) > 100
    Salami | Olives
    !Tuna | Ham
""",
    "variant_2": """features
    Pizza {abstract}
        optional
            CheesyCrust {Kcal 370, Price 1.00}
            Integer SpicyLvl
            String Name
            Topping {abstract}
                [2..4]
                    Salami {Kcal 462}
                    Ham {Kcal 115}
                    Mozzarella {Kcal 310}
                    Anchovies {Kcal 210, Price 0.50}
                    Mushrooms
                    Pinnaple
                        optional
                            RoastedPinnaple
                    Olives
                        alternative
                            BlackOlives
                            GreenOlives
                    Corn
                    Jalapinos
                    Tuna
        mandatory
            Size {abstract}
                alternative
                    Normal {Price 8.00}
                    Big {Price 12.00}
            Dough {abstract}
                alternative
                    Neapolitan 
                    Sicilian {Price 0.50}
            Vegetarian
constraints
    (CheesyCrust & Sicilian) => Big
    Neapolitan => (!Salami & !Ham)
    sum(Price) < 12
    SpicyLvl >= 1 & SpicyLvl <= 5
    SpicyLvl==5 => SpicyLvl.Price==1.00
    (SpicyLvl>=1 & SpicyLvl<5) => SpicyLvl.Price==0
    Vegetarian => (!Ham & !Salami)
    Tuna => !Anchovies
    sum(Price) > 9
    sum(Kcal) < 300
    !Name | Olives
    Ham | Corn
""",
    "variant_3": """features
    Pizza {abstract}
        optional
            CheesyCrust {Kcal 370, Price 1.00}
            Integer SpicyLvl
            String Name
            Topping {abstract}
                alternative
                    Salami {Kcal 462}
                    Ham {Kcal 115}
                    Mozzarella {Kcal 310}
                    Anchovies {Kcal 210, Price 0.50}
                    Mushrooms
                    Pinnaple
                        optional
                            RoastedPinnaple
                    Olives
                        alternative
                            BlackOlives
                            GreenOlives
                    Corn
                    Jalapinos
                    Tuna
        mandatory
            Size {abstract}
                alternative
                    Normal {Price 8.00}
                    Big {Price 12.00}
            Dough {abstract}
                alternative
                    Neapolitan 
                    Sicilian {Price 0.50}
            Vegetarian
constraints
    sum(Price) < 12
    SpicyLvl >= 1 & SpicyLvl <= 5
    SpicyLvl==5 => SpicyLvl.Price==1.00
    (SpicyLvl>=1 & SpicyLvl<5) => SpicyLvl.Price==0
    SpicyLvl == 5 => Jalapinos
    Tuna => !Anchovies
    sum(Price) == 8.5
    sum(Kcal) < 100
    !Big | Name
    Sicilian | Name
""",
}


def _write(tmp_path, text):
    path = tmp_path / "model.uvl"
    path.write_text(text, encoding="utf-8")
    fm_model = UVLReader(str(path)).transform()
    return fm_model, FmToZ3(fm_model).transform()


def _check(fm_model, model):
    """The operations against one check per feature, with all the constraints."""
    solver = z3.Solver(ctx=model.ctx)
    solver.add(model.constraints)
    assert solver.check() == z3.sat
    selections = {feature: info.sel for feature, info in model.features.items()}
    core = [feature for feature, selection in selections.items()
            if solver.check(z3.Not(selection)) == z3.unsat]
    dead = [feature for feature, selection in selections.items()
            if solver.check(selection) == z3.unsat]
    false_optional = [
        feature.name for feature in fm_model.get_features()
        if not feature.is_root() and not feature.is_mandatory()
        and solver.check(selections[feature.get_parent().name],
                         z3.Not(selections[feature.name])) == z3.unsat]
    assert Z3Backbone().execute(model).get_result() == {"core": core, "dead": dead}
    assert Z3FalseOptionalFeatures().execute(model).get_result() == false_optional


@pytest.mark.parametrize("name", VARIANTS)
def test_against_one_check_per_feature(name, tmp_path):
    _check(*_write(tmp_path, VARIANTS[name]))


ATTRIBUTES = """features
    R {Doc 'root'}
        optional
            A {Price 3, Hot true}
            B {Price 5}
            Integer N
        or
            C {Hot false}
            D
"""


@pytest.mark.parametrize(("constraints", "n_left_out", "is_boolean"), [
    ([], 11, True),  # two for each of the five attributes with a value, and one for N
    (["A => B"], 11, True),
    (["A.Hot => B"], 9, True),
    # These look like the value of an attribute, but the selection depends on them.
    (["A => B.Price == 4"], 9, False),
    (["A => A.Price == 4"], 9, False),
    (["!A => A.Price == 4"], 9, False),
    (["A => N == 4", "B => N == 5"], 10, False),
    (["N => N == 4"], 12, True),  # and this one is left out too: N can always be 4
    (["A => A.Price == B.Price"], 7, False),
    (["sum(Price) > 7"], 7, False),
])
def test_values_that_no_constraint_uses(constraints, n_left_out, is_boolean, tmp_path):
    text = ATTRIBUTES
    if constraints:
        text += "constraints\n" + "".join(f"    {constraint}\n" for constraint in constraints)
    fm_model, model = _write(tmp_path, text)
    relevant, all_boolean = relevant_constraints(model)
    assert (len(model.constraints) - len(relevant), all_boolean) == (n_left_out, is_boolean)
    _check(fm_model, model)


@pytest.mark.parametrize("constraint", ["A & !A", "N > 2 & N < 1"])
def test_without_configurations(constraint, tmp_path):
    fm_model, model = _write(tmp_path, "features\n    R\n        optional\n            A\n"
                             f"            Integer N\nconstraints\n    {constraint}\n")
    assert Z3Backbone().execute(model).get_result() == {"core": [], "dead": ["R", "A", "N"]}
    assert Z3FalseOptionalFeatures().execute(model).get_result() == ["A", "N"]
