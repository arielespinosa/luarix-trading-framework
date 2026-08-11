# Integración con luarix-orchestator

`luarix-orchestator` ejecuta los grafos de estrategia. Consume este paquete a
través de **adaptadores** (`workflow/adapters/`) que traducen entre su dominio
propio y el de aquí.

## Instalación

Es un **extra opcional** (`adapters`):

```bash
pip install -e ../luarix-trading-framework[binance,bitunix]
```

## Imports perezosos

Los adaptadores importan `luarix_trading.*` **dentro de los métodos**, no arriba
del módulo:

```python
def place_market_order(self, symbol, side, quantity):
    from luarix_trading.core.models.orders import OrderType   # noqa: PLC0415
    ...
```

Es deliberado y correcto: `workflow.adapters` tiene que poder importarse sin el
framework instalado. Solo **invocar** uno de esos métodos lo exige de verdad.

!!! tip "Mantén el patrón"
    Si añades un import de `luarix_trading.*`, ponlo dentro del método con el
    `# noqa: PLC0415` y la nota. Un import a nivel de módulo rompería la
    instalación sin el extra.

## Inversión de dependencias

El orquestador **no usa** los enums de este paquete en su dominio. Tiene los
suyos (`workflow.trading_nodes.ports`) y traduce en el adaptador:

```python
_EXTERNAL_STATUS_TO_ORDER_STATUS = {
    "NEW": OrderStatus.SUBMITTED,
    "PARTIALLY_FILLED": OrderStatus.SUBMITTED,
    "FILLED": OrderStatus.FILLED,
    "CANCELED": OrderStatus.REJECTED,
    "REJECTED": OrderStatus.REJECTED,
}
```

Está bien así: el dominio del orquestador no debe depender del vocabulario
exacto de una librería externa. **La traducción vive en el adaptador, nunca en
la acción de nodo.**

---

## Cambios que ROMPEN los adaptadores actuales

!!! danger "Tres llamadas que ya no funcionan"

### 1. `get_positions()` devuelve una lista, no un dict

```python
# TradingFrameworkBrokerAdapter.get_positions -- ROTO
def get_positions(self) -> dict[str, float]:
    return dict(self.broker.get_positions())     # ❌ TypeError
```

```python
# ARREGLADO
def get_positions(self) -> dict[str, float]:
    posiciones = self.broker.get_positions()
    # El puerto de este repo espera {símbolo: cantidad}. La cantidad se firma
    # acá porque `BrokerPosition.quantity` es siempre positiva y la dirección
    # va en `side` -- ver la doc de BrokerPosition.
    return {
        p.symbol: (p.quantity if p.side == "LONG" else -p.quantity)
        for p in posiciones
    }
```

!!! warning "Decide qué significa tu `dict[str, float]`"
    Si el puerto `BrokerGateway` espera cantidades **firmadas** (negativo =
    corto), usa el fragmento de arriba. Si espera positivas, quita el signo,
    **pero entonces el puerto pierde la dirección** — y eso ya es un defecto del
    puerto, no de la traducción.

    Lo más limpio sería que `BrokerGateway.get_positions()` devolviera algo con
    dirección. `BrokerPosition` ya la tiene.

### 2. `get_open_orders()` devuelve `OrderInfo`, no dicts

```python
# ROTO: _external_order_info espera un dict crudo
return [self._external_order_info(raw) for raw in self.broker.get_open_orders(symbol=symbol)]
```

La buena noticia: `_external_order_info` **ya no hace falta**. Era un
best-effort sobre alias de clave (`order_id` / `orderId` / `id`, `origQty` /
`qty`) porque cada broker devolvía una forma propia — su propio docstring lo
reconocía como "sin verificar todavía contra un broker real".

Eso es exactamente lo que hace ahora `OrderInfo`, y sí está verificado y
cubierto por tests.

```python
# ARREGLADO
def get_open_orders(self, symbol=None) -> list[OpenOrderInfo]:
    from luarix_trading.brokers.paper import PaperBroker   # noqa: PLC0415

    if isinstance(self.broker, PaperBroker):
        return [...]        # el camino de papel se queda igual

    return [
        OpenOrderInfo(
            order_identifier=o.order_id,
            symbol=o.symbol,
            side=OrderSide.BUY if o.side and o.side.value == "BUY" else OrderSide.SELL,
            quantity=o.quantity,
            price=o.price,
        )
        for o in self.broker.get_open_orders(symbol=symbol)
    ]
```

`symbol=` sigue funcionando como keyword: la firma es
`get_open_orders(market="spot", symbol=None)`.

!!! warning "El spot de Bitunix exige símbolo"
    `get_open_orders(symbol=None)` contra Bitunix spot **levanta**
    `BitunixApiError`. No es un fallo: su endpoint no permite listar toda la
    cuenta, y devolver `[]` haría creer que está limpia. El adaptador tiene que
    pasar símbolo o capturar.

### 3. `market` no llega a ninguna parte

Todas las llamadas de los adaptadores usan el default `"spot"`:

```python
self.broker.get_positions()                       # spot
self.broker.get_balance()                          # spot
self.broker.market_data_provider.get_last_candles(symbol=..., interval=..., limit=...)
```

