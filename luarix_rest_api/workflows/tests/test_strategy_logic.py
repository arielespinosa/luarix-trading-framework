from unittest import TestCase

from workflows.execution.nodes.strategy_logic import EntryConditionExecutor, NumericThresholdExecutor, WeightedScoreExecutor
from workflows.execution.types import NodeExecutionResult
from workflows.tests._fakes import FakeEdge, FakeNode, make_state


class WeightedScoreExecutorTests(TestCase):
    def test_sums_the_weight_of_each_truthy_connected_port(self):
        node = FakeNode(
            config={"weight_a": 30, "weight_b": 20, "weight_c": 15},
            incoming_edges=[
                FakeEdge(source_node_id=1, client_id="a", target_port="a"),
                FakeEdge(source_node_id=2, client_id="b", target_port="b"),
                FakeEdge(source_node_id=3, client_id="c", target_port="c"),
            ],
        )
        state = make_state(node_outputs={
            1: NodeExecutionResult(output=True),
            2: NodeExecutionResult(output=False),
            3: NodeExecutionResult(output=True),
        })

        result = WeightedScoreExecutor().execute(node, state)

        self.assertEqual(result.output, 45.0)  # a(30) + c(15), b no dispara
        self.assertEqual(result.context_key, "score")

    def test_unconnected_port_never_contributes_even_with_a_weight_configured(self):
        node = FakeNode(config={"weight_a": 30, "weight_b": 20})  # b nunca cableado
        state = make_state(node_outputs={})

        result = WeightedScoreExecutor().execute(node, state)

        self.assertEqual(result.output, 0.0)

    def test_dynamically_added_port_beyond_a_f_is_read_generically(self):
        """Un puerto agregado con "+" se llama "in7"/"in8"/... (no una
        letra) -- el executor ya lo lee de forma genérica por su id real,
        sin estar limitado a a/b/c/d/e/f."""
        node = FakeNode(
            config={"weight_in7": 25},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="extra", target_port="in7")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output=True)})

        result = WeightedScoreExecutor().execute(node, state)

        self.assertEqual(result.output, 25.0)

    def test_blank_or_invalid_weight_contributes_zero_instead_of_crashing(self):
        node = FakeNode(
            config={"weight_a": "", "weight_b": "not-a-number"},
            incoming_edges=[
                FakeEdge(source_node_id=1, client_id="a", target_port="a"),
                FakeEdge(source_node_id=2, client_id="b", target_port="b"),
            ],
        )
        state = make_state(node_outputs={
            1: NodeExecutionResult(output=True),
            2: NodeExecutionResult(output=True),
        })

        result = WeightedScoreExecutor().execute(node, state)

        self.assertEqual(result.output, 0.0)

    def test_no_connected_ports_gives_zero(self):
        node = FakeNode(config={"weight_a": 30})
        state = make_state(node_outputs={})

        result = WeightedScoreExecutor().execute(node, state)

        self.assertEqual(result.output, 0.0)

    def test_truthy_output_not_bare_bool_still_counts(self):
        """Un IF conectado emite un dict de detalle (`{"result": True, ...}`),
        no un bool -- `truthy_output` (no `bool()` a secas) es lo que hace
        que esto cuente según su `result`, no según "el dict no está vacío"."""
        node = FakeNode(
            config={"weight_a": 10},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="if_node", target_port="a")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output={"result": False, "conditions": []})})

        result = WeightedScoreExecutor().execute(node, state)

        self.assertEqual(result.output, 0.0)


