from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from fastapi_server.services.market_data_service import NoDataError


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(ValueError)
    async def value_error_handler(request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(NoDataError)
    async def no_data_error_handler(request: Request, exc: NoDataError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})
