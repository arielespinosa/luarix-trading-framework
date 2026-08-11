# Integración con luarix-web-server

`luarix-web-server` es el backend Django. Guarda las credenciales de **cada
usuario** cifradas en reposo y construye un `Broker` por cuenta.

## Instalación

```bash
pip install -e ../luarix-trading-framework[binance,bitunix]
```

## Estado actual: los imports están rotos

!!! danger "Hay que arreglar esto antes de nada"
    Un *find-and-replace* mal hecho dejó `marketdata/services.py` con imports a
    un paquete que no existe, y **corrompió palabras dentro del código**:

    ```python
    from luarix_trading_framework.brokers.base import Broker      # ❌ no existe
    ranges.luarix_trading_frameworkend((range_start, previous))   # era `.append(...)`
    if 2+ real providers hluarix_trading_frameworken to have ...  # era `happen`
    ```

    El paquete se llama **`luarix_trading`**, no `luarix_trading_framework`
    (eso es el nombre de **distribución** en PyPI, que no tiene por qué
    coincidir con el de importación).

    Además, otros módulos siguen importando del namespace muerto `app.*`:

    | Fichero | Import actual | Debe ser |
    |---|---|---|
    | `marketdata/services.py` | `luarix_trading_framework.brokers.*` | `luarix_trading.brokers.*` |
    | `backtesting/execution/paper_runner.py` | `app.brokers.paper` | `luarix_trading.brokers.paper` |
    | `marketdata/coverage.py` | `app.brokers.market_data.provider` | `luarix_trading.brokers.market_data.provider` |
    | `marketdata/tests/test_bitunix_historical_candles.py` | `app.brokers.market_data.bitunix` | `luarix_trading.brokers.market_data.bitunix` |
    | `backtesting/tests/test_paper_runner_independent_orders.py` | `app.brokers.paper` | `luarix_trading.brokers.paper` |

    Revisa también los `.append(` y demás identificadores corrompidos por el
    mismo reemplazo antes de dar por buena la corrección.

---

## `BrokerAccount` → `Broker`

El modelo actual:

```python
class BrokerAccount(OwnedModel, TimestampedModel):
    broker = models.ForeignKey(Broker, ...)          # "BINANCE" | "BITUNIX"
    name = models.CharField(max_length=64)
    api_key = EncryptedCharField(max_length=512, blank=True)      # Fernet
    api_secret = EncryptedCharField(max_length=512, blank=True)
    api_passphrase = EncryptedCharField(max_length=512, blank=True)
    testnet = models.BooleanField(default=False)
    extra_config = models.JSONField(default=dict, blank=True)     # login/server de MT5
    is_active = models.BooleanField(default=True)
```

Encaja **exactamente** con `BrokerCredentials`, `api_passphrase` incluida.

### Reemplazar `instantiate_broker`

Hoy `marketdata/services.py` tiene un `if/elif` por proveedor:

```python
# ANTES
def instantiate_broker(broker_account: BrokerAccount) -> Broker:
    if broker_account.broker_id == "BINANCE":
        return BinanceBroker(
            api_key=broker_account.api_key,
            api_secret=broker_account.api_secret,
            testnet=broker_account.testnet,
        )
    if broker_account.broker_id == "BITUNIX":
        return BitunixBroker(api_key=..., api_secret=...)
    raise NotImplementedError(...)
```

`BrokerFactory` ya hace eso, y además aplica los candados de seguridad:

```python
# DESPUÉS
from luarix_trading.brokers.credentials import BrokerCredentials
from luarix_trading.brokers.factory import BrokerFactory


def instantiate_broker(broker_account: BrokerAccount) -> Broker:
    return BrokerFactory.get_broker(
        broker_account.broker_id,          # acepta el texto directamente
        testnet=broker_account.testnet,
        test_order=False,                  # ⚠ el default True NO coloca nada
        credentials=BrokerCredentials(
            api_key=broker_account.api_key,          # ya descifradas por el campo
            api_secret=broker_account.api_secret,
            passphrase=broker_account.api_passphrase,
        ),
        trading_mode="live" if not broker_account.testnet else "testnet",
        allow_live_trading=not broker_account.testnet,
    )
```

Qué se gana:

- Un broker nuevo se añade en **un** sitio (la factory), no en cada `if/elif`.
- Un `broker_id` desconocido **levanta** `ValueError` nombrando los disponibles,
  en vez de un `NotImplementedError` genérico o un `None`.
- El candado `trading_mode` + `allow_live_trading` se aplica siempre.
- Bitunix ignora `testnet` correctamente (no tiene).

!!! danger "`test_order=False` es obligatorio"
    El valor por defecto de la factory es `True`, que en Binance spot **valida
    la orden y no la coloca**. Si el backend lo deja por defecto, ninguna orden
    llegará nunca al mercado y `place_order` devolverá `status=NEW` como si todo
    hubiera ido bien.

---

## Cambios de API que rompen el backend

Ver [Guía de migración](migracion.md) para el detalle. Lo que afecta aquí:

| Llamada | Antes | Ahora |
|---|---|---|
| `broker.get_positions()` | `dict` | `list[BrokerPosition]` |
| `broker.get_open_orders()` | `list[dict]` crudo | `list[OrderInfo]` |
| `broker.update_order(sym, id)` | 2 args | acepta `price=`, `quantity=`... |
| `broker.get_balance(market)` | | acepta `asset=` |
| `broker.get_ticker(sym)` | | acepta `market=` |

Los métodos nuevos (`get_order`, `get_candles`, `set_leverage`) no rompen nada.

### `MarketDataProvider` cambió de firma

