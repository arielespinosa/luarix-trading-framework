from fastapi import APIRouter

from fastapi_server.schemas.brokers import CandlesRequest
from fastapi_server.services.broker_data_service import fetch_broker_candles
from fastapi_server.services.serialization import rows_response

router = APIRouter(prefix="/brokers", tags=["brokers"])


@router.post("/candles")
def get_candles(request: CandlesRequest):
    df = fetch_broker_candles(
        request.broker,
        request.symbol,
        request.interval,
        request.start_date,
        request.end_date,
        request.testnet,
    )
    return rows_response(df)
