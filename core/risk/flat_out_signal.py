from __future__ import annotations

import pandas as pd

# Parametri identici al FROZEN
EWMA_SPAN = 21
LOOKBACK_DAYS = 10
VOL_THR = 0.80
MIN_POSITIONS = 20
MIN_POSITIONS_EWMA = 10  # soglia minima per includere una sessione nel calcolo EWMA


def compute_flat_out_signal(df: pd.DataFrame) -> pd.DataFrame:
    """Calcola vol_delta_10d e flat_out_triggered su portfolio_state_daily.

    Input atteso: DataFrame con colonne 'date', 'unrealized_r', 'open_positions_count'.
    Restituisce il DataFrame con le colonne aggiuntive:
      - delta_unr_norm     : diff giornaliero di unrealized_r normalizzato per le posizioni
      - ewma_vol           : EWMA della deviazione standard di delta_unr_norm (span=21)
      - vol_delta_10d      : rapporto ewma_vol corrente / ewma_vol 10 sessioni fa - 1
      - flat_out_triggered : True se vol_delta_10d > 80% e posizioni >= 20 per entrambe le date

    Sessioni con open_positions_count < MIN_POSITIONS_EWMA (corrente o precedente) vengono
    escluse dall'EWMA per evitare che spike artificiali da portfolio sottile inquinino il segnale.
    """
    df = df.copy().sort_values("date").reset_index(drop=True)
    pos = df["open_positions_count"].clip(lower=1)
    df["delta_unr_norm"] = df["unrealized_r"].diff() / pos
    # Maschera periodi con portfolio sottile (corrente o sessione precedente)
    thin = pos < MIN_POSITIONS_EWMA
    thin_or_prev = thin | thin.shift(1, fill_value=True)
    df.loc[thin_or_prev, "delta_unr_norm"] = float("nan")
    df["ewma_vol"] = df["delta_unr_norm"].ewm(span=EWMA_SPAN, min_periods=10).std()
    df["vol_delta_10d"] = df["ewma_vol"] / df["ewma_vol"].shift(LOOKBACK_DAYS) - 1
    pos_ago10 = pos.shift(LOOKBACK_DAYS)
    df["flat_out_triggered"] = (
        df["vol_delta_10d"].notna()
        & (df["vol_delta_10d"] > VOL_THR)
        & (pos >= MIN_POSITIONS)
        & pos_ago10.notna()
        & (pos_ago10 >= MIN_POSITIONS)
    )
    return df


def latest_signal_row(df: pd.DataFrame) -> pd.Series | None:
    """Ritorna la riga più recente del DataFrame con il segnale calcolato, o None se vuoto."""
    enriched = compute_flat_out_signal(df)
    if enriched.empty:
        return None
    return enriched.iloc[-1]
