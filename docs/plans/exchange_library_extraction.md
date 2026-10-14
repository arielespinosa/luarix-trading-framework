# Extracción de los brokers a luarix-exchange-library (2026-10-14)

El plan maestro, con todas las fases, vive en el repo nuevo:
`D:\Trabajo\luarix-exchange-library\docs\plans\roadmap.md`. Aquí solo queda
lo que afecta a ESTE repo.

## Decisiones del usuario

- Un repo nuevo (`luarix-exchange-library`) centraliza todo lo que habla con un
  exchange, para que lo usen este framework (y por él orchestator/web-server)
  y `luarix-arbitrage-web-server`.
- `PaperBroker` va a la librería, como un broker más (el simulado).
- Se priorizan WebSocket para velas, órdenes y libros; polling como respaldo.

## Qué salió y qué se quedó (Fase 1, hecha)

| Salió a `luarix_exchange` | Se quedó aquí |
|---|---|
| `brokers/**` entero (Binance, Bitunix, MT5, Paper, Yahoo, factory, credenciales, account_data, market_data) | `core/stats.py` (`BacktestStats`) |
| `core/models/orders.py`, `core/models/brokers.py` | `core/sizing.py` |
| `Candle` (de `market.py`), `Side` (de `signals.py`) | `Signal`, `RiskResult`, `Portfolio`, `Pipeline*`, `Trend`, `Fractal`, `MarketSnapshot`, `Market` |
| docs MkDocs, cuadernos, `.env.example`, 10 ficheros de tests | `test_stats_on_close.py` (+ `test_exchange_aliases.py`, nuevo) |

## Compatibilidad: los alias

`luarix_trading.brokers.*` y `core.models.{orders,brokers}` son ficheros de
una línea que llaman a `luarix_trading/_alias.py::alias()`, que mete en
`sys.modules` el módulo real de `luarix_exchange`. Resultado: la ruta vieja
devuelve EL MISMO objeto módulo. `market.py` y `signals.py` reexportan `Candle`
y `Side`.

Verificado:

- Los 149 tests de `HEAD` (rutas viejas) contra los alias: 149 passed.
- Suite de `luarix-orchestator` (que tiene este repo en editable): 1026 passed,
  1 failed preexistente y ajeno (`_advance_broker_clock` no está definido en
  `rpc/manual_execution_servicer.py`; solo aparece en comentarios).

## Lo que queda (en orden)

1. **Commit + push de los dos repos** (lo hace el usuario). Hasta que la
   librería esté en GitHub, `pip install` de este repo en un entorno limpio
   falla: `pyproject.toml` la pide por `git+https://...`.
2. Migrar los imports de `luarix-orchestator` y `luarix-web-server` a
   `luarix_exchange` (Fase 2 del roadmap). web-server fija este repo a un
   commit, así que no le afecta hasta que suba el pin.
3. Borrar los alias y `tests/test_exchange_aliases.py`.
4. Decidir si este repo sigue teniendo sentido propio. Tras la extracción
   quedan ~700 líneas (estadísticas, sizing, modelos de estrategia) y su
   único consumidor real es orchestator. Opciones: dejarlo como está, o
   absorberlo en orchestator. No urge.
