from typing import Literal

from pydantic import BaseModel


class ProviderOut(BaseModel):
    id: str
    name: str
    description: str
    assets: list[str]
    intervals: list[str]


class IntervalOut(BaseModel):
    id: str
    label: str


class IndicatorMetadataOut(BaseModel):
    id: str
    name: str
    description: str
    group: Literal["indicator", "smc", "analysis"]
    category: str
    icon: str
    endpoint: str
    kind: Literal["marker", "line", "box", "line_series", "multiline_series"]
