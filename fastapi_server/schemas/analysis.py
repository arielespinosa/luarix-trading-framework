from typing import Literal

from fastapi_server.schemas.common import OHLCVRequestBase


class DivergenceRequest(OHLCVRequestBase):
    length: int = 5  # longitud de pivote para la divergencia (no confundir con stochastic_length)
    source: Literal["slow_k", "fast_d"] = "slow_k"
    stochastic_length: int = 14
    stochastic_d_length: int = 3
