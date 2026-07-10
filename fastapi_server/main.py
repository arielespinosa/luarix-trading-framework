import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from fastapi_server.errors import register_exception_handlers
from fastapi_server.routers import analysis, brokers, indicators, meta, smc

app = FastAPI(title="Nexora Indicators API")

cors_origins = os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

register_exception_handlers(app)

app.include_router(meta.router)
app.include_router(indicators.router)
app.include_router(smc.router)
app.include_router(brokers.router)
app.include_router(analysis.router)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("fastapi_server.main:app", host="0.0.0.0", port=8000, reload=True)
