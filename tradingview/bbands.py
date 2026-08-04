import pandas as pd
import pandas_ta_classic as ta


def bb50(close: pd.Series, length:int = 50):
    bb50 = ta.bbands(close, length)
    if bb50 is None:
        return None, None, None
    bb50_l = bb50[f"BBL_{length}_2.0"]
    bb50_m = bb50[f"BBM_{length}_2.0"]
    bb50_u = bb50[f"BBU_{length}_2.0"]
    return bb50_u, bb50_m, bb50_l
