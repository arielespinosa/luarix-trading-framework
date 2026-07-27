"""`indicators/compute/` -- ver el plan ("Unificar el catálogo de indicadores/
SMC de /markets/chart con el del workflow"). El punto central de estos tests
no es la matemática en sí (eso ya lo prueba `pandas_luarix` por su cuenta) --
es que la vista de cómputo llame a la MISMA función que el executor
equivalente del workflow (`workflows/execution/nodes/*.py`), nunca una
distinta. Usa un DataFrame OHLCV sintético (no depende de `Candle` real en
la BD) para poder correr en cualquier entorno de test."""

import numpy as np
import pandas as pd
import pandas_luarix  # noqa: F401  (registra los accessors df.smc/df.indicators)
from django.test import TestCase

from indicators.compute import elements as viz
from indicators.compute.views import (
    AtrComputeView,
    DemandZoneComputeView,
    EmaComputeView,
    EqualHighComputeView,
    EqualLowComputeView,
    OrderBlocksComputeView,
    RsiComputeView,
    SwingsComputeView,
)


def _synthetic_ohlcv(n: int = 300, seed: int = 7) -> pd.DataFrame:
    """Random-walk OHLCV determinístico (semilla fija) -- suficientes filas
    para cualquier `length`/`atr_period` default usado en este archivo."""
    rng = np.random.default_rng(seed)
    steps = rng.normal(loc=0, scale=1.0, size=n).cumsum()
    close = 100 + steps
    open_ = close + rng.normal(0, 0.2, size=n)
    high = np.maximum(open_, close) + np.abs(rng.normal(0, 0.5, size=n))
    low = np.minimum(open_, close) - np.abs(rng.normal(0, 0.5, size=n))
    dates = pd.date_range("2024-01-01", periods=n, freq="4h", tz="UTC")
    df = pd.DataFrame({
        "date": dates,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": rng.integers(100, 1000, size=n),
        "close_time": dates + pd.Timedelta(hours=4) - pd.Timedelta(milliseconds=1),
    })
    return df.set_index("date", drop=False)


class SwingsConsistencyTests(TestCase):
    """El bug real que motivó el plan: `SwingsComputeView` llamaba a la
    función COMBINADA `df.smc.swings()`, distinta de las funciones ATÓMICAS
    (`swing_high()`/`swing_low()`) que usan `SwingHighExecutor`/
    `SwingLowExecutor`. Confirma que ya NO son intercambiables (por eso el
    bug importaba) y que la vista corregida usa las atómicas."""

    def test_combined_and_atomic_functions_are_not_interchangeable(self):
        """Si esto alguna vez empieza a fallar porque ambos caminos dan
        exactamente lo mismo, el bug original ya no aplicaría -- pero hoy
        `swings()` no filtra mitigados y las atómicas sí por defecto, así
        que deben diferir."""
        df = _synthetic_ohlcv()
        combined = df.smc.swings(length=10)
        atomic_count = len(df.smc.swing_high(length=10)) + len(df.smc.swing_low(length=10))
        self.assertNotEqual(len(combined), atomic_count)

    def test_view_uses_the_atomic_functions(self):
        df = _synthetic_ohlcv()
        view_elements = SwingsComputeView().compute(df, {"length": 10})

        expected = viz.convert_swings(df.smc.swing_high(length=10), df.smc.swing_low(length=10))
        self.assertEqual(view_elements, expected)

        sub_kinds = {e["sub_kind"] for e in view_elements}
        self.assertTrue(sub_kinds <= {"swing-high", "swing-low"})


class OrderBlocksConsistencyTests(TestCase):
    """Mismo bug, mismo arreglo, para Order Blocks -- `df.smc.order_blocks()`
    (combinada) vs. `bullish_order_block()`/`bearish_order_block()`
    (atómicas, usadas por `BullishOrderBlockExecutor`/
    `BearishOrderBlockExecutor`)."""

    def test_view_uses_the_atomic_functions(self):
        df = _synthetic_ohlcv()
        params = {
            "length": 10, "ob_mitigation": "high_low", "atr_period": 14,
            "high_vol_multiplier": 2.0, "volatility_method": "atr",
            "confluence_filter": False, "include_mitigated": False,
        }
        view_elements = OrderBlocksComputeView().compute(df, params)

        expected = viz.convert_order_blocks(
            df.smc.bullish_order_block(**params), df.smc.bearish_order_block(**params)
        )
        self.assertEqual(view_elements, expected)


class NewComputeViewsSmokeTests(TestCase):
    """Los 6 endpoints nuevos -- no existían antes de este plan. Cada uno
    debe llamar exactamente a la función pandas_luarix que su executor
    equivalente del workflow usa, sin crashear ni devolver un shape
    inesperado, sobre un DataFrame real (no mockeado)."""

    def setUp(self):
        self.df = _synthetic_ohlcv()

    def test_ema_matches_direct_call(self):
        result = EmaComputeView().compute(self.df, {"length": 20, "source": "close"})
        expected = viz.convert_ema(self.df.indicators.ema(length=20, source="close"))
        self.assertEqual(result, expected)
        self.assertGreater(len(result[0]["lines"][0]["data"]), 0)

    def test_rsi_matches_direct_call(self):
        result = RsiComputeView().compute(self.df, {"length": 14})
        expected = viz.convert_rsi(self.df.indicators.rsi(length=14))
        self.assertEqual(result, expected)

    def test_atr_matches_direct_call(self):
        result = AtrComputeView().compute(self.df, {"length": 14})
        expected = viz.convert_atr(self.df.indicators.atr(length=14))
        self.assertEqual(result, expected)

    def test_equal_high_matches_direct_call_and_has_no_distance_filter(self):
        """Sin `max_distance_pct` -- el filtro de cercanía al precio es del
        nodo (puntuación de estrategia), no de la función de cálculo, mismo
        criterio que ya usa el chart del builder (ver el plan)."""
        result = EqualHighComputeView().compute(self.df, {})
        expected = viz.convert_equal_levels(self.df.smc.equal_high(as_records=True), "equal-high")
        self.assertEqual(result, expected)

    def test_equal_low_matches_direct_call(self):
        result = EqualLowComputeView().compute(self.df, {})
        expected = viz.convert_equal_levels(self.df.smc.equal_low(as_records=True), "equal-low")
        self.assertEqual(result, expected)

    def test_demand_zone_matches_direct_call(self):
        params = {"origin": "fractal", "length": 5, "side": "support", "offset_pct": 0.5}
        result = DemandZoneComputeView().compute(self.df, params)
        expected = viz.convert_demand_zone(self.df.smc.demand_zone(**params))
        self.assertEqual(result, expected)
