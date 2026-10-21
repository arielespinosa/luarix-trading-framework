# -*- coding: utf-8 -*-
"""`luarix_trading.market`: resumen del mercado y screener sobre un exchange
falso con las capacidades de luarix-exchange-library."""

import unittest
from datetime import UTC, datetime

from luarix_exchange.capabilities import Exchange, FundingRates, TickerStats
from luarix_exchange.models.brokers import Market
from luarix_exchange.models.global_market import AssetMarketCap, FearGreed, GlobalMarket
from luarix_exchange.models.market import FundingRate, Ticker24h

from luarix_trading.market import build_overview, is_leveraged_token, screen, sector_of, to_dict
from luarix_trading.market.overview import thin


def ticker(base: str, change: float, volume: float, quote: str = "USDT", high: float = 110, low: float = 100) -> Ticker24h:
    return Ticker24h(
        symbol=f"{base}{quote}", base=base, quote=quote, market="spot", last=105.0, open=100.0, high=high, low=low,
        change_pct=change, volume_base=volume / 105, volume_quote=volume,
    )


TICKERS = [
    ticker("BTC", 2.0, 900_000_000),
    ticker("ETH", 1.5, 400_000_000),
    ticker("SOL", -3.0, 150_000_000),
    ticker("DOGE", 12.0, 80_000_000),
    ticker("PEPE", -8.0, 40_000_000),
    ticker("FET", 5.0, 20_000_000),
    ticker("TINY", 40.0, 50_000),             # sin liquidez: fuera del universo
    ticker("USDC", 0.01, 2_000_000_000),      # stablecoin: fuera
    ticker("BTCUP", 6.0, 5_000_000),          # apalancado: fuera
    ticker("ETH", 1.0, 300_000_000, quote="BTC"),  # otra moneda cotizada
]


class FakeSpotExchange(Exchange, TickerStats):
    name = "fake"
    label = "Fake"
    markets = frozenset({Market.SPOT})

    def get_tickers_24h(self, market="spot"):
        return TICKERS


class FakeFuturesExchange(Exchange, TickerStats, FundingRates):
    name = "fakefut"
    label = "Fake Futures"
    markets = frozenset({Market.SPOT, Market.FUTURES})
    capability_markets = {TickerStats.capability: frozenset({Market.FUTURES})}

    def __init__(self, funding_fails=False):
        self.funding_fails = funding_fails

    def get_tickers_24h(self, market="spot"):
        return [t.__class__(**{**t.__dict__, "market": "futures"}) for t in TICKERS]

    def get_funding_rates(self):
        if self.funding_fails:
            raise RuntimeError("down")
        return [
            FundingRate("BTCUSDT", "BTC", "USDT", 0.0001),
            FundingRate("ETHUSDT", "ETH", "USDT", -0.0002),
            FundingRate("SOLUSDT", "SOL", "USDT", 0.0005, interval_hours=4),
        ]


class FakeGlobal:
    def get_global(self):
        return GlobalMarket(2.8e12, 9e10, -0.5, {"BTC": 59.6})

    def get_top_assets(self, limit=100):
        return [AssetMarketCap("bitcoin", "BTC", "Bitcoin", 1, 84000, 2.3, 3.4, 1.7e12, 3e10, sparkline_7d=[float(i) for i in range(168)])]


class BrokenSentiment:
    def get_fear_greed(self, days=30):
        raise TimeoutError("timeout")


class OverviewTests(unittest.TestCase):
    def setUp(self):
        self.overview = build_overview(FakeSpotExchange(), now=datetime(2026, 10, 21, tzinfo=UTC))

    def test_the_universe_drops_stables_leveraged_illiquid_and_other_quotes(self):
        self.assertEqual(self.overview.pairs, 6)
        self.assertEqual(self.overview.market, "spot")

    def test_breadth_and_volume_share(self):
        self.assertEqual((self.overview.breadth.advancers, self.overview.breadth.decliners), (4, 2))
        total = 900e6 + 400e6 + 150e6 + 80e6 + 40e6 + 20e6
        self.assertAlmostEqual(self.overview.volume_quote, total)
        self.assertAlmostEqual(self.overview.volume_share["BTC"], 900e6 / total * 100)

    def test_movers_are_liquid_and_signed(self):
        self.assertEqual([m.base for m in self.overview.gainers], ["DOGE", "FET", "BTC", "ETH"])
        self.assertEqual([m.base for m in self.overview.losers], ["PEPE", "SOL"])
        self.assertEqual(self.overview.most_active[0].base, "BTC")
        self.assertEqual([m.base for m in self.overview.majors], ["BTC", "ETH", "SOL"])

    def test_sectors_are_volume_weighted(self):
        layer1 = next(s for s in self.overview.sectors if s.sector == "Layer 1")
        expected = (2.0 * 900e6 + 1.5 * 400e6 - 3.0 * 150e6) / (900e6 + 400e6 + 150e6)
        self.assertAlmostEqual(layer1.change_pct, expected)
        self.assertEqual(layer1.leader.base, "BTC")

    def test_no_funding_without_the_capability(self):
        self.assertIsNone(self.overview.funding)
        self.assertNotIn("funding", self.overview.pulse.components)

    def test_pulse_is_bounded_and_labelled(self):
        self.assertTrue(0 <= self.overview.pulse.score <= 100)
        self.assertIn(self.overview.pulse.label, {"Extreme fear", "Fear", "Neutral", "Greed", "Extreme greed"})

    def test_serializes_to_json_types(self):
        data = to_dict(self.overview)
        self.assertEqual(data["generated_at"], "2026-10-21T00:00:00+00:00")
        self.assertIsInstance(data["breadth"], dict)


