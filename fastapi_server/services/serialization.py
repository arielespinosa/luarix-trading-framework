from typing import Any

import numpy as np
import pandas as pd


def _to_json_safe(value: Any) -> Any:
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if value is None or isinstance(value, (str, bool, int, list, dict)):
        return value
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    return value


def dataframe_to_rows(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Convierte un DataFrame indexado por fecha en una lista de dicts JSON-safe."""
    if df.empty:
        return []
    records = df.reset_index().rename(columns={"date": "time"}).to_dict(orient="records")
    return [{k: _to_json_safe(v) for k, v in row.items()} for row in records]


def rows_response(df: pd.DataFrame) -> dict[str, Any]:
    rows = dataframe_to_rows(df)
    return {"data": rows, "count": len(rows)}