!!! danger "Un grafo en futuros está operando/leyendo SPOT"
    Es el mismo bug que ya se arregló en la colocación de órdenes
    (`OrderRequest.market`) pero que sigue vivo en las **consultas** de los
    adaptadores.

    Los puertos (`BrokerGateway`, `MarketDataGateway`) no tienen el concepto de
    mercado. Hay dos salidas:

    1. **Añadir `market` a los puertos** y propagarlo desde la configuración del
       grafo. Es lo correcto a largo plazo.
    2. **Fijarlo en el adaptador** al construirlo:

       ```python
       class TradingFrameworkBrokerAdapter(BrokerGateway):
           def __init__(self, broker, market: str = "spot"):
               self.broker = broker
               self.market = market

           def get_positions(self):
               posiciones = self.broker.get_positions(market=self.market)
               ...
       ```

       Menos invasivo: un adaptador por mercado, y el grafo elige cuál instancia.

---

## El adaptador de datos de mercado

```python
candles = self.broker.market_data_provider.get_last_candles(
    symbol=symbol, interval=timeframe, limit=candle_count
)
if isinstance(candles, pandas_module.DataFrame):
    return candles
return pandas_module.DataFrame([candle.__dict__ for candle in candles])
```

Ese `isinstance` existía porque el tipo de retorno **variaba según el broker**:
Binance devolvía un `DataFrame` y Bitunix una lista.

Ya no hace falta: se puede pedir el formato explícito.

```python
def get_recent_candles(self, symbol, timeframe, candle_count):
    import pandas as pandas_module
    from luarix_trading.brokers.market_data.provider import DataFormat   # noqa: PLC0415

    return self.broker.market_data_provider.get_last_candles(
        symbol, timeframe, candle_count,
        market=self.market,
        format=DataFormat.OHLCV,      # siempre DataFrame
    )
```

`DataFormat.OHLCV` devuelve columnas `date, open, high, low, close, volume,
close_time` — más limpio que `candle.__dict__`, que arrastra `symbol`,
`timeframe` e `is_closed` a un DataFrame de precios.

!!! tip "O usa el atajo del contrato"
    `broker.get_candles(...)` devuelve `list[Candle]` **siempre**, sin importar
    el broker. Si prefieres tipos del dominio a un DataFrame, es el camino.

---

## `PaperBroker`: los caminos especiales siguen siendo necesarios

El adaptador tiene ramas `isinstance(self.broker, PaperBroker)` para
`get_open_orders` y `cancel_open_orders`. **Siguen haciendo falta**: el
simulador no tiene `account_data_provider`, así que esos métodos levantan
`NotImplementedError` a propósito.

```python
if isinstance(self.broker, PaperBroker):
    return [
        self._paper_order_info(order)
        for order in self.broker.state.pending_orders
        if not order.is_oco_leg and (symbol is None or order.symbol.upper() == symbol.upper())
    ]
```

El filtro `is_oco_leg` es correcto: las patas de un OCO no son órdenes de
**entrada** esperando, son la salida de una posición ya abierta.

!!! tip "Alternativa: comprobar la capacidad en vez del tipo"
    ```python
    if getattr(self.broker, "account_data_provider", None) is None:
        ...   # camino local
    ```

    Menos frágil que `isinstance`: funcionaría también con `MT5Broker`, que está
    en la misma situación y hoy reventaría.

---

## Estadísticas

`backtest_runner.py` importa `BacktestStats`:

```python
from luarix_trading.core.stats import BacktestStats   # noqa: PLC0415
```

Sin cambios en esta revisión.

!!! warning "`total_fees` no son comisiones"
    En `core/stats.py`, `total_fees` es un **residuo de cuadre** entre la suma de
    P&L de operaciones cerradas y la variación de capital. Solo coincide con las
    comisiones cuando no queda nada abierto.

    Con 0 operaciones cerradas, `total_fees` acaba siendo la variación de
    capital entera — de ahí un informe con `total_pnl` y `total_fees` idénticos.
    Acumula la comisión **real** de cada fill (`ExecutionReportFactory.parse()`
    → `commission_paid`) en tu propio contador.

---

## `ExecutionReportFactory`

`position_tracking.py` lo importa para procesar eventos del simulador:

```python
from luarix_trading.brokers.paper import ExecutionReportFactory   # noqa: PLC0415

p = ExecutionReportFactory.parse(report)
p.execution_type     # "NEW" | "TRADE" | "CANCELED" | "REJECTED" | "EXPIRED"
p.fill_price
p.quantity
p.commission_paid    # n × L: lo que de verdad salió de la caja
p.direction          # "LONG" | "SHORT"
```

Sin cambios.

---

## Oportunidades nuevas

Métodos que antes no existían y que los nodos podrían aprovechar:

| Método | Para qué |
|---|---|
| `broker.get_order(symbol, id, market)` | Estado real de una orden, incluso cerrada. Reemplaza cualquier inferencia sobre la lista de pendientes |
| `broker.get_last_candle(...)` | Sin pasar por `market_data_provider` ni por un DataFrame |
| `broker.get_balance(market, asset)` | Sin traerse ~400 activos para leer uno |
| `broker.set_leverage(symbol, n)` | Un nodo de configuración de futuros |
| `broker.supports_futures` | Ramificar antes de intentar algo imposible |

---

## Checklist de migración

- [ ] `TradingFrameworkBrokerAdapter.get_positions` → adaptar a
      `list[BrokerPosition]`.
- [ ] `TradingFrameworkBrokerAdapter.get_open_orders` → adaptar a `OrderInfo`;
      borrar `_external_order_info`.
- [ ] Decidir cómo llega `market` a los adaptadores (puerto o constructor).
- [ ] `TradingFrameworkMarketDataAdapter` → usar `format=DataFormat.OHLCV` y
      quitar el `isinstance`.
- [ ] Considerar `getattr(broker, "account_data_provider", None)` en vez de
      `isinstance(..., PaperBroker)`.
- [ ] Revisar los tests que usan `broker.get_positions()` / `get_open_orders()`.
