import pandas as pd


def df_to_ligthweigth_chart(fpath: str|None = None, df: pd.DataFrame|None = None, remove_volume=True) -> pd.DataFrame:
    if not fpath or df:
        raise Exception("Must provide at least one of the params")
    
    if fpath and not df:
        try:
            df = pd.read_csv(fpath)
        except FileNotFoundError as err:
            print(err)
            return
    
    lwc_df = df.copy()

    if 'Unnamed: 0' in lwc_df.columns:
        lwc_df = lwc_df.drop(columns='Unnamed: 0')

    if remove_volume and 'volume' in lwc_df.columns:
        lwc_df = lwc_df.drop(columns='volume')

    lwc_df = lwc_df.rename(columns={'date': 'time'})
    lwc_df['time'] = pd.to_datetime(lwc_df['time'])
    lwc_df = lwc_df.rename(columns={"date": "time"})
    lwc_df["time"] = (pd.to_datetime(lwc_df["time"], utc=True).dt.tz_localize(None))
    return lwc_df