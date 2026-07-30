"""`BitunixMarketDataProvider.get_historical_candles` -- el rango pedido.

Antes este método ignoraba `start`/`end` por completo: llamaba a
`get_last_candles` y devolvía las ~200 velas MÁS RECIENTES dijera lo que
dijera el llamador. Consecuencia real (reportada con logs): un backtest de
BTCUSDT 1h no podía completar cobertura NUNCA -- `compile_strategy` pedía un
rango histórico, recibía la ventana reciente, y concluía correctamente que
faltaban velas. El síntoma era "El broker no devolvió todas las velas
esperadas" después de dos minutos de espera.
"""

from datetime import datetime, timedelta, timezone
from unittest import TestCase

from app.brokers.market_data.bitunix import BitunixMarketDataProvider
from app.brokers.market_data.provider import DataFormat

HORA = timedelta(hours=1)
INICIO = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _kline(ts: datetime, close=100.0) -> dict:
    ms = int(ts.timestamp() * 1000)
    return {"t": ms, "T": ms + 3_600_000, "o": 99.0, "h": 101.0, "l": 98.0, "c": close, "v": 1.5}


class _FakeClient:
    """Un kline que SÍ respeta `startTime`/`endTime`, como el endpoint real."""

    def __init__(self, primera: datetime, total: int, page_size=200):
        self.velas = [_kline(primera + i * HORA, close=100.0 + i) for i in range(total)]
        self.page_size = page_size
        self.llamadas = []

    def _get(self, endpoint, params=None):
        params = params or {}
        self.llamadas.append(params)
        desde = params.get("startTime")
        hasta = params.get("endTime")
        page = [
            v for v in self.velas
            if (desde is None or v["t"] >= desde) and (hasta is None or v["t"] <= hasta)
        ]
        return {"code": 0, "data": page[: params.get("limit", self.page_size)]}

    def get_kline_data(self, symbol, interval):
        return {"code": 0, "data": self.velas[-200:]}


class _ClienteQueIgnoraElRango(_FakeClient):
    """El caso peligroso: el endpoint acepta los parámetros y los IGNORA,
    devolviendo siempre la ventana más reciente."""

    def _get(self, endpoint, params=None):
        self.llamadas.append(params or {})
        return {"code": 0, "data": self.velas[-200:]}


def _provider(client) -> BitunixMarketDataProvider:
    provider = BitunixMarketDataProvider.__new__(BitunixMarketDataProvider)
    provider.client = client
    provider.base_url = "https://api.bitunix.com"
    provider.session = None
    return provider


class RangoPedidoTests(TestCase):
    def test_pagina_hasta_cubrir_un_rango_mas_grande_que_una_pagina(self):
        # 500 velas de 1h con páginas de 200: hacen falta 3 llamadas. Antes
        # se hacía UNA y se devolvían 200.
        client = _FakeClient(INICIO, total=500)
        provider = _provider(client)
        fin = INICIO + 499 * HORA
        df = provider.get_historical_candles("BTCUSDT", "1h", start=INICIO, end=fin)
        self.assertEqual(len(df), 500)
        self.assertGreaterEqual(len(client.llamadas), 3)

    def test_el_rango_llega_al_endpoint(self):
        client = _FakeClient(INICIO, total=10)
        _provider(client).get_historical_candles("BTCUSDT", "1h", start=INICIO, end=INICIO + 9 * HORA)
        primera = client.llamadas[0]
        self.assertEqual(primera["startTime"], int(INICIO.timestamp() * 1000))
        self.assertIn("endTime", primera)
        self.assertEqual(primera["interval"], "60")

    def test_nunca_devuelve_velas_fuera_del_rango(self):
        # El filtro es lo que convierte un endpoint que ignora el rango en un
        # fallo honesto ("faltan velas") en vez de un backtest corriendo sobre
        # datos de otra época.
        client = _FakeClient(INICIO, total=500)
        fin = INICIO + 99 * HORA
        df = _provider(client).get_historical_candles("BTCUSDT", "1h", start=INICIO, end=fin)
        self.assertEqual(len(df), 100)
        self.assertEqual(df["date"].min(), INICIO)
        self.assertEqual(df["date"].max(), fin)

    def test_un_endpoint_que_ignora_el_rango_no_cuelga_el_bucle(self):
        # Sin el corte por "el cursor no avanzó", esto giraría hasta MAX_PAGES
        # (500 llamadas HTTP) en cada intento de backtest.
        client = _ClienteQueIgnoraElRango(INICIO, total=500)
        fin = INICIO + 99 * HORA
        df = _provider(client).get_historical_candles("BTCUSDT", "1h", start=INICIO, end=fin)
        self.assertLess(len(client.llamadas), 5)
        # Y lo que devuelve sigue estando dentro del rango pedido: la ventana
        # reciente del fake no lo intersecta, así que devuelve vacío -- que es
        # la respuesta HONESTA, no 200 velas de otra fecha.
        self.assertTrue(df.empty)

    def test_sin_start_conserva_el_comportamiento_de_siempre(self):
        # Los llamadores en vivo piden "las últimas N", sin rango.
        client = _FakeClient(INICIO, total=500)
        candles = _provider(client).get_historical_candles(
            "BTCUSDT", "1h", limit=50, format=DataFormat.CANDLE)
        self.assertEqual(len(candles), 50)

    def test_respeta_el_limit_dentro_del_rango(self):
        client = _FakeClient(INICIO, total=500)
        df = _provider(client).get_historical_candles(
            "BTCUSDT", "1h", start=INICIO, end=INICIO + 499 * HORA, limit=30)
        self.assertEqual(len(df), 30)

    def test_un_intervalo_inexistente_levanta_en_vez_de_caer_a_1h(self):
        # `get_last_candles` cae silenciosamente a "60" para un intervalo
        # desconocido (bug de datos-equivocados-en-silencio ya documentado
        # ahí). En el camino histórico eso sería peor: un backtest de 8h
        # corriendo sobre velas de 1h sin avisar.
        client = _FakeClient(INICIO, total=10)
        with self.assertRaises(ValueError) as ctx:
            _provider(client).get_historical_candles("BTCUSDT", "8h", start=INICIO)
        self.assertIn("8h", str(ctx.exception))

    def test_naive_datetimes_se_asumen_utc(self):
        client = _FakeClient(INICIO, total=10)
        df = _provider(client).get_historical_candles(
            "BTCUSDT", "1h", start=datetime(2026, 1, 1), end=datetime(2026, 1, 1, 9))
        self.assertEqual(len(df), 10)
