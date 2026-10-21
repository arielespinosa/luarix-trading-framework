# luarix-trading-framework

El lado de **estrategia** del dominio: señales, riesgo, portfolio, pipeline,
cálculo de tamaño de posición y estadísticas de backtest.

> **Los brokers ya no viven aquí.** Desde el 2026-10-14, todo lo que habla
> con un exchange —Binance, Bitunix, MT5, Yahoo, el `PaperBroker` y los
> modelos de órdenes, velas y posiciones— está en
> [`luarix-exchange-library`](https://github.com/arielespinosa/luarix-exchange-library)
> (`import luarix_exchange`), compartida con `luarix-arbitrage-web-server`.
> Este paquete depende de ella.

## Qué hay

```
luarix_trading/
├── _alias.py          # puente: luarix_trading.brokers.* -> luarix_exchange
├── brokers/           # SOLO alias de luarix_exchange.brokers (ver abajo)
├── market/            # API de mercado: build_overview (resumen de un exchange:
│                      #   amplitud, movers, sectores, funding, Market Pulse,
│                      #   capitalización y Fear & Greed) y screen (screener)
└── core/
    ├── models/
    │   ├── signals.py    # Signal  (+ Side, reexportado de luarix_exchange)
    │   ├── risks.py      # RiskResult
    │   ├── portfolio.py  # Portfolio, Position (contabilidad interna)
    │   ├── pipeline.py   # PipelineConfig, PipelineRunResult
    │   ├── market.py     # Trend, Fractal, MarketSnapshot, Market
    │   │                 #   (+ Candle, reexportado de luarix_exchange)
    │   ├── orders.py     # alias de luarix_exchange.models.orders
    │   └── brokers.py    # alias de luarix_exchange.models.brokers
    ├── sizing.py         # calc_quantity
    └── stats.py          # BacktestStats, TradeRecord
```

## Las rutas viejas siguen funcionando (de momento)

`luarix-orchestator` y `luarix-web-server` todavía importan
`luarix_trading.brokers.*`. Para no romperlos, cada módulo movido quedó como
un **alias**: `luarix_trading.brokers.paper` *es* `luarix_exchange.brokers.paper`
(el mismo objeto, no una copia), así que `isinstance`, los enums y
`mock.patch` se comportan igual. `tests/test_exchange_aliases.py` fija esa
garantía.

Código nuevo: importa de `luarix_exchange` directamente. Los alias se borrarán
cuando los dos consumidores hayan migrado — ver
`docs/plans/exchange_library_extraction.md`.

## Instalación

**Este paquete necesita `luarix-exchange-library`.** `pip` la instala sola
(está en `dependencies` del `pyproject.toml`, fijada a un commit), pero si
tienes este repo en editable desde antes del 2026-10-14 tu entorno NO la
tiene: instálala con una de estas dos formas.

Desde GitHub (lo normal):

```bash
pip install "luarix-trading-framework[all] @ git+https://github.com/arielespinosa/luarix-trading-framework.git"
# trae luarix-exchange-library en el commit fijado; los extras
# (binance, bitunix, yahoo, mt5, all) pasan a los de la librería
```

En desarrollo, con los repos clonados uno al lado del otro (editable: los
cambios se ven sin reinstalar):

```bash
pip install -e "../luarix-exchange-library[all]"
pip install -e .
```

Comprobación rápida:

```bash
python -c "import luarix_exchange, luarix_trading.core.stats; print('ok')"
```

> **Ojo:** la librería va fijada por commit con la MISMA URL aquí y en el
> `requirements.txt` de `luarix-web-server` y `luarix-orchestator`. Si
> difieren, `pip` aborta con `ResolutionImpossible`. Al actualizar la
> librería, cambia el commit en los tres a la vez.

## Tests

```bash
pytest
```

Los tests de brokers se fueron con el código a `luarix-exchange-library`.
