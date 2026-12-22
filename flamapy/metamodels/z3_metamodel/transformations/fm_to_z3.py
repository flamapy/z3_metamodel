import itertools
import logging
from typing import Any, Optional

import z3

from flamapy.core.models.ast import (
    ASTOperation,
    Node,
    LOGICAL_OPERATORS,
    ARITHMETIC_OPERATORS,
    AGGREGATION_OPERATORS
)

from flamapy.core.exceptions import FlamaException
from flamapy.core.transformations import ModelToModel
from flamapy.metamodels.fm_metamodel.models import (
    FeatureModel,
    Feature,
    Relation,
    Constraint,
    FeatureType,
    AttributeType
)
from flamapy.metamodels.fm_metamodel.transformations.constraint_support import (
    warn_feature_cardinalities,
)
from flamapy.metamodels.fm_metamodel.transformations.uvl_writer import UVL_OPERATORS

from flamapy.metamodels.z3_metamodel.models import Z3Model, FeatureInfo


LOGGER = logging.getLogger('FmToZ3')


# Map each binary AST operation to the corresponding Z3 expression builder.
_BINARY_OPS: dict[ASTOperation, Any] = {
    ASTOperation.AND: z3.And,
    ASTOperation.OR: z3.Or,
    ASTOperation.IMPLIES: z3.Implies,
    ASTOperation.REQUIRES: z3.Implies,
    ASTOperation.EXCLUDES: lambda lhs, rhs: z3.Implies(lhs, z3.Not(rhs)),
    ASTOperation.XOR: z3.Xor,
    ASTOperation.EQUIVALENCE: lambda lhs, rhs: (lhs == rhs),
    ASTOperation.ADD: lambda lhs, rhs: (lhs + rhs),
    ASTOperation.SUB: lambda lhs, rhs: (lhs - rhs),
    ASTOperation.MUL: lambda lhs, rhs: (lhs * rhs),
    ASTOperation.DIV: lambda lhs, rhs: (
        (z3.ToReal(lhs) if z3.is_int(lhs) else lhs)
        / (z3.ToReal(rhs) if z3.is_int(rhs) else rhs)),
    ASTOperation.EQUALS: lambda lhs, rhs: (lhs == rhs),
    ASTOperation.LOWER: lambda lhs, rhs: (lhs < rhs),
    ASTOperation.GREATER: lambda lhs, rhs: (lhs > rhs),
    ASTOperation.LOWER_EQUALS: lambda lhs, rhs: (lhs <= rhs),
    ASTOperation.GREATER_EQUALS: lambda lhs, rhs: (lhs >= rhs),
    ASTOperation.NOT_EQUALS: lambda lhs, rhs: (lhs != rhs),
}


# Operators whose operands must be numbers; the comparisons also order two strings, and
# == and != compare any two operands of the same kind.
_NUMERIC_ONLY_OPS = (ASTOperation.ADD, ASTOperation.SUB, ASTOperation.MUL, ASTOperation.DIV)
_SAME_KIND_OPS = (ASTOperation.EQUALS, ASTOperation.NOT_EQUALS)


def _kind(expr: Any) -> str:
    """The kind of value a Z3 expression holds, in the words of a UVL modeller."""
    if z3.is_bool(expr) or isinstance(expr, bool):
        return 'Boolean'
    if z3.is_arith(expr) or isinstance(expr, (int, float)):  # z3.Sum([]) is the int 0
        return 'numeric'
    if z3.is_string(expr):
        return 'String'
    return str(expr.sort())


def _describe(node: Node) -> str:
    """How an operand is named in an error message."""
    if node.is_term():
        return f"'{node.data}'"
    return f"the '{UVL_OPERATORS.get(node.data, node.data)}' expression"


