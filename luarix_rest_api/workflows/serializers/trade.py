from rest_framework import serializers

from workflows.models.trade import Order, OrderRole, Trade


class StrategyTradeOrderSerializer(serializers.ModelSerializer):
    """Una de las tres patas de un `Trade` (entrada / TP / SL) tal como la ve
    la UI. `client_order_id` no se expone: lleva el prefijo `run{pk}-` que
    inventa `position_manager.create_pending_trade` para no chocar con la
    unicidad de tabla, y no significa nada fuera del backend. El que el
    usuario puede pegar en el exchange para buscar la orden es
    `exchange_order_id`."""

    class Meta:
        model = Order
        fields = [
            "id", "role", "order_type", "side", "quantity", "price", "stop_price",
            "status", "exchange_order_id", "fill_price", "filled_at",
        ]
        read_only_fields = fields


class StrategyTradeSerializer(serializers.ModelSerializer):
    """Una operación REAL (o de simulador) de una estrategia, para las tablas
    de "Executions"/"Recent Executions"/"Operations".

    Nada que ver con `backtesting.Trade` -- ése vive por corrida de backtest y
    es virtual. Este es el `workflows.models.trade.Trade` que
    `nodes/execution.py::_record_entry` escribe EN EL MOMENTO de colocar la
    orden, con el `venue` que dice si salió al exchange de verdad o la recibió
    el `PaperBroker`.

    Se exponen DOS estados a propósito, porque son preguntas distintas y la
    tabla necesita las dos:

    · `status` -- el del `Trade`: PENDING / ACTIVE / CLOSED_TP / CLOSED_SL /
      CANCELLED. Es el ciclo de vida de la POSICIÓN.
    · `entry_status` -- el de la orden de entrada en el exchange: NEW /
      PARTIALLY_FILLED / FILLED / CANCELED / REJECTED. Es lo que el usuario ve
      si abre el broker en otra pestaña.

    Un `Trade` en PENDING con `entry_status="CANCELED"` (cancelada a mano en
    el broker y reconciliada por `order_tracker`) es exactamente el caso que
    motivó separarlos."""

    direction = serializers.SerializerMethodField()
    venue = serializers.SerializerMethodField()
    market = serializers.SerializerMethodField()
    exits_attached = serializers.SerializerMethodField()
    entry_status = serializers.SerializerMethodField()
    entry_order_type = serializers.SerializerMethodField()
    exchange_order_id = serializers.SerializerMethodField()
    orders = StrategyTradeOrderSerializer(many=True, read_only=True)
    run_id = serializers.IntegerField(source="workflow_run_id", read_only=True)
    run_mode = serializers.CharField(source="workflow_run.run_mode", read_only=True)
    entry_node_label = serializers.SerializerMethodField()

    class Meta:
        model = Trade
        fields = [
            "id", "symbol", "side", "direction", "status",
            "quantity", "entry_price", "tp_price", "sl_price", "exit_price",
            "pnl", "pnl_pct", "exit_reason",
            "signal_time", "fill_time", "exit_time", "created_at",
            "venue", "market", "exits_attached",
            "entry_status", "entry_order_type", "exchange_order_id",
            "run_id", "run_mode", "entry_node_label", "orders",
        ]
        read_only_fields = fields

    def get_direction(self, trade: Trade) -> str:
        return "LONG" if trade.side == "BUY" else "SHORT"

    def get_venue(self, trade: Trade) -> str:
        # Los `Trade` creados antes de que `venue` existiera no lo tienen. Se
        # informan como "unknown" y no como "paper": la UI los marca en vez de
        # afirmar algo que nadie comprobó.
        return (trade.metadata or {}).get("venue") or "unknown"

    def get_market(self, trade: Trade) -> str:
        return (trade.metadata or {}).get("market") or "spot"

    def get_exits_attached(self, trade: Trade) -> bool:
        return bool((trade.metadata or {}).get("exits_attached"))

    def _entry(self, trade: Trade) -> Order | None:
        # `trade.entry_order` recorre `self.orders.all()`, así que con el
        # `prefetch_related("orders")` del viewset no dispara query por fila.
        return trade.entry_order

    def get_entry_status(self, trade: Trade) -> str | None:
        entry = self._entry(trade)
        return entry.status if entry else None

    def get_entry_order_type(self, trade: Trade) -> str | None:
        entry = self._entry(trade)
        return entry.order_type if entry else None

    def get_exchange_order_id(self, trade: Trade) -> str | None:
        entry = self._entry(trade)
        return entry.exchange_order_id if entry else None

    def get_entry_node_label(self, trade: Trade) -> str | None:
        """Qué nodo colocó la orden. `label` es un override MANUAL y casi
        siempre está vacío (el rótulo real se calcula al vuelo desde
        `NodeDefinition.label_template`, que este serializer no tiene por qué
        replicar) -- de ahí el fallback a `client_id`, que al menos identifica
        el nodo en el canvas."""
        node = trade.entry_node
        if node is None:
            return None
        return node.label or node.client_id
