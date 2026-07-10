from typing import Any

import pandas_luarix  # noqa: F401  (registra los accessors df.smc/df.indicators)
from fastapi import APIRouter, Depends

from app.brokers.market_data.binance import BinanceMarketDataProvider
from fastapi_server.dependencies import get_binance_provider
from fastapi_server.schemas.common import COMMON_FIELDS
from fastapi_server.schemas.structure import (
    BB50Request,
    BearishOrderBlockRequest,
    BosChochRequest,
    BullishOrderBlockRequest,
    EqualHighLowRequest,
    EqualHighRequest,
    EqualLowRequest,
    OrderBlocksRequest,
    StochasticOscillatorRequest,
    SwingHighRequest,
    SwingLowRequest,
    SwingsRequest,
)
from fastapi_server.services.market_data_service import fetch_ohlcv
from fastapi_server.services.visual_elements import (
    convert_bb50,
    convert_bearish_order_block,
    convert_bos_choch,
    convert_bullish_order_block,
    convert_equal_high,
    convert_equal_low,
    convert_order_blocks,
    convert_stochastic_oscillator,
    convert_swing_high,
    convert_swing_low,
    convert_swings,
    elements_response,
)

router = APIRouter(prefix="/indicators", tags=["indicators"])


def _kwargs(request) -> dict[str, Any]:
    return request.model_dump(exclude=COMMON_FIELDS)


def _fetch(request, provider: BinanceMarketDataProvider):
    return fetch_ohlcv(
        provider,
        request.symbol,
        request.provider,
        request.interval,
        request.start_date,
        request.end_date,
    )


@router.post("/swings")
def run_swings(request: SwingsRequest, provider: BinanceMarketDataProvider = Depends(get_binance_provider)):
    df = _fetch(request, provider)
    result = df.smc.swings(**_kwargs(request))
    return elements_response(convert_swings(result), indicator_id="swings")


@router.post("/swing-high")
def run_swing_high(request: SwingHighRequest, provider: BinanceMarketDataProvider = Depends(get_binance_provider)):
    df = _fetch(request, provider)
    result = df.smc.swing_high(**_kwargs(request))
    return elements_response(convert_swing_high(result), indicator_id="swing_high")


@router.post("/swing-low")
def run_swing_low(request: SwingLowRequest, provider: BinanceMarketDataProvider = Depends(get_binance_provider)):
    df = _fetch(request, provider)
    result = df.smc.swing_low(**_kwargs(request))
    return elements_response(convert_swing_low(result), indicator_id="swing_low")


@router.post("/equal-high")
def run_equal_high(request: EqualHighRequest, provider: BinanceMarketDataProvider = Depends(get_binance_provider)):
    df = _fetch(request, provider)
    groups = df.smc.equal_high(**_kwargs(request))
    return elements_response(convert_equal_high(groups), indicator_id="equal_high")


@router.post("/equal-low")
def run_equal_low(request: EqualLowRequest, provider: BinanceMarketDataProvider = Depends(get_binance_provider)):
    df = _fetch(request, provider)
    groups = df.smc.equal_low(**_kwargs(request))
    return elements_response(convert_equal_low(groups), indicator_id="equal_low")


@router.post("/equal-high-low")
def run_equal_high_low(
    request: EqualHighLowRequest, provider: BinanceMarketDataProvider = Depends(get_binance_provider)
):
    df = _fetch(request, provider)
    equal_high_groups, equal_low_groups = df.smc.equal_high_low(**_kwargs(request))
    elements = convert_equal_high(equal_high_groups) + convert_equal_low(equal_low_groups)
    return elements_response(elements, indicator_id="equal_high_low")


@router.post("/bos-choch")
def run_bos_choch(request: BosChochRequest, provider: BinanceMarketDataProvider = Depends(get_binance_provider)):
    df = _fetch(request, provider)
    result = df.smc.bos_choch(**_kwargs(request))
    return elements_response(convert_bos_choch(result), indicator_id="bos_choch")


@router.post("/bullish-order-block")
def run_bullish_order_block(
    request: BullishOrderBlockRequest, provider: BinanceMarketDataProvider = Depends(get_binance_provider)
):
    df = _fetch(request, provider)
    result = df.smc.bullish_order_block(**_kwargs(request))
    return elements_response(convert_bullish_order_block(result), indicator_id="bullish_order_block")


@router.post("/bearish-order-block")
def run_bearish_order_block(
    request: BearishOrderBlockRequest, provider: BinanceMarketDataProvider = Depends(get_binance_provider)
):
    df = _fetch(request, provider)
    result = df.smc.bearish_order_block(**_kwargs(request))
    return elements_response(convert_bearish_order_block(result), indicator_id="bearish_order_block")


@router.post("/order-blocks")
def run_order_blocks(
    request: OrderBlocksRequest, provider: BinanceMarketDataProvider = Depends(get_binance_provider)
):
    df = _fetch(request, provider)
    result = df.smc.order_blocks(**_kwargs(request))
    return elements_response(convert_order_blocks(result), indicator_id="order_blocks")


@router.post("/bb50")
def run_bb50(request: BB50Request, provider: BinanceMarketDataProvider = Depends(get_binance_provider)):
    df = _fetch(request, provider)
    result = df.indicators.bb50(**_kwargs(request))
    return elements_response(convert_bb50(result))


@router.post("/stochastic-oscillator")
def run_stochastic_oscillator(
    request: StochasticOscillatorRequest, provider: BinanceMarketDataProvider = Depends(get_binance_provider)
):
    df = _fetch(request, provider)
    result = df.indicators.stochastic_oscillator(**_kwargs(request))
    return elements_response(convert_stochastic_oscillator(result))
