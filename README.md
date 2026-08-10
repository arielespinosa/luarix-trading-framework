# luarix-trading-framework

Todo lo que sabe hablar con un broker: conectores reales (Binance, Bitunix,
MetaTrader 5, Yahoo para datos) detrás de una interfaz única, el
`PaperBroker` de simulación que implementa ese mismo contrato, y los modelos
de dominio que ambos lados intercambian.

Es un **paquete instalable e independiente**. No importa nada de
`luarix-orchestator` ni de ningún backend; la dependencia va siempre al
revés — ellos lo consumen a él. Su hermano
[`pandas-luarix`](../luarix-pandas-smc) cubre el otro lado del dominio
(indicadores y Smart Money Concepts sobre DataFrames), y este paquete
deliberadamente **no** depende de aquel.

## Quién lo usa

```
  luarix-web-server  ──gRPC──▶  luarix-orchestator
                                        │
                                ┌───────┴────────┐
                                ▼                ▼
                        ESTE REPO          pandas-luarix
                     (brokers, órdenes,    (indicadores, SMC)
                      velas, PaperBroker)
```

`luarix-orchestator` monta un `Broker` de aquí (real o `PaperBroker`) cuando
ejecuta un grafo con nodos de orden, posiciones o velas. Este repo **no**
conoce a ninguno de sus consumidores, y tampoco a `pandas-luarix`: la flecha
va siempre hacia acá.

## Estructura

```
luarix_trading/
├── brokers/           # Conectores concretos detrás de brokers.base.Broker
│   ├── base.py        #   la interfaz abstracta que todos implementan
│   ├── paper.py       #   simulación: mismo contrato, sin red. Resuelve
│   │                  #   fills contra el rango high/low de cada vela
│   ├── binance.py     #   brokers reales -- cada uno arrastra su propio SDK,
│   ├── bitunix.py     #   y ninguno es obligatorio (ver extras)
│   ├── mt5.py
│   ├── account_data/  #   balance, posiciones y órdenes abiertas por broker
│   └── market_data/   #   velas históricas/recientes y feeds en vivo
└── core/
    ├── models/        # Velas, órdenes, fills, señales, portfolio, riesgo
    ├── sizing.py      # Cálculo de tamaño de posición
    └── stats.py       # Estadísticas de trades cerrados (BacktestStats)
```

## Instalación

La instalación base solo trae `pandas` — suficiente para `PaperBroker` y
todos los modelos de `core`:

```bash
pip install -e .
```

Cada broker real es un extra opcional:

```bash
pip install -e ".[binance]"    # python-binance
pip install -e ".[bitunix]"    # bitunix + requests
pip install -e ".[yahoo]"      # yfinance (solo datos de mercado)
pip install -e ".[mt5]"        # MetaTrader5 -- solo Windows
pip install -e ".[all]"        # todos menos mt5 (ver abajo)
```

`mt5` queda fuera de `all` a propósito: `MetaTrader5` solo publica ruedas
para Windows, y `all` tiene que poder instalarse en Linux (CI, Docker).

## Uso

```python
from luarix_trading.brokers.paper import PaperBroker
from luarix_trading.core.models.orders import OrderRequest
from luarix_trading.core.models.signals import Side

broker = PaperBroker(initial_balance=10_000)
```

Cambiar `PaperBroker` por `BinanceBroker` no cambia nada más del código que
lo rodea: ambos implementan `brokers.base.Broker`.

## Tests

```bash
pytest
```
