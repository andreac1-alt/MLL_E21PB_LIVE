from __future__ import annotations

from pathlib import Path

import pandas as pd

BASE_DIR = Path(__file__).resolve().parents[2]
_STATE_PATH = (
    BASE_DIR / "output" / "portfolio_live" / "full" / "MLL_PB" / "base" / "portfolio_state_daily.csv"
)


def _load_state() -> pd.DataFrame:
    if not _STATE_PATH.exists():
        raise FileNotFoundError(f"portfolio_state_daily.csv non trovato: {_STATE_PATH}")
    df = pd.read_csv(_STATE_PATH, keep_default_na=False)
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["date"]).sort_values("date").reset_index(drop=True)
    equity_net = pd.to_numeric(df.get("equity_mtm_r_net"), errors="coerce") if "equity_mtm_r_net" in df.columns else None
    if equity_net is not None and equity_net.notna().all():
        df["mtm_r_day_net"] = equity_net.diff().fillna(equity_net).round(4)
    else:
        df["mtm_r_day_net"] = df.get("mtm_r_day")
    return df


def _fmt(value, digits: int = 4) -> str:
    if value is None:
        return "N/D"
    try:
        f = float(value)
        return "N/D" if pd.isna(f) else f"{f:.{digits}f}"
    except Exception:
        return str(value)


def build_status_message() -> str:
    """Snapshot rapido: ultima BD, prossima BD, equity, posizioni aperte."""
    from core.trade_console.mobile_service import compute_next_market_date

    df = _load_state()
    if df.empty:
        return "Portfolio vuoto."
    last = df.iloc[-1]
    last_bd = pd.Timestamp(last["date"]).normalize()
    next_bd = compute_next_market_date(last_bd)
    tickers = str(last.get("open_tickers", "")).strip()

    lines = [
        "STATUS MLL1_E21PB_LIVE",
        f"Ultima BD:        {last_bd.strftime('%Y-%m-%d')}",
        f"Prossima BD:      {next_bd.strftime('%Y-%m-%d')}",
        f"Equity R netto:   {_fmt(last.get('equity_mtm_r_net'))}",
        f"Realized R netto: {_fmt(last.get('realized_r_cum_net'))}",
        f"Costi cum R:      {_fmt(last.get('costs_r_cum'))}",
        f"Unrealized R:     {_fmt(last.get('unrealized_r'))}",
        f"Day R netto:      {_fmt(last.get('mtm_r_day_net'))}",
        f"Drawdown R netto: {_fmt(last.get('drawdown_mtm_r_net') or last.get('drawdown_mtm_r'))}",
        f"Posizioni aperte: {last.get('open_positions_count', 'N/D')}",
    ]
    if tickers:
        lines.append(f"Ticker aperti:    {tickers}")
    return "\n".join(lines)


def build_portfolio_message(n: int = 15) -> str:
    """Tabella storico ultime N righe del portfolio state."""
    df = _load_state()
    if df.empty:
        return "Portfolio vuoto."
    rows = df.tail(n)

    header = f"PORTFOLIO LIVE — ultimi {len(rows)} giorni\n"
    col_h = f"{'Data':<12} {'EqRn':>7} {'RealRn':>7} {'UnrR':>7} {'DayR':>7} {'DDR':>7} {'Pos':>4}"
    sep = "─" * len(col_h)
    lines = [header, col_h, sep]

    for _, row in rows.iterrows():
        date = pd.Timestamp(row["date"]).strftime("%Y-%m-%d")
        eq   = _fmt(row.get("equity_mtm_r_net") or row.get("equity_mtm_r"))
        real = _fmt(row.get("realized_r_cum_net") or row.get("realized_r_cum"))
        unr  = _fmt(row.get("unrealized_r"))
        day  = _fmt(row.get("mtm_r_day_net"))
        dd   = _fmt(row.get("drawdown_mtm_r_net") or row.get("drawdown_mtm_r"))
        pos  = str(row.get("open_positions_count", ""))
        lines.append(f"{date:<12} {eq:>7} {real:>7} {unr:>7} {day:>7} {dd:>7} {pos:>4}")

    last = df.iloc[-1]
    tickers = str(last.get("open_tickers", "")).strip()
    if tickers:
        lines.append(f"\nTicker aperti: {tickers}")
    return "\n".join(lines)
