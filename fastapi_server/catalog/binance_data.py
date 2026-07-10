import json
from functools import lru_cache
from pathlib import Path

DATA_PATH = Path(__file__).resolve().parent.parent / "utils" / "data" / "binance.json"


@lru_cache
def load_binance_data() -> dict:
    with DATA_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)
