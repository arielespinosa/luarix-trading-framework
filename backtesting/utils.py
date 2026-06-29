import pandas as pd


def candle_to_bar(row):

    return {
        "time": row["date"],
        "open": row["open"],
        "high": row["high"],
        "low": row["low"],
        "close": row["close"],
        "volume": row["volume"],
    }


def prep_df(df):

    cols = [
        c
        for c in [
            "open",
            "high",
            "low",
            "close",
            "volume",
        ]
        if c in df.columns
    ]

    return (
        df.rename(columns={"date": "time"})[
            ["time"] + cols
        ]
        .copy()
    )