import pandas as pd


def json_safe(value):
    if pd.isna(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if hasattr(value, "item"):  # escalares numpy (float64/int64/bool_) -> tipo Python nativo
        return value.item()
    return value


def records(df):
    if df is None or df.empty:
        return []
    return [{key: json_safe(value) for key, value in record.items()} for record in df.to_dict("records")]
