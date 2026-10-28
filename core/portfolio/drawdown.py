from __future__ import annotations

import pandas as pd


def drawdown_from_peak(state: pd.DataFrame, equity_col: str) -> pd.Series:
    """Drawdown corrente dal picco storico di equity (picco iniziale 0), allineato all'indice di state.

    Il max drawdown del periodo e' il minimo di questa serie.
    """
    dates = pd.to_datetime(state["date"], errors="coerce")
    order = dates.sort_values(kind="stable").index
    equity = pd.to_numeric(state.loc[order, equity_col], errors="coerce")
    peak = equity.cummax().clip(lower=0.0)
    return (equity - peak).reindex(state.index).round(4)