class NumericThresholdExecutorTests(TestCase):
    def test_blank_field_compares_raw_upstream_number_directly(self):
        """Regresión: con `field=""` (el default real del catálogo, no
        `None`), comparar el número crudo de un upstream (ej. Weighted
        Score) estaba roto -- devolvía False siempre. Caso de uso #1 del
        propio nodo, documentado pero nunca alcanzable en la práctica."""
        node = FakeNode(
            config={"field": "", "comparator": "gte", "threshold": "50"},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="score")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output=60.0)})

        result = NumericThresholdExecutor().execute(node, state)

        self.assertTrue(result.output)

    def test_blank_field_below_threshold_is_false(self):
        node = FakeNode(
            config={"field": "", "comparator": "gte", "threshold": "50"},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="score")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output=40.0)})

        result = NumericThresholdExecutor().execute(node, state)

        self.assertFalse(result.output)

    def test_field_extracts_dict_key_and_compares_lte(self):
        """Caso real de la estrategia (ipda-strategy-graph.js): estocástico
        en sobreventa, slow_k <= 20."""
        node = FakeNode(
            config={"field": "slow_k", "comparator": "lte", "threshold": "20"},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="stoch")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output={"slow_k": 15.0, "slow_d": 18.0})})

        result = NumericThresholdExecutor().execute(node, state)

        self.assertTrue(result.output)

    def test_near_comparator_within_tolerance_is_true(self):
        """Caso real: cierre pegado a la banda superior de BB50, dentro
        del 0.5%."""
        node = FakeNode(
            config={"field": "close", "comparator": "near", "reference_field": "upper", "tolerance_pct": 0.5},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="bb50")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output={"close": 100.0, "upper": 100.3})})

        result = NumericThresholdExecutor().execute(node, state)

        self.assertTrue(result.output)

    def test_near_comparator_outside_tolerance_is_false(self):
        node = FakeNode(
            config={"field": "close", "comparator": "near", "reference_field": "upper", "tolerance_pct": 0.5},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="bb50")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output={"close": 100.0, "upper": 102.0})})

        result = NumericThresholdExecutor().execute(node, state)

        self.assertFalse(result.output)

    def test_near_comparator_missing_reference_field_returns_false_not_crash(self):
        node = FakeNode(
            config={"field": "close", "comparator": "near", "reference_field": "typo_field"},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="bb50")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output={"close": 100.0, "upper": 100.3})})

        result = NumericThresholdExecutor().execute(node, state)

        self.assertFalse(result.output)

    def test_blank_tolerance_pct_falls_back_to_default_not_crash(self):
        node = FakeNode(
            config={"field": "close", "comparator": "near", "reference_field": "upper", "tolerance_pct": ""},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="bb50")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output={"close": 100.0, "upper": 100.3})})

        result = NumericThresholdExecutor().execute(node, state)

        self.assertTrue(result.output)  # 0.3% de distancia, sigue dentro del default 0.5%

    def test_threshold_as_expression_resolves_from_another_node(self):
        """`threshold` es `expression_toggle` en el catálogo -- en modo
        Expression el frontend guarda el token como string, resuelto acá
        vía `resolve_node_template`."""
        node = FakeNode(
            config={"field": "", "comparator": "gte", "threshold": '{{ $node["min_score"].json.value }}'},
            incoming_edges=[
                FakeEdge(source_node_id=1, client_id="score"),
                FakeEdge(source_node_id=2, client_id="min_score"),
            ],
        )
        state = make_state(node_outputs={
            1: NodeExecutionResult(output=60.0),
            2: NodeExecutionResult(output=50.0),
        })

        result = NumericThresholdExecutor().execute(node, state)

        self.assertTrue(result.output)

    def test_threshold_unresolved_expression_falls_back_to_zero_not_crash(self):
        node = FakeNode(
            config={"field": "", "comparator": "gte", "threshold": '{{ $node["missing"].json.value }}'},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="score")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output=60.0)})

        result = NumericThresholdExecutor().execute(node, state)

        self.assertTrue(result.output)  # token no resuelto -> threshold cae a 0.0, 60 >= 0

    def test_threshold_fixed_mode_real_number_does_not_crash(self):
        """En modo Fixed, el widget tipado (`<Input type="number">`) escribe
        un número Python real, no un string -- `resolve_node_template`
        crashearía si se lo pasara directo (no tiene guard de tipo). Cubre
        la regresión real: antes de este fix, `threshold` SIEMPRE llegaba
        como string (el viejo `ExpressionValueField` sin tipar), así que
        nunca se había ejercitado este camino."""
        node = FakeNode(
            config={"field": "", "comparator": "gte", "threshold": 50},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="score")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output=60.0)})

        result = NumericThresholdExecutor().execute(node, state)

        self.assertTrue(result.output)

    def test_field_as_expression_resolves_from_another_node(self):
        """`field` ahora es `expression_toggle` -- permite elegir QUÉ clave
        comparar dinámicamente (ej. desde un Get Variable que guarda el
        nombre de la clave), no solo un valor fijo."""
        node = FakeNode(
            config={"field": '{{ $node["field_name"].json.value }}', "comparator": "lte", "threshold": "20"},
            incoming_edges=[
                FakeEdge(source_node_id=1, client_id="stoch"),
                FakeEdge(source_node_id=2, client_id="field_name"),
            ],
        )
        state = make_state(node_outputs={
            1: NodeExecutionResult(output={"slow_k": 15.0, "slow_d": 18.0}),
            2: NodeExecutionResult(output="slow_k"),
        })

        result = NumericThresholdExecutor().execute(node, state)

        self.assertTrue(result.output)

    def test_reference_field_as_expression_resolves_from_another_node(self):
        node = FakeNode(
            config={
                "field": "close", "comparator": "near",
                "reference_field": '{{ $node["ref_name"].json.value }}',
            },
            incoming_edges=[
                FakeEdge(source_node_id=1, client_id="bb50"),
                FakeEdge(source_node_id=2, client_id="ref_name"),
            ],
        )
        state = make_state(node_outputs={
            1: NodeExecutionResult(output={"close": 100.0, "upper": 100.3}),
            2: NodeExecutionResult(output="upper"),
        })

        result = NumericThresholdExecutor().execute(node, state)

        self.assertTrue(result.output)

    def test_tolerance_pct_as_expression_resolves_from_another_node(self):
        node = FakeNode(
            config={
                "field": "close", "comparator": "near", "reference_field": "upper",
                "tolerance_pct": '{{ $node["risk_tol"].json.value }}',
            },
            incoming_edges=[
                FakeEdge(source_node_id=1, client_id="bb50"),
                FakeEdge(source_node_id=2, client_id="risk_tol"),
            ],
        )
        state = make_state(node_outputs={
            1: NodeExecutionResult(output={"close": 100.0, "upper": 102.0}),
            2: NodeExecutionResult(output=5.0),  # 5% de tolerancia, 2% de distancia real
        })

        result = NumericThresholdExecutor().execute(node, state)

        self.assertTrue(result.output)

    def test_no_matching_upstream_returns_false(self):
        node = FakeNode(config={"field": "", "comparator": "gte", "threshold": "50"})
        state = make_state(node_outputs={})

        result = NumericThresholdExecutor().execute(node, state)

        self.assertFalse(result.output)


