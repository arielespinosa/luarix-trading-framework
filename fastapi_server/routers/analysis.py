from typing import Any

import pandas_luarix  # noqa: F401  (registra el accessor df.analysis)
from fastapi import APIRouter, Depends

from app.brokers.market_data.binance import BinanceMarketDataProvider
from fastapi_server.dependencies import get_binance_provider
from fastapi_server.schemas.analysis import DivergenceRequest
from fastapi_server.schemas.common import COMMON_FIELDS
from fastapi_server.services.market_data_service import fetch_ohlcv
from fastapi_server.services.visual_elements import convert_divergence, elements_response

router = APIRouter(prefix="/analysis", tags=["analysis"])


def _fetch(request, provider: BinanceMarketDataProvider):
    return fetch_ohlcv(
        provider,
        request.symbol,
        request.provider,
        request.interval,
        request.start_date,
        request.end_date,
    )


@router.post("/divergence")
def run_divergence(
    request: DivergenceRequest, provider: BinanceMarketDataProvider = Depends(get_binance_provider)
):
    df = _fetch(request, provider)
    stochastic = df.indicators.stochastic_oscillator(
        length=request.stochastic_length, d_length=request.stochastic_d_length
    )
    result = df.analysis.divergence(indicator=stochastic[request.source], length=request.length)
    return elements_response(convert_divergence(result), indicator_id="divergence")
