from unittest import TestCase
from unittest.mock import MagicMock, patch

from django.test import TestCase as DjangoTestCase

from workflows.execution.live_manager import resolve_broker_account_for_on_candle
from workflows.viewsets.catalog import NodeCatalogView


class ResolveBrokerAccountForOnCandleTests(TestCase):
    """`resolve_broker_account_for_on_candle` is what a real live deployment
    already used to pick which `BrokerAccount` feeds an "On Candle" node --
    now also consulted by single-node Execute (`node_execution.py`) so
    testing behaves identically to going live. These tests cover the new
    piece: a concrete Broker sub-node's own "Account" param
    (0045_broker_account_param) should win over "first active account for
    this provider" when set, but degrade gracefully (not crash, not leak a
    stale/foreign account) when it doesn't resolve to anything real."""

    def _make_node_with_subnode(self, subnode_type_id, subnode_config=None):
        subnode = MagicMock(type_id=subnode_type_id, config=subnode_config or {})
        subnode.type.node_kind = "subnode"
        edge = MagicMock(source_node=subnode)
        node = MagicMock()
        node.incoming_edges.filter.return_value.select_related.return_value.first.return_value = edge
        return node

    def _make_graph(self, data_broker_account=None):
        graph = MagicMock(data_broker_account=data_broker_account)
        graph.strategy.owner = "owner-1"
        return graph

    def test_explicit_account_param_wins_over_first_active(self):
        node = self._make_node_with_subnode("binance", {"account": "42"})
        graph = self._make_graph()
        explicit_account = MagicMock()

        with patch("workflows.execution.live_manager.BrokerAccount") as mock_ba:
            # Only ONE `.first()` call is expected -- the pk-scoped lookup
            # resolves immediately, so the "first active" fallback query
            # must never even run. `side_effect` with a single item makes
            # a second, unwanted call fail loudly (StopIteration) instead
            # of silently succeeding.
            mock_ba.objects.filter.return_value.first.side_effect = [explicit_account]
            result = resolve_broker_account_for_on_candle(node, graph)

        self.assertEqual(result, explicit_account)
        call_kwargs = mock_ba.objects.filter.call_args_list[0].kwargs
        self.assertEqual(call_kwargs.get("pk"), "42")
        self.assertEqual(call_kwargs.get("broker_id"), "BINANCE")
        self.assertEqual(call_kwargs.get("owner"), "owner-1")

    def test_stale_explicit_account_falls_back_to_first_active(self):
        """The id points at an account that no longer resolves (deleted,
        deactivated, or reassigned to a different provider/owner) -- must
        NOT error out; falls back to "first active account for this
        provider", same as if no account had been explicitly chosen."""
        node = self._make_node_with_subnode("binance", {"account": "999"})
        graph = self._make_graph()
        fallback_account = MagicMock()

        with patch("workflows.execution.live_manager.BrokerAccount") as mock_ba:
            mock_ba.objects.filter.return_value.first.side_effect = [None, fallback_account]
            result = resolve_broker_account_for_on_candle(node, graph)

        self.assertEqual(result, fallback_account)
        self.assertEqual(mock_ba.objects.filter.call_count, 2)

    def test_no_account_param_set_goes_straight_to_first_active(self):
        """Every graph saved before this param existed (default `""`) must
        behave exactly as before -- one query, no pk lookup attempted."""
        node = self._make_node_with_subnode("binance", {})
        graph = self._make_graph()
        fallback_account = MagicMock()

        with patch("workflows.execution.live_manager.BrokerAccount") as mock_ba:
            mock_ba.objects.filter.return_value.first.side_effect = [fallback_account]
            result = resolve_broker_account_for_on_candle(node, graph)

        self.assertEqual(result, fallback_account)
        mock_ba.objects.filter.assert_called_once()
        call_kwargs = mock_ba.objects.filter.call_args.kwargs
        self.assertNotIn("pk", call_kwargs)

    def test_no_broker_subnode_connected_falls_back_to_graph_level_account(self):
        node = MagicMock()
        node.incoming_edges.filter.return_value.select_related.return_value.first.return_value = None
        graph_account = MagicMock()
        graph = self._make_graph(data_broker_account=graph_account)

        result = resolve_broker_account_for_on_candle(node, graph)

        self.assertEqual(result, graph_account)


class NodeCatalogProviderCodeTests(DjangoTestCase):
    """`NodeCatalogView` stitches `CONCRETE_BROKER_PROVIDER`
    (`workflows/execution/nodes/_shared.py`) onto the concrete broker
    sub-node definitions, so the frontend can drop its own hand-maintained
    copy (`broker-account-field.tsx`) -- see the plan of enum
    de-duplication."""

    def test_concrete_broker_subnodes_get_their_provider_code(self):
        response = NodeCatalogView().get(request=None)
        by_type = {d["type"]: d for d in response.data["definitions"]}

        self.assertEqual(by_type["binance"].get("provider_code"), "BINANCE")
        self.assertEqual(by_type["bitunix"].get("provider_code"), "BITUNIX")
        self.assertEqual(by_type["kucoin"].get("provider_code"), "KUCOIN")

    def test_unrelated_node_types_get_no_provider_code(self):
        response = NodeCatalogView().get(request=None)
        by_type = {d["type"]: d for d in response.data["definitions"]}

        self.assertNotIn("provider_code", by_type["get-candles"])
        self.assertNotIn("provider_code", by_type["broker"])
