from fastapi import APIRouter

from fastapi_server.catalog.indicators import get_by_group
from fastapi_server.catalog.intervals import INTERVALS
from fastapi_server.catalog.providers import PROVIDERS
from fastapi_server.schemas.catalog import IndicatorMetadataOut, IntervalOut, ProviderOut

router = APIRouter()


@router.get("/providers", response_model=list[ProviderOut])
def list_providers() -> list[ProviderOut]:
    return PROVIDERS


@router.get("/intervals", response_model=list[IntervalOut])
def list_intervals() -> list[IntervalOut]:
    return INTERVALS


@router.get("/indicators", response_model=list[IndicatorMetadataOut])
def list_structure_indicators() -> list[IndicatorMetadataOut]:
    return get_by_group("indicator")


@router.get("/smc", response_model=list[IndicatorMetadataOut])
def list_smc_indicators() -> list[IndicatorMetadataOut]:
    return get_by_group("smc")


@router.get("/analysis", response_model=list[IndicatorMetadataOut])
def list_analysis_indicators() -> list[IndicatorMetadataOut]:
    return get_by_group("analysis")
