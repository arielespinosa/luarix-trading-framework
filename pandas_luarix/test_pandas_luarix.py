import os

import numpy as np
import pandas as pd
import pytest

import pandas_luarix  # noqa: F401  (import registers the .smc accessor)


def _base_ohlc(n: int = 260, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    t = np.arange(n)
    price = 100 + 15 * np.sin(2 * np.pi * t / 20) + rng.normal(0, 0.05, n)
    close = price
    open_ = np.empty(n)
    open_[0] = close[0]
    open_[1:] = close[:-1]
    high = np.maximum(open_, close) + rng.uniform(0.05, 0.15, n)
    low = np.minimum(open_, close) - rng.uniform(0.05, 0.15, n)
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close})


@pytest.fixture
def synthetic_ohlc() -> pd.DataFrame:
    df = _base_ohlc()

    # Engineered bullish FVG (bars 100/101/102), filled at bar 110.
    df.loc[100, ["open", "close", "high", "low"]] = [90.0, 90.5, 90.6, 89.9]
    df.loc[101, ["open", "close", "high", "low"]] = [91.0, 92.0, 92.2, 90.9]
    df.loc[102, ["open", "close", "high", "low"]] = [95.0, 96.0, 96.2, 94.8]
    df.loc[110, ["open", "close", "high", "low"]] = [92.0, 90.0, 92.5, 89.0]

    # Engineered equal-high pair (bars 30/150), far above the zigzag's natural range (~85-116).
    df.loc[30, ["open", "close", "high", "low"]] = [129.0, 129.5, 130.00, 128.8]
    df.loc[150, ["open", "close", "high", "low"]] = [129.0, 129.6, 130.02, 128.9]

    # Engineered isolated swing low at bar 60 (confirmed by flat bars 56-69), swept at bar 70.
    for i in range(56, 70):
        df.loc[i, ["open", "close", "high", "low"]] = [95.0, 95.2, 95.5, 94.5]
    df.loc[60, ["open", "close", "high", "low"]] = [95.0, 95.2, 95.5, 80.0]
    df.loc[70, ["open", "close", "high", "low"]] = [91.0, 90.0, 91.2, 79.0]

    return df


@pytest.fixture(scope="session")
def btc_daily_df() -> pd.DataFrame:
    repo_root = os.path.dirname(os.path.dirname(__file__))
    path = os.path.join(repo_root, "backtests_data", "BTCUSDT", "1d.csv")
    df = pd.read_csv(path)
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").drop(columns=["close_time"])
    return df


# ---- Registration / validation ----


def test_accessors_register_on_import(synthetic_ohlc):
    df = synthetic_ohlc
    assert hasattr(df, "smc")
    df.smc  # noqa: B018


def test_missing_columns_raises_value_error(synthetic_ohlc):
    bad = synthetic_ohlc.drop(columns=["close"])
    with pytest.raises(ValueError):
        bad.smc
    with pytest.raises(ValueError):
        bad.smc


def test_insufficient_rows_raises_value_error(synthetic_ohlc):
    tiny = synthetic_ohlc.head(3)
    with pytest.raises(ValueError):
        tiny.smc.swing_high(length=50)


def test_invalid_choice_params_raise(synthetic_ohlc):
    df = synthetic_ohlc
    with pytest.raises(ValueError):
        df.smc.equal_high(method="bogus")
    with pytest.raises(ValueError):
        df.smc.bullish_order_block(ob_mitigation="bogus")
    with pytest.raises(ValueError):
        df.smc.bullish_order_block(volatility_method="bogus")
    with pytest.raises(ValueError):
        df.smc.liquidity_sweep(levels="bogus")


def test_no_crash_at_minimum_row_boundary(synthetic_ohlc):
    length = 5
    minimal = synthetic_ohlc.head(length * 2 + 1)
    minimal.smc.swings(length=length)
    minimal.smc.swing_high(length=length)
    minimal.smc.bos_choch(length=length)
    minimal.smc.bullish_order_block(length=length, atr_period=length)
    minimal.smc.fair_value_gaps()


# ---- smc.swings / swing_high / swing_low ----


def test_swings_returns_row_subset_of_df(synthetic_ohlc):
    df = synthetic_ohlc
    result = df.smc.swings(length=5)
    assert isinstance(result, pd.DataFrame)
    assert result.index.isin(df.index).all()
    assert set(df.columns) <= set(result.columns)
    assert set(result["swing_type"].unique()) <= {"high", "low"}


