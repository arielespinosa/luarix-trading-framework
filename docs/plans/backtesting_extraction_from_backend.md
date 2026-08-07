# Extracción de lógica de trading pura desde el backtest runner de Django

## Contexto

`luarix-web-server/backtesting/execution/paper_runner.py::PaperBacktestRunner`
es el runner que corre un backtest completo, vela a vela. El usuario pidió
mover esa lógica de backtesting al backend Django hacia este repo, para que
Django quede solo con persistencia/API. Una exploración exhaustiva mostró
que ese runner **no se separa limpio en dos capas**: entrelaza, en el mismo
loop, (1) simulación de broker/stats (ya vivía acá:
`brokers/paper.py::PaperBroker`, `rendering/stats.py::BacktestStats`), (2)
ejecución del grafo de nodos vela a vela (`compile_strategy`/`WorkflowEngine`/
`dispatch_on_start`/`handle_execution_report` — esto pertenece a
`luarix-orchestator`, NO a este repo, porque este framework no conoce
workflows/nodos), y (3) persistencia/WebSocket Django.

Alcance acordado: extraer a este repo únicamente las dos piezas de lógica de
trading pura que todavía vivían inline en Django en vez de acá. El loop de
nodos queda intacto en `luarix-web-server`/`workflows`, para migrar completo
a `luarix-orchestator` más adelante (vía gRPC, cuando ese cliente exista).

## Qué se agregó a `brokers/paper.py`

### `PaperBroker.mark_to_market_equity(symbol, price) -> float`

El capital real (efectivo + valor de mercado de lo abierto), no solo la
caja. Corrige un bug real donde una posición corta abierta inflaba el
capital informado con el importe de la venta pendiente de recomprar (ver
`docs/plans/bugs.md`, entrada de backtesting). Extraído tal cual (mismo
cuerpo, mismo docstring) de
`PaperBacktestRunner._equity`, que ya no existe.

Test de regresión: `test_paper_broker_mark_to_market_equity.py` (raíz del
repo), fija el caso real documentado (corto de 0,045 BTC @ 66.699, capital
inicial 10.000 → equity real ~9.997, no los ~12.998 que informaba la caja
sola) más los casos base (flat, largo, posición cerrada, símbolo ajeno).

### `ParsedExecutionReport` + `ExecutionReportFactory.parse(report) -> ParsedExecutionReport`

Traduce un execution report (el mismo shape Binance que `ExecutionReportFactory.build()`
ya genera) a campos tipados (`execution_type`, `order_id`, `oco_list_id`,
`direction`, `order_type`, `event_time`, `commission_paid`) más tres
properties de conveniencia (`is_new_entry_signal`/`is_oco_leg_cancellation`/
`is_trade_fill`). Es el inverso natural de `build()` — vive en la misma
clase porque es el mismo conocimiento de formato, solo que leyéndolo en vez
de escribiéndolo. Antes, `PaperBacktestRunner._on_execution_report` leía
esas claves de una letra a mano; ahora llama `ExecutionReportFactory.parse(report)`
una vez y usa los campos/properties resultantes — mismo comportamiento
observable, el conocimiento del formato quedó de un solo lado.

Test: `test_execution_report_factory_parse.py` (raíz del repo) — arma cada
report con la misma fábrica que un fill real usaría (`ExecutionReportFactory.new/fill/cancel`),
nunca un dict a mano.

## Qué NO se tocó

Todo lo demás de este repo (brokers reales, `core/`, `rendering/stats.py`,
`tradingview/`, `visualization/`) queda intacto. En `luarix-web-server`,
`compile_strategy`/`WorkflowEngine`/`dispatch_on_start`/`handle_execution_report`/
el loop vela-a-vela completo de `PaperBacktestRunner.run()` quedan tal cual
— pertenecen conceptualmente a `luarix-orchestator`, se migran ahí más
adelante junto con el resto del motor de nodos.

## Nota sobre el import cruzado (pre-existente, fuera de alcance)

`paper_runner.py` importa este repo como `from app.brokers.paper import
ExecutionReportFactory, PaperBroker` — el namespace legacy `app.*`
(instalado hoy vía un git subdirectory hacia `nexora-trading-framework`),
no las rutas nativas de este repo (`brokers.paper`). Este repo todavía tiene
esa misma inconsistencia internamente (sus propios módulos se importan
entre sí como `app.*` aunque no exista carpeta `app/` acá, y
`pyproject.toml` sigue declarando `include=["app*"]`) — es la propia
migración de namespace de este repo, todavía sin terminar, y explícitamente
fuera de alcance de este cambio. Los dos tests nuevos usan ese mismo
namespace `app.*` para poder correr en el mismo entorno que el resto del
repo una vez esa migración termine.
