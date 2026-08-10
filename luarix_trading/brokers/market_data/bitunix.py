from datetime import datetime, timezone
import time

import pandas as pd
import requests
from bitunix import BitunixClient

from luarix_trading.brokers.bitunix_response import unwrap
from luarix_trading.brokers.market_data.provider import DataFormat, MarketDataProvider
from luarix_trading.core.models.market import Candle


def _parse_ts(val) -> datetime:
    """Convierte a datetime un timestamp de Bitunix, en cualquiera de sus tres
    formas: milisegundos como número, milisegundos como CADENA de dígitos, o
    ISO-8601.

    La segunda es la que falta detectar y la que rompía: el kline de futuros
    manda `{"time": "1785585600000"}` -- dígitos, pero de tipo `str`, así que
    caía en la rama ISO y reventaba con `month must be in 1..12`."""
    if isinstance(val, (int, float)):
        return datetime.fromtimestamp(val / 1000, tz=timezone.utc)
    texto = str(val).strip()
    if texto.isdigit():
        return datetime.fromtimestamp(int(texto) / 1000, tz=timezone.utc)
    return datetime.fromisoformat(texto.replace("Z", "+00:00"))


class BitunixMarketDataProvider(MarketDataProvider):

    def __init__(self, api_key: str, api_secret: str, base_url: str = "https://api.bitunix.com"):
        self.client = BitunixClient(api_key, api_secret)
        self.base_url = base_url
        self.session = requests.Session()

    def get_last_candles(self, symbol: str, interval: str = "1m", limit: int = 100) -> list[Candle]:
        # Full real Bitunix kline interval codes (client.get_kline_data's own
        # docstring: "1,3,5,15,30,60,120,240,360,720,D,M,W") -- was missing
        # "3m"/"2h"/"6h"/"12h"/"1w"/"1M" entirely, so requesting any of those
        # silently fell through to the "60" (1h) default instead of erroring,
        # a silent-wrong-data bug. "1M" (monthly) in particular is real and
        # gives Bitunix's full available history in one call -- it just had
        # nowhere to map to before this.
        raw = self.client.get_kline_data(symbol, self.INTERVAL_MAP.get(interval, "60"))
        # `on_null=[]` conserva el comportamiento previo para "no hay velas en
        # ese rango" (respuesta correcta con `data: null`), pero un RECHAZO
        # ahora levanta en vez de devolver una lista vacía. Antes las dos
        # cosas eran indistinguibles: un símbolo mal escrito, un intervalo no
        # soportado o unas credenciales caducadas daban exactamente el mismo
        # "0 velas" que un rango sin datos, y `ensure_coverage` se quedaba
        # reintentando un hueco que nunca se iba a llenar.
        klines = unwrap(raw, "la consulta de velas", on_null=[])
        candles = []
        for item in klines[:limit]:
            if isinstance(item, dict):
                ts_val = item.get("t") or item.get("ts")
                ts_close = item.get("T") or item.get("ts")
                candles.append(Candle(
                    symbol=symbol,
                    timeframe=interval,
                    open_time=_parse_ts(ts_val),
                    open=float(item.get("o", item.get("open", 0))),
                    high=float(item.get("h", item.get("high", 0))),
                    low=float(item.get("l", item.get("low", 0))),
                    close=float(item.get("c", item.get("close", 0))),
                    volume=float(item.get("v", item.get("volume", 0))),
                    close_time=_parse_ts(ts_close),
                    is_closed=True,
                ))
        return candles

    # Códigos de intervalo reales del kline de Bitunix (ver el docstring de
    # `BitunixClient.get_kline_data`: "1,3,5,15,30,60,120,240,360,720,D,M,W").
    INTERVAL_MAP = {
        "1m": "1", "3m": "3", "5m": "5", "15m": "15", "30m": "30",
        "1h": "60", "2h": "120", "4h": "240", "6h": "360", "12h": "720",
        "1d": "D", "1w": "W", "1M": "M",
    }

    KLINE_ENDPOINT = "/api/spot/v1/market/kline"

    # Cuántas velas pide cada llamada. Bitunix no documenta el máximo de forma
    # estable; 200 es el tamaño que su endpoint devuelve por defecto y sirve
    # como paso de paginación conservador.
    PAGE_SIZE = 200

    # Tope de páginas por llamada a `get_historical_candles`. Existe como
    # cortacircuitos, no como límite de negocio: si el endpoint ignora
    # `startTime` (ver abajo) devolvería SIEMPRE la misma página y el bucle no
    # terminaría nunca. 500 páginas × 200 = 100.000 velas, muy por encima de
    # cualquier rango razonable de backtest.
    MAX_PAGES = 500

    #-- El kline de FUTUROS, que es el único de Bitunix que sabe acotar por
    #-- tiempo. Es público (sin firma), así que no depende de la API key ni de
    #-- la whitelist de IP.
    #--
    #-- Por qué no se usa el de spot para esto, comprobado contra la API real:
    #-- `/api/spot/v1/market/kline` devuelve SIEMPRE las mismas 201 velas más
    #-- recientes e ignora por completo `limit`, `startTime` y `endTime` --
    #-- se le manden o no. Ese era exactamente el error que veía el usuario al
    #-- pedir un backtest de un rango largo: "hay 201 de 923 esperadas,
    #-- cubriendo de 2026-06-29 a 2026-08-01".
    #--
    #-- ⚠ Son precios de FUTUROS perpetuos, no de spot. Para el mismo par se
    #-- mueven casi igual pero no son idénticos (base/funding). Es la única
    #-- fuente de Bitunix con histórico paginable; si algún día su spot admite
    #-- rangos, este es el sitio donde volver.
    FUTURES_KLINE_URL = "https://fapi.bitunix.com/api/v1/futures/market/kline"

    #-- Los intervalos que acepta el kline de futuros, verificados uno a uno
    #-- contra la API. Ojo: NO son los códigos numéricos del spot ("240"), que
    #-- ahí devuelven `data` vacío -- son los nombres estándar.
    FUTURES_INTERVALS = frozenset({
        "1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h",
        "1d", "3d", "1w", "1M",
    })

    def _futures_kline_page(self, symbol: str, interval: str, end_ms: int) -> list:
        """Una página de hasta `PAGE_SIZE` velas que TERMINA en `end_ms`.

        El endpoint ancla en `endTime` y devuelve hacia atrás -- por eso la
        paginación de `get_historical_candles` retrocede en vez de avanzar."""
        params = {"symbol": symbol, "interval": interval, "limit": self.PAGE_SIZE, "endTime": end_ms}
        response = self.session.get(self.FUTURES_KLINE_URL, params=params, timeout=25)
        response.raise_for_status()
        return unwrap(response.json(), "la consulta de velas históricas de futuros", on_null=[]) or []

    def _to_candle(self, symbol: str, interval: str, item: dict) -> Candle | None:
        """Una vela, venga del kline de spot o del de futuros.

        Los dos endpoints devuelven formas DISTINTAS y hay que aceptar las dos:

        · spot   -> `{"ts": "2026-08-01T16:00:00Z", "open": "44.11", ...,
                      "volume": "137.149"}`  (timestamp ISO)
        · futuros-> `{"time": "1785585600000", "open": "44.31", ...,
                      "baseVol": "232675.4", "quoteVol": "5268.1"}`  (ms)

        Sin `time`/`baseVol` en esta lista, toda vela de futuros se descartaba
        en silencio (`ts_val` salía `None`) y el volumen quedaba en 0."""
        ts_val = item.get("t") or item.get("ts") or item.get("time")
        if ts_val is None:
            return None
        volumen = item.get("v")
        if volumen is None:
            volumen = item.get("volume", item.get("baseVol", 0))
        return Candle(
            symbol=symbol,
            timeframe=interval,
            open_time=_parse_ts(ts_val),
            open=float(item.get("o", item.get("open", 0))),
            high=float(item.get("h", item.get("high", 0))),
            low=float(item.get("l", item.get("low", 0))),
            close=float(item.get("c", item.get("close", 0))),
            volume=float(volumen or 0),
            close_time=_parse_ts(item.get("T") or item.get("ts") or ts_val),
            is_closed=True,
        )

    def get_historical_candles(
        self,
        symbol: str,
        interval: str,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int | None = None,
        format: DataFormat = DataFormat.OHLCV,
    ) -> list[Candle] | pd.DataFrame:
        """Velas de `[start, end]`, paginando hacia adelante.

        Sin `start` cae al comportamiento de siempre (`get_last_candles`: la
        ventana más reciente), que es lo que quieren los llamadores en vivo.
        Con `start` pagina de verdad -- necesario para cualquier backtest, que
        pide meses o años y antes recibía en silencio las últimas 200 velas.

        Lo que devuelve SIEMPRE está dentro de `[start, end]`: filtrar es lo
        que convierte un endpoint que quizá ignore el rango en un fallo
        honesto y diagnosticable ("faltan velas") en vez de un backtest
        corriendo sobre datos de otra época."""
        if start is None:
            candles = self.get_last_candles(symbol, interval, limit or self.PAGE_SIZE)
            return candles if format == DataFormat.CANDLE else self._to_dataframe(candles)

        if interval not in self.FUTURES_INTERVALS:
            raise ValueError(
                f"Bitunix no ofrece histórico paginable de {interval!r}. Intervalos "
                f"disponibles: {', '.join(sorted(self.FUTURES_INTERVALS))}."
            )

        start = start if start.tzinfo else start.replace(tzinfo=timezone.utc)
        end = end or datetime.now(tz=timezone.utc)
        end = end if end.tzinfo else end.replace(tzinfo=timezone.utc)

        por_tiempo: dict[datetime, Candle] = {}
        start_ms = int(start.timestamp() * 1000)
        cursor_end_ms = int(end.timestamp() * 1000)
        paginas = 0

        # Se pagina HACIA ATRÁS. El kline de futuros ancla en `endTime` y
        # devuelve las `limit` velas anteriores (más reciente primero), así que
        # cada vuelta pide "las 200 anteriores a la más antigua que ya tengo".
        # Verificado contra la API real: 6 páginas bastan para traer 1.200
        # velas de 4h sin un solo hueco.
        #
        # Antes se paginaba hacia ADELANTE moviendo `startTime`, y eso no podía
        # funcionar: `startTime` no lo respeta ningún kline de Bitunix. La
        # primera página ya devolvía la ventana más reciente, el cursor saltaba
        # a su último timestamp -- pasándose del final pedido -- y el bucle
        # terminaba con una sola página. De ahí "201 de 923 esperadas".
        while paginas < self.MAX_PAGES and cursor_end_ms >= start_ms:
            paginas += 1
            page = self._futures_kline_page(symbol, interval, cursor_end_ms)
            if not page:
                break

            ts_pagina: list[int] = []
            for item in page:
                if not isinstance(item, dict):
                    continue
                candle = self._to_candle(symbol, interval, item)
                if candle is None:
                    continue
                ts_pagina.append(int(candle.open_time.timestamp() * 1000))
                if start <= candle.open_time <= end and candle.open_time not in por_tiempo:
                    por_tiempo[candle.open_time] = candle

            if not ts_pagina:
                break

            siguiente = min(ts_pagina) - 1
            # Si el cursor no RETROCEDE, el endpoint está devolviendo siempre
            # lo mismo -- se corta en vez de girar en vacío hasta MAX_PAGES.
            if siguiente >= cursor_end_ms:
                break
            cursor_end_ms = siguiente

            if limit is not None and len(por_tiempo) >= limit:
                break

        # Orden ascendente por tiempo: el resto del sistema (indicadores,
        # `bulk_upsert_candles`, los gráficos) lo da por hecho, y estas páginas
        # llegan de la más reciente a la más antigua.
        candles = [por_tiempo[t] for t in sorted(por_tiempo)]
        if limit is not None:
            candles = candles[:limit]
        return candles if format == DataFormat.CANDLE else self._to_dataframe(candles)

    @staticmethod
    def _to_dataframe(candles: list[Candle]) -> pd.DataFrame:
        return pd.DataFrame([{
            "date": c.open_time, "open": c.open, "high": c.high,
            "low": c.low, "close": c.close, "volume": c.volume,
            "close_time": c.close_time,
        } for c in candles])

    def async_get_candles(self, symbol: str, interval: str = "1m", limit: int = 100):
        pass

    def get_last_price(self, symbol: str) -> float:
        # Sin `on_null`: un precio no tiene valor neutro razonable. El `0.0`
        # que devolvía antes ante un rechazo era el peor resultado posible --
        # se propagaba a cálculos de cantidad y niveles como si fuera real.
        data = unwrap(self.client.get_latest_price(symbol), "la consulta del último precio")
        if isinstance(data, str):
            return float(data)
        return float(data.get("price", 0.0))

    def get_order_book(self, symbol: str, limit: int = 20) -> dict:
        return unwrap(self.client.get_depth_data(symbol, 2), "la consulta del libro de órdenes", on_null={})
