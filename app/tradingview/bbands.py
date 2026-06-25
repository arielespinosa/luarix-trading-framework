import pandas as pd
import pandas_ta_classic as ta


def bb50(close: pd.Series, length:int = 50) -> tuple[int, int, int]:
    bb50 = ta.bbands(close, length)
    bb50_l = bb50["BBL_50_2.0"]
    bb50_m = bb50["BBM_50_2.0"]
    bb50_u = bb50["BBU_50_2.0"]
    return bb50_u, bb50_m, bb50_l