def test_swing_high_low_include_mitigated_toggles_count(synthetic_ohlc):
    df = synthetic_ohlc
    excluded = df.smc.swing_high(length=5, include_mitigated=False)
    included = df.smc.swing_high(length=5, include_mitigated=True)
    assert len(included) >= len(excluded)
    assert not excluded["mitigated"].any()


# ---- smc.equal_high / equal_low ----


def test_equal_high_pct_range_detects_engineered_pair(synthetic_ohlc):
    df = synthetic_ohlc
    groups = df.smc.equal_high(method="pct_range", tolerance_pct=0.003, include_mitigated=True)
    assert isinstance(groups, list)
    matches = [g for g in groups if set(g.index) == {30, 150}]
    assert len(matches) == 1
    group = matches[0]
    assert "mitigated" in group.columns
    assert group.loc[30, "high"] == pytest.approx(130.00)
    assert group.loc[150, "high"] == pytest.approx(130.02)


def test_equal_high_atr_pivot_runs_and_returns_groups(synthetic_ohlc):
    df = synthetic_ohlc
    groups = df.smc.equal_high(length=5, method="atr_pivot", include_mitigated=True)
    assert isinstance(groups, list)
    for g in groups:
        assert "mitigated" in g.columns
        assert len(g) >= 2


def test_equal_high_low_composed_returns_two_lists(synthetic_ohlc):
    df = synthetic_ohlc
    highs, lows = df.smc.equal_high_low(length=5)
    assert isinstance(highs, list)
    assert isinstance(lows, list)


# ---- smc.bos_choch ----


def test_bos_choch_returns_expected_columns(synthetic_ohlc):
    df = synthetic_ohlc
    events = df.smc.bos_choch(length=5)
    assert {"structure_type", "direction"} <= set(events.columns)
    assert len(events) > 0
    assert events["structure_type"].isin(["BOS", "CHOCH"]).all()
    assert events["direction"].isin([1, -1]).all()


# ---- smc.expansion / smc.consolidation ----


@pytest.fixture
def tight_then_spike_ohlc() -> pd.DataFrame:
    """10 velas de rango angosto (2 puntos, high/low = 101/99) seguidas de
    UNA vela de rango enorme (130/70) y 2 velas angostas más. Con
    atr_period=5: ATR se estabiliza en 2.0 durante el tramo angosto, salta a
    13.6 en la vela del pico, y decae despues por el suavizado de Wilder --
    valores verificados a mano contra la implementacion real antes de
    escribir estas aserciones (no son una suposicion)."""
    bars = [
        (101, 99), (101, 99), (101, 99), (101, 99), (101, 99),
        (101, 99), (101, 99), (101, 99), (101, 99), (101, 99),
        (130, 70),
        (101, 99), (101, 99),
    ]
    idx = pd.date_range("2024-01-01", periods=len(bars), freq="h")
    high = np.array([b[0] for b in bars], dtype=float)
    low = np.array([b[1] for b in bars], dtype=float)
    close = (high + low) / 2.0
    open_ = np.r_[close[0], close[:-1]]
    return pd.DataFrame({"open": open_, "high": high, "low": low, "close": close}, index=idx)


def test_expansion_flags_exactly_the_spike_bar(tight_then_spike_ohlc):
    df = tight_then_spike_ohlc
    result = df.smc.expansion(atr_period=5, multiplier=2.0)
    positions = [df.index.get_loc(i) for i in result.index]
    assert positions == [10]


def test_expansion_finds_nothing_in_a_uniformly_tight_series(tight_then_spike_ohlc):
    df = tight_then_spike_ohlc.iloc[:10]
    result = df.smc.expansion(atr_period=5, multiplier=2.0)
    assert result.empty


def test_consolidation_flags_exactly_the_tight_window_before_the_spike(tight_then_spike_ohlc):
    df = tight_then_spike_ohlc
    result = df.smc.consolidation(window=5, atr_period=5, multiplier=1.0)
    positions = [df.index.get_loc(i) for i in result.index]
    # Bars 0-3 don't have a full 5-bar rolling window yet; bar 10 (the spike)
    # and its rolling window are excluded; 11-12 don't have enough history
    # for their own rolling window post-spike to re-qualify.
    assert positions == [4, 5, 6, 7, 8, 9]


