"""luarix-trading-framework: el lado de ESTRATEGIA del dominio.

Todo lo que habla con un exchange -- los brokers reales, `PaperBroker`, y los
modelos de ordenes/velas/posiciones -- salio el 2026-10-14 a
luarix-exchange-library (`luarix_exchange`), compartida con
luarix-arbitrage-web-server. Este paquete depende de ella.

Lo que queda aqui:

- `luarix_trading.core.stats` -- `BacktestStats`, `TradeRecord`:
  estadisticas de trades cerrados.
- `luarix_trading.core.sizing` -- `calc_quantity`.
- `luarix_trading.core.models` -- `Signal`, `RiskResult`, `Portfolio`,
  `PipelineConfig`, `Trend`, `Fractal`, `MarketSnapshot`, `Market`.

`luarix_trading.brokers.*` y `core.models.{orders,brokers}` siguen
importandose, pero son ALIAS de `luarix_exchange` (ver `_alias.py`), y
`core.models.market.Candle` / `core.models.signals.Side` se reexportan desde
alli. Codigo nuevo: importar de `luarix_exchange` directamente.
"""
