import json
import pandas as pd

from backtesting_analizer.trade_plot import plot_trade

# ── Configuración ─────────────────────────────────────────────────────────────
JOURNAL_PATH = "logs/BTCUSDT_journal.json"
DATA_PATH    = "backtests_data/BTCUSDT/4h.csv"
TRADE_ID     = "1"      # ← cambiar al ID del trade a analizar
SAVE_TO      = None     # ruta PNG para guardar, o None para mostrar en pantalla
WINDOW       = 60       # velas a mostrar alrededor de cada evento
# ─────────────────────────────────────────────────────────────────────────────


def _load_journal(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _load_4h(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    if "Unnamed: 0" in df.columns:
        df = df.drop(columns="Unnamed: 0")
    df["date"] = pd.to_datetime(df["date"], utc=True).dt.tz_localize(None)
    return df


if __name__ == "__main__":
    journal = _load_journal(JOURNAL_PATH)
    trades  = journal.get("trades", {})

    if TRADE_ID not in trades:
        available = list(trades.keys())
        print(f"Trade ID '{TRADE_ID}' no encontrado.")
        print(f"Trades disponibles: {available}")
    else:
        trade  = trades[TRADE_ID]
        df_4h  = _load_4h(DATA_PATH)
        plot_trade(trade, df_4h, window=WINDOW, save_to=SAVE_TO)
