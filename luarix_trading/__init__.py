"""luarix-trading-framework: todo lo que sabe hablar con un broker.

Paquete instalable e INDEPENDIENTE -- no importa nada de
`luarix-orchestator` ni de ningun backend; la dependencia va siempre al
reves (ellos lo consumen a el). Su hermano `pandas-luarix` cubre el otro
lado del dominio (indicadores y Smart Money Concepts sobre DataFrames);
este paquete deliberadamente NO depende de aquel.

Dos subpaquetes:

- `luarix_trading.brokers` -- conectores concretos (Binance, Bitunix, MT5,
  Yahoo para datos) detras de la interfaz abstracta `brokers.base.Broker`,
  mas `brokers.paper.PaperBroker`, la simulacion que implementa el mismo
  contrato (colocar/cancelar ordenes, posiciones, fills contra el rango
  high/low de cada vela) sin tocar la red.
- `luarix_trading.core` -- los modelos de dominio que ambos lados
  intercambian: velas, ordenes, fills, señales, portfolio, y las
  estadisticas de trades cerrados (`core.stats`).

Todo dependencia de broker concreto es un extra opcional (ver
`pyproject.toml`): `pip install luarix-trading-framework[binance]`. La
instalacion base solo trae `pandas` -- suficiente para `PaperBroker` y
todos los modelos de `core`.
"""