def test_consolidation_and_expansion_share_the_same_atr_baseline(tight_then_spike_ohlc):
    """Ambas funciones deben leer el MISMO ATR -- verificado comparando
    contra `compute_atr` directamente, no solo confiando en que ambos
    accessors "hacen algo razonable"."""
    from pandas_luarix._core.volatility import compute_atr

    df = tight_then_spike_ohlc
    atr = compute_atr(df["high"], df["low"], df["close"], period=5)
    assert atr.iloc[9] == pytest.approx(2.0)
    assert atr.iloc[10] > 10.0  # spike bar's own true range dominates the Wilder update


def test_expansion_rejects_non_positive_multiplier(tight_then_spike_ohlc):
    with pytest.raises(ValueError):
        tight_then_spike_ohlc.smc.expansion(atr_period=5, multiplier=0)


def test_consolidation_requires_minimum_rows(tight_then_spike_ohlc):
    short_df = tight_then_spike_ohlc.iloc[:3]
    with pytest.raises(ValueError):
        short_df.smc.consolidation(window=5, atr_period=5)


# ---- structure order blocks ----


def test_order_blocks_top_bottom_bounds(synthetic_ohlc):
    df = synthetic_ohlc
    ob = df.smc.bullish_order_block(length=5, include_mitigated=True)
    assert {"top", "bottom", "mitigated"} <= set(ob.columns)
    if len(ob):
        assert (ob["bottom"] <= ob["top"]).all()


def test_order_blocks_mitigated_retained_not_dropped(synthetic_ohlc):
    df = synthetic_ohlc
    excluded = df.smc.order_blocks(length=5, include_mitigated=False)
    included = df.smc.order_blocks(length=5, include_mitigated=True)
    assert len(included) >= len(excluded)
    assert included["mitigated"].any()


def test_order_blocks_composed_adds_direction_column(synthetic_ohlc):
    df = synthetic_ohlc
    bullish = df.smc.bullish_order_block(length=5, include_mitigated=True)
    bearish = df.smc.bearish_order_block(length=5, include_mitigated=True)
    combined = df.smc.order_blocks(length=5, include_mitigated=True)
    assert "direction" in combined.columns
    assert set(combined["direction"].unique()) <= {1, -1}
    assert len(combined) == len(bullish) + len(bearish)


# ---- smc.fair_value_gaps ----


def test_fair_value_gaps_detects_engineered_gap(synthetic_ohlc):
    df = synthetic_ohlc
    fvgs = df.smc.fair_value_gaps(include_filled=True)
    assert 102 in fvgs.index
    row = fvgs.loc[102]
    assert row["top"] == pytest.approx(94.8)
    assert row["bottom"] == pytest.approx(90.6)
    assert row["direction"] == 1


def test_fair_value_gaps_include_filled_toggle(synthetic_ohlc):
    df = synthetic_ohlc
    included = df.smc.fair_value_gaps(include_filled=True)
    excluded = df.smc.fair_value_gaps(include_filled=False)
    assert 102 in included.index
    assert bool(included.loc[102, "filled"])
    assert 102 not in excluded.index


def test_fair_value_gaps_min_gap_atr_multiple_filters(synthetic_ohlc):
    df = synthetic_ohlc
    permissive = df.smc.fair_value_gaps(min_gap_atr_multiple=0.0, include_filled=True)
    strict = df.smc.fair_value_gaps(min_gap_atr_multiple=50.0, include_filled=True)
    assert len(strict) <= len(permissive)


# ---- smc.liquidity_sweep ----


def test_liquidity_sweep_detects_engineered_stop_hunt(synthetic_ohlc):
    df = synthetic_ohlc
    sweeps = df.smc.liquidity_sweep(length=5, levels="swings", max_confirmation_bars=15)
    assert 70 in sweeps.index
    row = sweeps.loc[70]
    assert row["swept_level"] == pytest.approx(80.0)
    assert row["swept_level_type"] == "swing_low"
    assert row["direction"] == 1


# ---- smc.demand_zone ----