class EntryConditionExecutorTests(TestCase):
    def test_and_logic_requires_every_connected_input(self):
        node = FakeNode(
            config={"logic": "and"},
            incoming_edges=[
                FakeEdge(source_node_id=1, client_id="a", target_port="a"),
                FakeEdge(source_node_id=2, client_id="b", target_port="b"),
            ],
        )
        state = make_state(node_outputs={
            1: NodeExecutionResult(output=True),
            2: NodeExecutionResult(output=True),
        })

        result = EntryConditionExecutor().execute(node, state)

        self.assertEqual(result.output, {"result": True, "logic": "and", "inputs": {"a": True, "b": True}})

    def test_and_logic_false_when_one_input_is_falsy(self):
        node = FakeNode(
            config={"logic": "and"},
            incoming_edges=[
                FakeEdge(source_node_id=1, client_id="a", target_port="a"),
                FakeEdge(source_node_id=2, client_id="b", target_port="b"),
            ],
        )
        state = make_state(node_outputs={
            1: NodeExecutionResult(output=True),
            2: NodeExecutionResult(output=False),
        })

        result = EntryConditionExecutor().execute(node, state)

        self.assertFalse(result.output["result"])
        self.assertEqual(result.output["inputs"], {"a": True, "b": False})

    def test_or_logic_true_when_any_input_is_truthy(self):
        node = FakeNode(
            config={"logic": "or"},
            incoming_edges=[
                FakeEdge(source_node_id=1, client_id="a", target_port="a"),
                FakeEdge(source_node_id=2, client_id="b", target_port="b"),
            ],
        )
        state = make_state(node_outputs={
            1: NodeExecutionResult(output=False),
            2: NodeExecutionResult(output=True),
        })

        result = EntryConditionExecutor().execute(node, state)

        self.assertTrue(result.output["result"])

    def test_defaults_to_and_when_logic_not_configured(self):
        node = FakeNode(
            incoming_edges=[
                FakeEdge(source_node_id=1, client_id="a", target_port="a"),
                FakeEdge(source_node_id=2, client_id="b", target_port="b"),
            ],
        )
        state = make_state(node_outputs={
            1: NodeExecutionResult(output=True),
            2: NodeExecutionResult(output=False),
        })

        result = EntryConditionExecutor().execute(node, state)

        self.assertEqual(result.output["logic"], "and")
        self.assertFalse(result.output["result"])

    def test_no_connected_inputs_returns_false_with_empty_inputs(self):
        node = FakeNode(config={"logic": "or"})
        result = EntryConditionExecutor().execute(node, make_state())

        self.assertEqual(result.output, {"result": False, "logic": "or", "inputs": {}})

    def test_dynamically_added_port_beyond_a_b_c_is_read_generically(self):
        """Un puerto agregado con "+" se llama "in4"/"in5"/... (no una letra
        más) -- mismo `_input_values` genérico que `weighted-score` ya usa,
        así que ya funciona sin código extra."""
        node = FakeNode(
            config={"logic": "and"},
            incoming_edges=[
                FakeEdge(source_node_id=1, client_id="a", target_port="a"),
                FakeEdge(source_node_id=2, client_id="extra", target_port="in4"),
            ],
        )
        state = make_state(node_outputs={
            1: NodeExecutionResult(output=True),
            2: NodeExecutionResult(output=True),
        })

        result = EntryConditionExecutor().execute(node, state)

        self.assertTrue(result.output["result"])
        self.assertEqual(result.output["inputs"], {"a": True, "in4": True})

    def test_dict_shaped_input_uses_truthy_output_not_bare_bool(self):
        """Un IF conectado emite un dict de detalle (`{"result": False,
        "conditions": [...]}`), no un bool -- `truthy_output` (no `bool()` a
        secas) es lo que hace que esto cuente según su `result`, no según
        "el dict no está vacío" (que sería SIEMPRE truthy)."""
        node = FakeNode(
            config={"logic": "and"},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="if_node", target_port="a")],
        )
        state = make_state(node_outputs={1: NodeExecutionResult(output={"result": False, "conditions": []})})

        result = EntryConditionExecutor().execute(node, state)

        self.assertFalse(result.output["result"])
        self.assertEqual(result.output["inputs"], {"a": False})

    def test_disconnected_edge_with_no_upstream_result_counts_as_falsy(self):
        node = FakeNode(
            config={"logic": "and"},
            incoming_edges=[FakeEdge(source_node_id=1, client_id="a", target_port="a")],
        )
        result = EntryConditionExecutor().execute(node, make_state(node_outputs={}))

        self.assertFalse(result.output["result"])
        self.assertEqual(result.output["inputs"], {"a": False})