`marketdata/services.py` y `coverage.py` usan `DataFormat` y llaman a los
proveedores directamente. Las firmas ganaron parámetros:

```python
get_last_candles(symbol, interval, limit, market="spot", format=DataFormat.OHLCV)
get_historical_candles(symbol, interval, start, end, limit, format, market="spot")
get_last_price(symbol, market="spot")
get_order_book(symbol, limit=20, market="spot")
```

Son **añadidos con default**: las llamadas posicionales existentes siguen
funcionando. Pero conviene pasar `market` explícito — ver abajo.

---

## `market`: el bug latente del backend

!!! warning "Un grafo en futuros está descargando velas de SPOT"
    `ensure_coverage` y `get_live_feed_for` llaman al proveedor **sin `market`**,
    así que reciben velas de contado. Si la estrategia opera el perpetuo, sus
    indicadores están calculados sobre otra serie de precios.

    La diferencia es real: BTCUSDT 1h, mismo instante, spot cerró en 63 770,03 y
    futuros en 63 747,00.

Propagar el mercado desde la configuración del grafo:

```python
candles = provider.get_last_candles(
    symbol=symbol, interval=timeframe, limit=n,
    market=grafo.market,          # "spot" | "futures"
    format=DataFormat.CANDLE,
)
```

Y si se cachean velas en base de datos, **el mercado tiene que formar parte de
la clave**. Guardar velas de futuros bajo la clave de spot contamina la caché
para cualquier otra estrategia que pida ese par.

---

## Feeds en vivo

`get_live_feed_for` sigue funcionando igual:

```python
from luarix_trading.brokers.market_data.live_feed import (
    LiveMarketDataFeed, PollingMarketDataFeed, WebSocketMarketDataFeed,
)
```

| Feed | Cuándo |
|---|---|
| `WebSocketMarketDataFeed` | Binance (push real) |
| `PollingMarketDataFeed` | Cualquier otro, sobre su `MarketDataProvider` REST |

!!! warning "Ningún broker empuja cambios de ESTADO de órdenes"
    Bitunix no tiene stream de usuario, y el `start_user_socket` de Binance está
    **comentado** en el paquete. Los feeds solo traen **velas**.

    Por eso el backend necesita el sondeo de `order_tracker`: es la única forma
    de enterarse de que una entrada llenó.

---

## Reconciliación de órdenes

Con `get_order()` disponible, el tracker puede preguntar por la orden concreta
en vez de inferir de la lista de pendientes:

```python
info = broker.get_order(orden.symbol, orden.exchange_order_id, market=orden.market)

info.status              # el estado REAL, incluso si ya está cerrada
info.filled_quantity     # cuánto llenó de verdad
info.average_price       # a qué precio medio -- no el precio límite
```

!!! danger "No vuelvas a inferir el estado de la lista de pendientes"
    Fue la causa de tres posiciones fantasma: una orden cancelada a mano también
    desaparece de los pendientes, y darla por llenada abre un `Trade` en
    `ACTIVE` por una posición que nunca existió. Peor: al pasar a un estado
    no-vivo, ninguna reconciliación posterior volvía a mirarla.

    `get_order()` responde por órdenes cerradas. Úsalo.

Nota adicional: `average_price` es el precio **real** de ejecución. Guardar el
precio límite como `fill_price` fue lo que delató el bug anterior — los tres
trades falsos tenían `fill_price` exactamente igual a su precio límite.

### El filtro `venue`

Sigue haciendo falta. Un `WorkflowRun` en vivo puede contener órdenes de papel
(el botón "Run" del builder siempre es simulado, por decisión de producto), y
reconciliar la orden `"1"` del `PaperBroker` contra Bitunix devuelve "no la
encuentro" → antes se leía como llenada.

---

## Posiciones

```python
# ANTES
posiciones = broker.get_positions()          # {'BTC': 0.5}

# AHORA
for p in broker.get_positions(market="futures"):
    Position.objects.update_or_create(
        account=cuenta, symbol=p.symbol,
        defaults={
            "side": p.side,                  # "LONG" | "SHORT"
            "quantity": p.quantity,          # siempre positiva
            "entry_price": p.entry_price,
            "mark_price": p.mark_price,
            "unrealized_pnl": p.unrealized_pnl,
            "leverage": p.leverage,
        },
    )
```

Esto es **nuevo de verdad** en el backend: antes Bitunix devolvía `{}` fijo y
Binance devolvía saldos de spot, así que el modelo `Position` nunca pudo
poblarse con datos reales de futuros.

---

## Balance

El filtro por activo evita traerse ~400 activos de Binance para leer uno:

```python
usdt = broker.get_balance(market="futures", asset="USDT")["USDT"]
```

Y recuerda que las dos bolsas son independientes: tener USDT en spot no permite
abrir en futuros.

---

## Checklist de migración

- [ ] Arreglar los imports rotos (`luarix_trading_framework.*`, `app.*`) y los
      identificadores corrompidos por el reemplazo.
- [ ] Sustituir `instantiate_broker` por `BrokerFactory`.
- [ ] Poner `test_order=False` explícito.
- [ ] Adaptar los usos de `get_positions()` (`dict` → `list[BrokerPosition]`).
- [ ] Adaptar los usos de `get_open_orders()` (`dict` → `OrderInfo`).
- [ ] Propagar `market` a las descargas de velas y meterlo en la clave de caché.
- [ ] Usar `get_order()` en el tracker en vez de inferir de los pendientes.
- [ ] Guardar `average_price` como precio de fill, no el límite.
- [ ] Poblar `Position` desde `get_positions(market="futures")`.