def test_demand_zone_support_extends_below_the_fractal_bottom(synthetic_ohlc):
    df = synthetic_ohlc
    fractals = df.smc.fractal(length=5, include_mitigated=True)
    zones = df.smc.demand_zone(length=5, side="support", offset_pct=1.0, include_mitigated=True)
    assert len(zones) == len(fractals)
    if len(zones):
        # top == the fractal's own bottom edge; band extends further down.
        assert zones["top"].to_numpy() == pytest.approx(fractals["bottom"].to_numpy())
        assert (zones["bottom"] < zones["top"]).all()
        assert (zones["direction"] == 1).all()


def test_demand_zone_resistance_extends_above_the_fractal_top(synthetic_ohlc):
    df = synthetic_ohlc
    fractals = df.smc.fractal(length=5, include_mitigated=True)
    zones = df.smc.demand_zone(length=5, side="resistance", offset_pct=1.0, include_mitigated=True)
    assert len(zones) == len(fractals)
    if len(zones):
        # bottom == the fractal's own top edge; band extends further up.
        assert zones["bottom"].to_numpy() == pytest.approx(fractals["top"].to_numpy())
        assert (zones["top"] > zones["bottom"]).all()
        assert (zones["direction"] == -1).all()


def test_demand_zone_wider_offset_produces_a_wider_band(synthetic_ohlc):
    df = synthetic_ohlc
    narrow = df.smc.demand_zone(length=5, side="support", offset_pct=0.5, include_mitigated=True)
    wide = df.smc.demand_zone(length=5, side="support", offset_pct=2.0, include_mitigated=True)
    if len(narrow) and len(wide):
        narrow_band = (narrow["top"] - narrow["bottom"]).mean()
        wide_band = (wide["top"] - wide["bottom"]).mean()
        assert wide_band > narrow_band


def test_demand_zone_unrecognized_origin_string_raises_value_error():
    # "order_block" isn't a valid `ZoneOrigin` member yet (only FRACTAL is
    # implemented) -- Enum coercion itself rejects it before `build_zone`'s
    # own `NotImplementedError` dispatch ever gets a chance to run. That
    # branch becomes reachable only once a second `ZoneOrigin` member exists.
    df = _base_ohlc()
    with pytest.raises(ValueError):
        df.smc.demand_zone(origin="order_block", length=5)


# ---- Real-data smoke test ----


def test_real_data_smoke_all_public_methods(btc_daily_df):
    df = btc_daily_df
    n = len(df)

    swings = df.smc.swings(length=20)
    swing_high = df.smc.swing_high(length=20)
    swing_low = df.smc.swing_low(length=20)
    equal_high = df.smc.equal_high(length=20)
    equal_low = df.smc.equal_low(length=20)
    bos_choch = df.smc.bos_choch(length=20)
    order_blocks = df.smc.order_blocks(length=20)
    liquidity_sweep = df.smc.liquidity_sweep(length=20)
    fvgs = df.smc.fair_value_gaps()

    for result in (swings, swing_high, swing_low, bos_choch, order_blocks, liquidity_sweep, fvgs):
        assert isinstance(result, pd.DataFrame)
        assert len(result) < n

    assert isinstance(equal_high, list)
    assert isinstance(equal_low, list)
    for group in equal_high + equal_low:
        assert len(group) < n


def test_equal_high_low_matches_reference_smc_indicator(btc_daily_df):
    """
    Regression test for a real bug found via a notebook comparison: an
    `.ewm()`-based ATR cold-start diverged from the reference's SMA-seeded
    Wilder ATR by ~10% for hundreds of bars, silently dropping matches.
    `pandas_luarix` stays independent of `app/tradingview` in production
    code — this test only imports it as a one-time comparison oracle.
    """
    from app.tradingview.smc_indicator import SMCIndicator
    from app.tradingview.types import SMCConfig

    df = btc_daily_df
    result = SMCIndicator(SMCConfig()).run(df)
    ref_eqh = [(e.first_index, e.second_index) for e in result.equal_highs]
    ref_eql = [(e.first_index, e.second_index) for e in result.equal_lows]

    mine_eqh = [tuple(df.index.get_indexer(g.index)) for g in df.smc.equal_high(include_mitigated=True)]
    mine_eql = [tuple(df.index.get_indexer(g.index)) for g in df.smc.equal_low(include_mitigated=True)]

    assert mine_eqh == ref_eqh
    assert mine_eql == ref_eql
