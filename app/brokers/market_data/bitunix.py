from datetime import datetime, timezone
import time

import pandas as pd
import requests
from bitunix import BitunixClient

from app.brokers.bitunix_response import unwrap
from app.brokers.market_data.provider import DataFormat, MarketDataProvider
from app.core.models.market import Candle


def _parse_ts(val) -> datetime:
    """Convierte timestamp (ms int o str ISO) a datetime."""
    if isinstance(val, (int, float)):
        return datetime.fromtimestamp(val / 1000, tz=timezone.utc)
    return datetime.fromisoformat(val.replace("Z", "+00:00"))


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

    def _kline_page(self, symbol: str, interval_code: str, start_ms: int | None, end_ms: int | None) -> list:
        """Una página del kline, pidiendo el rango explícitamente.

        Se llama al `_get` genérico del cliente en vez de a
        `client.get_kline_data(symbol, interval)`, porque ese método solo
        manda `symbol` e `interval` -- ninguna forma de acotar el tiempo. Por
        eso `get_historical_candles` ignoraba `start`/`end` por completo y
        devolvía siempre las ~200 velas MÁS RECIENTES, dijera lo que dijera el
        llamador. En un backtest eso significaba que la cobertura no se podía
        completar nunca: `compile_strategy` pedía un rango histórico, recibía
        la ventana reciente y concluía -- correctamente -- que faltaban velas.

        `startTime`/`endTime`/`limit` son los nombres de parámetro del kline
        de Bitunix. Si esta versión de su API los ignorase, el filtrado por
        rango de `get_historical_candles` lo detecta y avisa, en vez de
        devolver datos de otra ventana como si fueran los pedidos."""
        params: dict = {"symbol": symbol, "interval": interval_code, "limit": self.PAGE_SIZE}
        if start_ms is not None:
            params["startTime"] = start_ms
        if end_ms is not None:
            params["endTime"] = end_ms
        raw = self.client._get(self.KLINE_ENDPOINT, params)
        return unwrap(raw, "la consulta de velas históricas", on_null=[]) or []

    def _to_candle(self, symbol: str, interval: str, item: dict) -> Candle | None:
        ts_val = item.get("t") or item.get("ts")
        if ts_val is None:
            return None
        return Candle(
            symbol=symbol,
            timeframe=interval,
            open_time=_parse_ts(ts_val),
            open=float(item.get("o", item.get("open", 0))),
            high=float(item.get("h", item.get("high", 0))),
            low=float(item.get("l", item.get("low", 0))),
            close=float(item.get("c", item.get("close", 0))),
            volume=float(item.get("v", item.get("volume", 0))),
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

        interval_code = self.INTERVAL_MAP.get(interval)
        if interval_code is None:
            raise ValueError(
                f"Bitunix no ofrece velas de {interval!r}. Intervalos disponibles: "
                f"{', '.join(sorted(self.INTERVAL_MAP))}."
            )

        start = start if start.tzinfo else start.replace(tzinfo=timezone.utc)
        end = end or datetime.now(tz=timezone.utc)
        end = end if end.tzinfo else end.replace(tzinfo=timezone.utc)

        por_tiempo: dict[datetime, Candle] = {}
        cursor_ms = int(start.timestamp() * 1000)
        end_ms = int(end.timestamp() * 1000)
        paginas = 0

        while cursor_ms <= end_ms and paginas < self.MAX_PAGES:
            paginas += 1
            page = self._kline_page(symbol, interval_code, cursor_ms, end_ms)
            if not page:
                break

            nuevas_en_rango = 0
            max_ts_ms = cursor_ms
            for item in page:
                if not isinstance(item, dict):
                    continue
                candle = self._to_candle(symbol, interval, item)
                if candle is None:
                    continue
                ts_ms = int(candle.open_time.timestamp() * 1000)
                max_ts_ms = max(max_ts_ms, ts_ms)
                if start <= candle.open_time <= end and candle.open_time not in por_tiempo:
                    por_tiempo[candle.open_time] = candle
                    nuevas_en_rango += 1

            # El cursor avanza por el timestamp MÁS ALTO que trajo la página.
            # Si no avanzó, el endpoint está devolviendo lo mismo una y otra
            # vez (lo que pasa si ignora `startTime`) -- se corta en vez de
            # girar en vacío hasta MAX_PAGES.
            if max_ts_ms <= cursor_ms:
                if nuevas_en_rango == 0:
                    break
                cursor_ms += 1
            else:
                cursor_ms = max_ts_ms + 1

            if limit is not None and len(por_tiempo) >= limit:
                break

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