class FuturesOverviewTests(unittest.TestCase):
    def test_uses_futures_when_spot_has_no_stats_and_adds_funding(self):
        overview = build_overview(FakeFuturesExchange())
        self.assertEqual(overview.market, "futures")
        self.assertAlmostEqual(overview.funding.average, (0.0001 - 0.0002 + 0.0005) / 3)
        self.assertEqual(overview.funding.highest[0].base, "SOL")
        self.assertEqual(overview.funding.lowest[0].base, "ETH")
        # 4h intervals: six a day.
        self.assertAlmostEqual(overview.funding.highest[0].annualized_pct, 0.0005 * 6 * 365 * 100)

    def test_optional_sources_fail_into_errors_not_exceptions(self):
        overview = build_overview(
            FakeFuturesExchange(funding_fails=True), global_source=FakeGlobal(), sentiment_source=BrokenSentiment()
        )
        self.assertIsNone(overview.funding)
        self.assertEqual(overview.global_market.dominance, {"BTC": 59.6})
        self.assertEqual(overview.fear_greed, [])
        self.assertEqual(len(overview.errors), 2)

    def test_sparklines_are_thinned(self):
        overview = build_overview(FakeSpotExchange(), global_source=FakeGlobal())
        sparkline = overview.top_assets[0].sparkline_7d
        self.assertEqual(len(sparkline), 42)
        self.assertEqual(sparkline[-1], 167.0)

    def test_a_market_without_stats_is_refused(self):
        with self.assertRaises(NotImplementedError):
            build_overview(FakeFuturesExchange(), market="spot")


class ScreenerTests(unittest.TestCase):
    def test_filters_and_sorts(self):
        rows = screen(TICKERS, quote="USDT", min_volume=30_000_000, sort="change")
        self.assertEqual([r.base for r in rows], ["DOGE", "BTC", "ETH", "SOL", "PEPE"])
        self.assertAlmostEqual(rows[0].range_pct, 10.0)

    def test_sector_watchlist_search_and_change_range(self):
        self.assertEqual([r.base for r in screen(TICKERS, sectors=["Meme"])], ["DOGE", "PEPE"])
        self.assertEqual([r.base for r in screen(TICKERS, quote="USDT", bases=["sol", "fet"])], ["SOL", "FET"])
        self.assertEqual([r.symbol for r in screen(TICKERS, search="eth/btc")], ["ETHBTC"])
        self.assertEqual([r.base for r in screen(TICKERS, quote="USDT", change_min=0, change_max=6, min_volume=1e6)], ["BTC", "ETH", "FET"])

    def test_a_list_of_rows_serializes(self):
        rows = to_dict(screen(TICKERS, quote="USDT", limit=2))
        self.assertEqual([r["base"] for r in rows], ["BTC", "ETH"])

    def test_funding_joins_by_symbol(self):
        rows = screen(TICKERS, quote="USDT", funding=[FundingRate("BTCUSDT", "BTC", "USDT", 0.0001)], sort="funding")
        self.assertEqual(rows[0].funding_rate, 0.0001)

    def test_rejects_unknown_sort(self):
        with self.assertRaises(ValueError):
            screen(TICKERS, sort="marketcap")


class SectorTests(unittest.TestCase):
    def test_sector_of_handles_scaled_futures_assets(self):
        self.assertEqual(sector_of("PEPE"), "Meme")
        self.assertEqual(sector_of("1000PEPE"), "Meme")
        self.assertEqual(sector_of("WHATEVER"), "Other")

    def test_leveraged_tokens_but_not_coins_ending_in_up(self):
        self.assertTrue(is_leveraged_token("BTCUP"))
        self.assertTrue(is_leveraged_token("ETHDOWN"))
        self.assertFalse(is_leveraged_token("SYRUP"))
        self.assertFalse(is_leveraged_token("JUP"))

    def test_thin_keeps_short_series(self):
        self.assertEqual(thin([1.0, 2.0]), [1.0, 2.0])


if __name__ == "__main__":
    unittest.main()