class FmToZ3(ModelToModel):

    @staticmethod
    def get_source_extension() -> str:
        return "fm"

    @staticmethod
    def get_destination_extension() -> str:
        return "z3"

    def __init__(self, source_model: FeatureModel, cnf_method: str = 'direct') -> None:
        self.source_model = source_model
        self.destination_model: Z3Model = Z3Model()
        self._counter: int = 0
        # 'direct' (default) builds Z3 boolean expressions straight from the AST. 'tseytin'
        # applies the Tseytin CNF encoding to purely propositional boolean constraints
        # (others fall back to 'direct'). Framework-only opt-in; Z3 already clausifies
        # internally, so this exists for cross-backend uniformity/experimentation, not speed.
        self.cnf_method = cnf_method
        self._aux_counter: int = 0
        # Conditions under which the constraint being translated is defined (e.g. an avg
        # needs at least one selected feature declaring its attribute); see
        # _add_constraint_formula.
        self._definedness: list[Any] = []

    def transform(self) -> Z3Model:
        warn_feature_cardinalities(self.source_model, 'Z3 encoding')
        self.destination_model = Z3Model()
        self.destination_model.original_model = self.source_model
        self._declare_features()
        self._traverse_feature_tree()
        self._traverse_constraints()
        return self.destination_model

    def _declare_features(self) -> None:
        for feature in self.source_model.get_features():
            if feature.feature_type == FeatureType.BOOLEAN:
                self.destination_model.add_boolean_feature(feature.name)
            else:
                self.destination_model.add_typed_feature(feature.name, feature.feature_type)
            self._declare_attributes(feature)
            self._counter += 1

    def _declare_attributes(self, feature: Feature) -> None:
        for attribute in feature.get_attributes():
            if attribute.attribute_type is not None:
                self.destination_model.add_attribute(feature.name,
                                                     attribute.name,
                                                     attribute.attribute_type,
                                                     attribute.default_value)

    def _traverse_feature_tree(self) -> None:
        """Traverse the feature tree from the root,
        adding variables and constraints to the Z3 model."""
        if self.source_model is None or self.source_model.root is None:
            return None
        # The root is always present
        root_feature = self.source_model.root
        variable = self.destination_model.get_variable(root_feature.name)
        if variable is None:
            raise FlamaException(f'Unsupported root feature: {root_feature.name}')
        formula = variable.sel
        self.destination_model.add_constraint(formula)
        features = [root_feature]
        while features:
            feature = features.pop()
            for relation in feature.get_relations():
                self._add_relation_formula(relation)
                features.extend(relation.children)

    def _traverse_constraints(self) -> None:
        # We first process non-aggregation constraints
        # That is because aggregation constraints may depend on other constraints
        # where other constraints may define variables used in the aggregation
        aggregation_constraints = []
        for constraint in self.source_model.get_constraints():
            if constraint.is_aggregation_constraint():
                aggregation_constraints.append(constraint)
            else:
                self._add_constraint_formula(constraint)
        for agg_ctc in aggregation_constraints:
            self._add_constraint_formula(agg_ctc)

    def _add_relation_formula(self, relation: Relation) -> None:
        if relation.is_mandatory():
            self._add_mandatory_formula(relation)
        elif relation.is_optional():
            self._add_optional_formula(relation)
        elif relation.is_or():
            self._add_or_formula(relation)
        elif relation.is_alternative():
            self._add_alternative_formula(relation)
        elif relation.is_mutex():
            self._add_mutex_formula(relation)
        else:
            # Any other [min..max], including one-child groups such as [0..0] or [1..2] that
            # Relation.is_cardinal() does not cover (it needs two children), as ClauseSet does.
            self._add_cardinality_formula(relation)

    def _add_mandatory_formula(self, relation: Relation) -> None:
        parent_variable = self.destination_model.get_variable(relation.parent.name)
        if parent_variable is None:
            raise FlamaException(f'Unsupported feature: {relation.parent.name}')
        parent = parent_variable.sel
        child_variable = self.destination_model.get_variable(relation.children[0].name)
        if child_variable is None:
            raise FlamaException(f'Unsupported feature: {relation.children[0].name}')
        child = child_variable.sel
        formula = (parent == child)
        self.destination_model.add_constraint(formula)

    def _add_optional_formula(self, relation: Relation) -> None:
        parent_variable = self.destination_model.get_variable(relation.parent.name)
        if parent_variable is None:
            raise FlamaException(f'Unsupported feature: {relation.parent.name}')
        parent = parent_variable.sel
        child_variable = self.destination_model.get_variable(relation.children[0].name)
        if child_variable is None:
            raise FlamaException(f'Unsupported feature: {relation.children[0].name}')
        child = child_variable.sel
        formula = z3.Implies(child, parent)
        self.destination_model.add_constraint(formula)

    def _add_or_formula(self, relation: Relation) -> None:
        parent_variable = self.destination_model.get_variable(relation.parent.name)
        if parent_variable is None:
            raise FlamaException(f'Unsupported feature: {relation.parent.name}')
        parent = parent_variable.sel
        children = []
        for child in relation.children:
            child_variable = self.destination_model.get_variable(child.name)
            if child_variable is None:
                raise FlamaException(f'Unsupported feature: {child.name}')
            children.append(child_variable.sel)
        formula = (parent == z3.Or(*children))
        self.destination_model.add_constraint(formula)

    def _add_alternative_formula(self, relation: Relation) -> None:
        formulas = []
        parent_variable = self.destination_model.get_variable(relation.parent.name)
        if parent_variable is None:
            raise FlamaException(f'Unsupported feature: {relation.parent.name}')
        parent = parent_variable.sel
        children = []
        for child in relation.children:
            child_variable = self.destination_model.get_variable(child.name)
            if child_variable is None:
                raise FlamaException(f'Unsupported feature: {child.name}')
            children.append(child_variable.sel)
        for child in children:
            children_negatives = set(children) - {child}
            formula = (child == z3.And([z3.Not(ch) for ch in children_negatives] + [parent]))
            formulas.append(formula)
        formula = z3.And(*formulas)
        self.destination_model.add_constraint(formula)

    def _add_mutex_formula(self, relation: Relation) -> None:
        parent_variable = self.destination_model.get_variable(relation.parent.name)
        if parent_variable is None:
            raise FlamaException(f'Unsupported feature: {relation.parent.name}')
        parent = parent_variable.sel
        children = set()
        for child in relation.children:
            child_variable = self.destination_model.get_variable(child.name)
            if child_variable is None:
                raise FlamaException(f'Unsupported feature: {child.name}')
            children.add(child_variable.sel)
        one_child_formula = []
        for child in children:
            other_children_or = z3.Or(*list(children - {child}))
            one_child_formula.append(z3.Not(child) == other_children_or)
        one_child_formula = z3.And(*one_child_formula)
        no_child_formula = z3.And(*[z3.Not(ch) for ch in children])
        formula = z3.Or(no_child_formula, z3.And(one_child_formula, parent))
        self.destination_model.add_constraint(formula)

    def _add_active_parent_constraints(self,
                                       parent: Any,
                                       children: list[Any],
                                       card_min: int,
                                       card_max: int) -> None:
        """Forbid each selection size outside [card_min..card_max] when the parent is active.

        One clause ``-parent | (-c for selected c) | (c for unselected c)`` per forbidden
        combination, as ClauseSet (the PySAT translation) does.
        """
        for val in range(len(children) + 1):
            if val < card_min or val > card_max:
                for selected in itertools.combinations(range(len(children)), val):
                    literals = [z3.Not(ch) if i in selected else ch
                                for i, ch in enumerate(children)]
                    # A group without children that still needs one cannot have its parent.
                    self.destination_model.add_constraint(
                        z3.Or(z3.Not(parent), *literals) if literals else z3.Not(parent)
                    )

    def _add_inactive_parent_constraints(self, parent: Any, children: list[Any]) -> None:
        """Every selected child implies the parent: one constraint per child."""
        for child in children:
            self.destination_model.add_constraint(z3.Implies(child, parent))

    def _add_cardinality_formula(self, relation: Relation) -> None:
        parent_var = self.destination_model.get_variable(relation.parent.name)
        if parent_var is None:
            raise FlamaException(f'Unsupported feature: {relation.parent.name}')
        parent = parent_var.sel
        children = []
        for child in relation.children:
            child_var = self.destination_model.get_variable(child.name)
            if child_var is None:
                raise FlamaException(f'Unsupported feature: {child.name}')
            children.append(child_var.sel)
        card_min = relation.card_min
        card_max = relation.card_max if relation.card_max != -1 else len(children)
        self._add_active_parent_constraints(parent, children, card_min, card_max)
        self._add_inactive_parent_constraints(parent, children)

    def _add_constraint_formula(self, ctc: Constraint) -> None:
        if self.cnf_method == 'tseytin' and self._is_propositional_boolean(ctc):
            self._add_tseytin_constraint(ctc)
            return
        self._definedness = []
        expr = self._get_expression(ctc.ast.root, None)
        if self._definedness:
            # An undefined term (the average of nothing) makes the whole constraint false.
            expr = z3.And(expr, *self._definedness)
        self.destination_model.add_constraint(expr)

    def _is_propositional_boolean(self, ctc: Constraint) -> bool:
        """Whether a constraint is purely propositional over boolean features, i.e. safe
        for the Tseytin CNF encoding. Arithmetic/aggregation/typed constraints are not."""
        if any(op not in LOGICAL_OPERATORS for op in ctc.ast.get_operators()):
            return False
        for operand in ctc.ast.get_operands():
            if not isinstance(operand, str):
                return False
            info = self.destination_model.get_variable(operand)
            if info is None or info.ftype != FeatureType.BOOLEAN:
                return False
        return True

    def _add_tseytin_constraint(self, ctc: Constraint) -> None:
        clauses, aux_names = ctc.ast.get_clauses_with_aux(method='tseytin')
        ctx = self.destination_model.ctx
        # Fresh, globally-unique Z3 Bool per auxiliary name (same-named Bools in one Z3
        # context are the same variable, so per-constraint names must not collide).
        local: dict[str, Any] = {}
        for name in aux_names:
            self._aux_counter += 1
            aux_var = z3.Bool(f'__tseytin_aux_{self._aux_counter}', ctx=ctx)
            local[name] = aux_var
            self.destination_model.auxiliary_variables.append(aux_var)

        def literal_expr(term: str) -> Any:
            negated = term.startswith('-')
            name = term[1:] if negated else term
            if name in local:
                expr = local[name]
            else:
                info = self.destination_model.get_variable(name)
                if info is None:
                    raise FlamaException(f'Unsupported feature: {name}')
                expr = info.sel
            return z3.Not(expr) if negated else expr

        for clause in clauses:
            literals = [literal_expr(term) for term in clause]
            formula = literals[0] if len(literals) == 1 else z3.Or(*literals)
            self.destination_model.add_constraint(formula)

    def _get_expression(self, node: Node, parent: Optional[Node]) -> z3.ExprRef:
        if node.is_term():
            return self._get_term_expression(node, parent)
        if node.is_binary_op():
            return self._get_binary_op_expression(node)
        if node.is_unary_op():
            left_expr = self._get_expression(node.left, node)
            if node.data == ASTOperation.NOT:
                self._check_operand_kinds(node, [(node.left, left_expr)])
                return z3.Not(left_expr)
            raise FlamaException(f'Unsupported unary operator: {node.data}')
        if node.is_aggregate_op():
            return self._get_aggregate_op_expression(node)
        raise FlamaException(f'Unsupported node type: {node}')

    def _get_term_expression(self, node: Node, parent: Optional[Node]) -> z3.ExprRef:
        """Handle terminal node expressions."""
        if parent is None:
            return self._get_root_term_expression(node)
        if isinstance(node.data, str):
            return self._get_str_term_expression(node, parent)
        if isinstance(node.data, bool):
            return z3.BoolVal(node.data, ctx=self.destination_model.ctx)
        if isinstance(node.data, int):
            return z3.IntVal(node.data, ctx=self.destination_model.ctx)
        if isinstance(node.data, float):
            return z3.RealVal(node.data, ctx=self.destination_model.ctx)
        raise FlamaException(f'Unsupported constant type: {type(node.data)}')

    def _get_root_term_expression(self, node: Node) -> z3.ExprRef:
        """Handle a terminal node that is the root of a constraint (no parent)."""
        if not isinstance(node.data, str):
            raise FlamaException(f'Unsupported terminal feature: {type(node.data)}')
        expr = self.destination_model.get_variable(node.data)
        if expr is None:
            raise FlamaException(f'Unsupported feature: {node.data}')
        return expr.sel

    def _get_str_term_expression(self, node: Node, parent: Node) -> z3.ExprRef:
        """Handle a terminal string node that has a parent operator."""
        if node.is_literal():
            # A quoted string literal is a constant, even when it contains '.', so resolve it
            # before interpreting the text as a feature or a Feature.Attribute reference.
            return z3.StringVal(str(node.data).strip("'\""), ctx=self.destination_model.ctx)
        variable = self.destination_model.get_variable(node.data)
        if variable is not None:
            return self._get_feature_term_expression(variable, parent)
        if '.' in node.data:
            return self._get_attribute_term_expression(node.data)
        if node.is_feature() and parent.data not in (ASTOperation.SUM, ASTOperation.AVG):
            # A reference that names nothing (e.g. a misspelled feature). Only sum/avg take a
            # bare name that is not a feature: the attribute they aggregate.
            raise FlamaException(f"'{node.data}' is not a feature of the model")
        return z3.StringVal(node.data.strip("'\""), ctx=self.destination_model.ctx)

    def _get_feature_term_expression(self,
                                     variable: FeatureInfo,
                                     parent: Node) -> z3.ExprRef:
        """Return the Z3 sub-expression for a feature reference given its parent operator."""
        if parent.data in LOGICAL_OPERATORS:
            return variable.sel
        if parent.data in ARITHMETIC_OPERATORS:
            if variable.val is None:
                raise FlamaException(
                    f"Boolean feature '{variable.name}' cannot be used with "
                    f"'{UVL_OPERATORS.get(parent.data, parent.data)}': arithmetic and "
                    "comparison operators need a typed (Integer/Real/String) feature "
                    "or an attribute")
            return variable.val
        if parent.data in AGGREGATION_OPERATORS:
            return variable
        raise FlamaException(f'Unsupported operator: {parent.data}')

    def _get_attribute_term_expression(self, identifier: str) -> z3.ExprRef:
        """Return the Z3 expression for an attribute reference (e.g. 'Feature.attr')."""
        feature_attribute = find_feature_and_attribute(self.destination_model, identifier)
        if feature_attribute is None:
            raise FlamaException(f'Unsupported feature or attribute: {identifier}')
        feature_name, attr_name = feature_attribute
        feature_info = self.destination_model.get_variable(feature_name)
        if feature_info is None:
            raise FlamaException(f'Unsupported feature in attribute: {feature_name}')
        attribute_info = feature_info.attributes.get(attr_name, None)
        if attribute_info is not None:
            return attribute_info['var']
        attribute = self.source_model.get_attribute_by_name(attr_name)
        if attribute is not None:
            return self.destination_model.add_attribute(
                feature_name, attr_name, attribute.attribute_type, None
            )
        raise FlamaException(f'Unsupported attribute: {attr_name} in feature {feature_name}')

    def _get_binary_op_expression(self, node: Node) -> z3.ExprRef:
        """Build a Z3 expression for a binary operator node."""
        left_expr = self._get_expression(node.left, node)
        right_expr = self._get_expression(node.right, node)
        op_fn = _BINARY_OPS.get(node.data)
        if op_fn is None:
            raise FlamaException(f'Unsupported binary operator: {node.data}')
        self._check_operand_kinds(node, [(node.left, left_expr), (node.right, right_expr)])
        return op_fn(left_expr, right_expr)

    @staticmethod
    def _check_operand_kinds(node: Node, operands: list[tuple[Node, Any]]) -> None:
        """Reject operands an operator cannot take, which Z3 reports as a sort mismatch."""
        symbol = UVL_OPERATORS.get(node.data, node.data)
        kinds = [_kind(expr) for _, expr in operands]
        if node.data in LOGICAL_OPERATORS:
            needed = ['Boolean']
        elif node.data in _NUMERIC_ONLY_OPS:
            needed = ['numeric']
        elif node.data in _SAME_KIND_OPS:
            needed = ['Boolean', 'numeric', 'String']
        else:
            needed = ['numeric', 'String']
        for (operand, _), kind in zip(operands, kinds):
            if kind not in needed:
                hint = ('; compare it with a value to get a condition'
                        if needed == ['Boolean'] else '')
                raise FlamaException(
                    f"'{symbol}' needs {' or '.join(needed)} operands: "
                    f"{_describe(operand)} is {kind}{hint}")
        if len(set(kinds)) > 1:
            raise FlamaException(
                f"'{symbol}' cannot combine {_describe(operands[0][0])} ({kinds[0]}) with "
                f"{_describe(operands[1][0])} ({kinds[1]})")

    def _get_aggregate_op_expression(self, node: Node) -> z3.ExprRef:
        """Build a Z3 expression for an aggregation operator node."""
        left_expr = self._get_expression(node.left, node)
        right_expr = None
        if node.right is not None:
            right_expr = self._get_expression(node.right, node)
        if node.data in (ASTOperation.SUM, ASTOperation.AVG):
            return self._get_sum_avg_expression(node, left_expr, right_expr)
        if node.data == ASTOperation.LEN:
            return self._get_len_expression(left_expr)
        if node.data in (ASTOperation.FLOOR, ASTOperation.CEIL):
            name = UVL_OPERATORS.get(node.data, node.data)
            if isinstance(left_expr, FeatureInfo):
                # A feature reference under an aggregate arrives as its FeatureInfo.
                if left_expr.ftype not in (FeatureType.INTEGER, FeatureType.REAL):
                    raise FlamaException(
                        f"{name} needs a numeric feature or attribute: "
                        f"'{left_expr.name}' is {left_expr.ftype.value}")
                left_expr = left_expr.val
            elif not z3.is_arith(left_expr):
                raise FlamaException(
                    f"{name} needs a numeric feature or attribute: "
                    f"got {left_expr}")
            operand = z3.ToReal(left_expr) if z3.is_int(left_expr) else left_expr
            if node.data == ASTOperation.FLOOR:
                return z3.ToReal(z3.ToInt(operand))
            return z3.ToReal(-z3.ToInt(-operand))
        raise FlamaException(f'Unsupported aggregation operator: {node.data}')

    def _get_sum_avg_expression(self,
                                node: Node,
                                left_expr: Any,
                                right_expr: Optional[Any]) -> z3.ExprRef:
        """Build a Z3 expression for SUM or AVG aggregation."""
        if isinstance(left_expr, FeatureInfo):
            attr_name = left_expr.name
        else:
            attr_name = str(left_expr).strip("'\"")
        if self.source_model.get_attribute_by_name(attr_name) is None:
            raise FlamaException(
                f"'{attr_name}' is not a declared attribute: sum/avg take (attribute) or "
                "(attribute, rootFeature); use '+' to add feature values")
        if right_expr is not None:
            if not isinstance(right_expr, FeatureInfo):
                root_name = str(right_expr).strip("'\"")
                raise FlamaException(
                    f"'{root_name}' is not a feature: the second argument of sum/avg "
                    "must be the root feature of the subtree")
            feature = self.source_model.get_feature_by_name(right_expr.name)
            if feature is None:
                raise FlamaException(f'Unsupported feature: {right_expr.name}')
        else:
            feature = self.source_model.root
        self._check_can_be_added(UVL_OPERATORS.get(node.data, str(node.data)), attr_name, feature)
        attributes_vars, selectors = self._collect_attribute_vars(attr_name, feature)
        if node.data == ASTOperation.SUM:
            return z3.Sum(attributes_vars)
        if not attributes_vars:
            raise FlamaException('Cannot compute average over empty set')
        # The average is taken over the *selected* features declaring the attribute, with
        # real division. With none selected it is undefined, so the constraint is false.
        ctx = self.destination_model.ctx
        count = z3.Sum([z3.If(sel, z3.IntVal(1, ctx=ctx), z3.IntVal(0, ctx=ctx))
                        for sel in selectors])
        self._definedness.append(count > 0)
        total = z3.Sum(attributes_vars)
        if z3.is_int(total):
            total = z3.ToReal(total)
        return total / z3.ToReal(count)

    @staticmethod
    def _check_can_be_added(function: str, attr_name: str, root_feature: Feature) -> None:
        """Features may declare one attribute with different types: sum and avg take the
        numeric (and Boolean, as 0/1) ones, and cannot add a text or a list."""
        for feature in get_subtree(root_feature):
            for attribute in feature.get_attributes():
                if attribute.name == attr_name and attribute.attribute_type in (
                        AttributeType.STRING, AttributeType.VECTOR, AttributeType.NESTED):
                    raise FlamaException(
                        f"{function} needs a numeric attribute: '{attr_name}' of feature "
                        f"'{feature.name}' is {attribute.attribute_type.value}")

    def _collect_attribute_vars(self, attr_name: str,
                                root_feature: Feature) -> tuple[list[Any], list[Any]]:
        """Collect the Z3 attribute values (0 when the feature is not selected) declared in
        the subtree rooted at root_feature, and the selectors of the declaring features."""
        attributes_vars = []
        selectors = []
        for feat in get_subtree(root_feature):
            variable = self.destination_model.get_variable(feat.name)
            if variable is None:
                raise FlamaException(f'Unsupported feature: {feat.name}')
            feature_attributes = variable.attributes
            if attr_name in feature_attributes:
                attr_info = feature_attributes[attr_name]
                if attr_info['type'] == AttributeType.INTEGER:
                    zero_val = z3.IntVal(0, ctx=self.destination_model.ctx)
                else:
                    zero_val = z3.RealVal(0.0, ctx=self.destination_model.ctx)
                attributes_vars.append(z3.If(variable.sel, attr_info['var'], zero_val))
                selectors.append(variable.sel)
        return attributes_vars, selectors

    def _get_len_expression(self, left_expr: Any) -> z3.ExprRef:
        """Build a Z3 expression for the LEN aggregation operator."""
        if isinstance(left_expr, FeatureInfo):
            variable = self.destination_model.get_variable(left_expr.name)
            if variable is None:
                raise FlamaException(f'Unsupported feature: {left_expr.name}')
            if variable.ftype != FeatureType.STRING:
                raise FlamaException(
                    f"len needs a String feature or attribute: '{variable.name}' is "
                    f"{variable.ftype.value}")
            return z3.Length(variable.val)
        if '.' in str(left_expr):
            return self._get_len_attribute_expression(str(left_expr))
        raise FlamaException(f'Unsupported LEN operand: {left_expr}')

    def _get_len_attribute_expression(self, identifier: str) -> z3.ExprRef:
        """Build a Z3 Length expression for an attribute reference."""
        feature_attribute = find_feature_and_attribute(self.destination_model, identifier)
        if feature_attribute is None:
            raise FlamaException(f'Unsupported feature or attribute: {identifier}')
        feature_name, attr_name = feature_attribute
        feature_info = self.destination_model.get_variable(feature_name)
        if feature_info is None:
            raise FlamaException(f'Unsupported feature in attribute: {feature_name}')
        attribute_info = feature_info.attributes.get(attr_name, None)
        if attribute_info is None:
            raise FlamaException(
                f'Unsupported attribute: {attr_name} in feature {feature_name}'
            )
        return z3.Length(attribute_info['var'])


def is_valid_feature(model: Z3Model, name: str) -> bool:
    return name in model.features


def is_valid_attribute(model: Z3Model, name: str) -> bool:
    return name in model.attributes


def find_feature_and_attribute(model: Z3Model, identifier: str) -> Optional[tuple[str, str]]:
    parts = identifier.split('.')
    n = len(parts)
    if n == 0:
        return None
    for i in range(1, n):
        feature_parts = parts[:i]
        feature = ".".join(feature_parts)
        attribute_parts = parts[i:]
        attribute = ".".join(attribute_parts)
        if is_valid_feature(model, feature) and is_valid_attribute(model, attribute):
            return (feature, attribute)
    return None


def is_feature_ancestor(feature: Feature, possible_ancestor: Feature) -> bool:
    """Check if possible_ancestor is an ancestor of feature in the feature tree."""
    parent = feature.parent
    while parent is not None:
        if parent == possible_ancestor:
            return True
        parent = parent.parent
    return False


def get_subtree(feature: Feature) -> list[Feature]:
    """Get all features in the subtree rooted at feature (including itself)."""
    subtree = [feature]
    for relation in feature.get_relations():
        for child in relation.children:
            subtree.extend(get_subtree(child))
    return subtree
