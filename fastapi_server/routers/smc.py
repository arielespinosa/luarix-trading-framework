from typing import Any

import pandas_luarix  # noqa: F401  (registra el accessor df.smc)
from fastapi import APIRouter, Depends

from app.brokers.market_data.binance import BinanceMarketDataProvider
from fastapi_server.dependencies import get_binance_provider
from fastapi_server.schemas.common import COMMON_FIELDS
from fastapi_server.schemas.smc import FairValueGapsRequest, FractalRequest, LiquiditySweepRequest
from fastapi_server.services.market_data_service import fetch_ohlcv
from fastapi_server.services.visual_elements import (
    convert_fair_value_gaps,
    convert_fractal,
    convert_liquidity_sweep,
    elements_response,
)

router = APIRouter(prefix="/smc", tags=["smc"])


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


@router.post("/liquidity-sweep")
def run_liquidity_sweep(
    request: LiquiditySweepRequest, provider: BinanceMarketDataProvider = Depends(get_binance_provider)
):
    df = _fetch(request, provider)
    result = df.smc.liquidity_sweep(**_kwargs(request))
    return elements_response(convert_liquidity_sweep(result), indicator_id="liquidity_sweep")


@router.post("/fair-value-gaps")
def run_fair_value_gaps(
    request: FairValueGapsRequest, provider: BinanceMarketDataProvider = Depends(get_binance_provider)
):
    df = _fetch(request, provider)
    result = df.smc.fair_value_gaps(**_kwargs(request))
    return elements_response(convert_fair_value_gaps(result), indicator_id="fair_value_gaps")


@router.post("/fractal")
def run_fractal(request: FractalRequest, provider: BinanceMarketDataProvider = Depends(get_binance_provider)):
    df = _fetch(request, provider)
    result = df.smc.fractal(**_kwargs(request))
    return elements_response(convert_fractal(result), indicator_id="fractal")
