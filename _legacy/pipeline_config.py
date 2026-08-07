from dataclasses import dataclass


@dataclass
class BacktestConfig:
    SYMBOL:           str   = "BTCUSDT"
    CSV_PATH:         str   = "marketdata/BTCUSDT_1d.csv"
    START_DATE:       str   = "2025-01-01"
    INITIAL_CAPITAL:  float = 1000.0
    SCORE_THRESHOLD:  int   = 50
    CANDLE_DELAY_MS:  int   = 80
    CHART_WIDTH:      int   = 1400
    CHART_HEIGHT:     int   = 800
    SAVE_CSV:         bool  = True
    SAVE_JSON:        bool  = True
