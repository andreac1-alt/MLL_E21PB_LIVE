from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from core.portfolio.paths import get_portfolio_full_dir
from core.risk.flat_out_signal import compute_flat_out_signal
from core.trade_state import LIVE_STATUSES, normalize_trade_state_df, trade_state_path_for_date
from tools.strategy_EMA21_SMA50 import load_cached_price_history

DEFAULT_STRATEGY_ID = "MLL_PB"
DEFAULT_VARIANT_ID = "base"
DEFAULT_MARKET_CALENDAR = "NYSE"

# Parametri identici alla logica FROZEN (experiments/forced_flat), adattati alla cadenza live.
FLAT_DAYS = 20
STERILIZE_DAYS = 40
VOL_THR_REENTRY = 0.70

OVERLAY_STATUS_INACTIVE = "inactive"
OVERLAY_STATUS_ACTIVE_FLAT = "active_flat"
OVERLAY_STATUS_REENTRY = "reentry_window"


def _default_state() -> dict:
    return {
        "status": OVERLAY_STATUS_INACTIVE,
        "trigger_date": None,
        "action_date": None,
        "flat_end_date": None,
        "sterilization_end_date": None,
        "snapshot_tickers": [],
        "reentry_done": False,
        "reentry_date": None,
    }


def overlay_dir(strategy_id: str = DEFAULT_STRATEGY_ID, variant_id: str = DEFAULT_VARIANT_ID) -> Path:
    return get_portfolio_full_dir(strategy_id, variant_id, layer="live") / "risk_overlay"


def state_path(strategy_id: str = DEFAULT_STRATEGY_ID, variant_id: str = DEFAULT_VARIANT_ID) -> Path:
    return overlay_dir(strategy_id, variant_id) / "flat_overlay_state.json"


def portfolio_state_csv_path(strategy_id: str = DEFAULT_STRATEGY_ID, variant_id: str = DEFAULT_VARIANT_ID) -> Path:
    return get_portfolio_full_dir(strategy_id, variant_id, layer="live") / "portfolio_state_daily.csv"


def load_state(strategy_id: str = DEFAULT_STRATEGY_ID, variant_id: str = DEFAULT_VARIANT_ID) -> dict:
    path = state_path(strategy_id, variant_id)
    if not path.exists():
        return _default_state()
    with open(path) as f:
        return json.load(f)


def save_state(state: dict, strategy_id: str = DEFAULT_STRATEGY_ID, variant_id: str = DEFAULT_VARIANT_ID) -> None:
    path = state_path(strategy_id, variant_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(state, f, indent=2, default=str)


def mark_reentry_done(
    buy_date: pd.Timestamp,
    *,
    strategy_id: str = DEFAULT_STRATEGY_ID,
    variant_id: str = DEFAULT_VARIANT_ID,
) -> None:
    state = load_state(strategy_id, variant_id)
    state["reentry_done"] = True
    state["reentry_date"] = pd.Timestamp(buy_date).normalize().strftime("%Y-%m-%d")
    save_state(state, strategy_id, variant_id)


def nth_trading_day_after(base_date: pd.Timestamp, n: int) -> pd.Timestamp:
    import pandas_market_calendars as mcal

    normalized = pd.Timestamp(base_date).normalize()
    schedule = mcal.get_calendar(DEFAULT_MARKET_CALENDAR).schedule(
        start_date=normalized + pd.Timedelta(days=1),
        end_date=normalized + pd.Timedelta(days=n * 3),
    )
    sessions = [pd.Timestamp(d).normalize() for d in schedule.index]
    if len(sessions) < n:
        raise ValueError(f"Non abbastanza sedute {DEFAULT_MARKET_CALENDAR} dopo {normalized.date()} per +{n} sedute.")
    return sessions[n - 1]


def get_open_tickers_snapshot(as_of_date: pd.Timestamp) -> list[str]:
    """Ticker con trade vivo (OPEN/PARTIAL_1/PARTIAL_2) nel trade_state della data indicata."""
    path = trade_state_path_for_date(as_of_date)
    if not path.exists():
        return []
    df = pd.read_csv(path, keep_default_na=False)
    df = normalize_trade_state_df(df)
    if df.empty:
        return []
    live = df.loc[df["trade_status"].isin(LIVE_STATUSES)]
    return sorted(live["ticker"].astype(str).str.upper().unique().tolist())


def _latest_signal_row_before(buy_date: pd.Timestamp, strategy_id: str, variant_id: str) -> pd.Series | None:
    """Ultima riga del segnale vol_delta_10d disponibile PRIMA della BD indicata.

    La BD corrente non ha ancora un suo portfolio_state (viene costruito dopo),
    quindi il segnale che decide l'azione di oggi e' sempre quello dell'ultima
    BD gia' chiusa: nessun look-ahead.
    """
    path = portfolio_state_csv_path(strategy_id, variant_id)
    if not path.exists():
        return None
    df = pd.read_csv(path, keep_default_na=False)
    if df.empty:
        return None
    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.normalize()
    df = df.sort_values("date").reset_index(drop=True)
    df = df.loc[df["date"] < pd.Timestamp(buy_date).normalize()]
    if df.empty:
        return None
    sig = compute_flat_out_signal(df)
    return sig.iloc[-1]


def check_and_update_overlay(
    buy_date: pd.Timestamp,
    *,
    strategy_id: str = DEFAULT_STRATEGY_ID,
    variant_id: str = DEFAULT_VARIANT_ID,
) -> dict:
    """Aggiorna e ritorna lo stato dell'overlay forced-flat per la BD indicata.

    Va chiamata prima di costruire il trade_state della BD corrente, cosi' da
    poter decidere se oggi e' il giorno dell'azione di chiusura forzata, se
    siamo in finestra flat/re-entry, oppure se il flusso normale e' inalterato.
    """
    normalized_bd = pd.Timestamp(buy_date).normalize()
    state = load_state(strategy_id, variant_id)

    if state["status"] == OVERLAY_STATUS_ACTIVE_FLAT:
        flat_end = pd.Timestamp(state["flat_end_date"])
        if normalized_bd > flat_end:
            state["status"] = OVERLAY_STATUS_REENTRY
            save_state(state, strategy_id, variant_id)

    if state["status"] == OVERLAY_STATUS_REENTRY:
        ster_end = pd.Timestamp(state["sterilization_end_date"])
        if normalized_bd > ster_end:
            state = _default_state()
            save_state(state, strategy_id, variant_id)

    if state["status"] in (OVERLAY_STATUS_ACTIVE_FLAT, OVERLAY_STATUS_REENTRY):
        return state

    last_row = _latest_signal_row_before(normalized_bd, strategy_id, variant_id)
    if last_row is None or not bool(last_row.get("flat_out_triggered", False)):
        return state

    trigger_date = pd.Timestamp(last_row["date"]).normalize()
    snapshot = get_open_tickers_snapshot(trigger_date)
    state = {
        "status": OVERLAY_STATUS_ACTIVE_FLAT,
        "trigger_date": trigger_date.strftime("%Y-%m-%d"),
        "action_date": normalized_bd.strftime("%Y-%m-%d"),
        "flat_end_date": nth_trading_day_after(normalized_bd, FLAT_DAYS).strftime("%Y-%m-%d"),
        "sterilization_end_date": nth_trading_day_after(normalized_bd, STERILIZE_DAYS).strftime("%Y-%m-%d"),
        "snapshot_tickers": snapshot,
        "reentry_done": False,
        "reentry_date": None,
    }
    save_state(state, strategy_id, variant_id)
    return state


def build_reentry_candidates(state: dict, buy_date: pd.Timestamp, *, strategy_id: str = DEFAULT_STRATEGY_ID, variant_id: str = DEFAULT_VARIANT_ID) -> list[str]:
    """Durante REENTRY_WINDOW: ritorna i ticker snapshot da far rientrare oggi, se non gia' fatto.

    Condizioni (entrambe il primo giorno in cui sono vere):
      - vol_delta_10d < VOL_THR_REENTRY (mercato ricalmato)
      - Close del ticker > SMA50 alla BD corrente
    """
    if state.get("reentry_done"):
        return []
    snapshot = list(dict.fromkeys(state.get("snapshot_tickers") or []))
    if not snapshot:
        return []

    normalized_bd = pd.Timestamp(buy_date).normalize()

    last_row = _latest_signal_row_before(normalized_bd, strategy_id, variant_id)
    vol_delta = None
    if last_row is not None:
        val = last_row.get("vol_delta_10d")
        vol_delta = float(val) if pd.notna(val) else None
    if vol_delta is not None and vol_delta >= VOL_THR_REENTRY:
        return []

    candidates: list[str] = []
    for ticker in snapshot:
        try:
            history = load_cached_price_history(ticker)
        except (FileNotFoundError, ValueError):
            continue
        history["Date"] = pd.to_datetime(history["Date"], errors="coerce").dt.normalize()
        row = history.loc[history["Date"] <= normalized_bd]
        if row.empty:
            continue
        last = row.iloc[-1]
        close = pd.to_numeric(last.get("Close"), errors="coerce")
        sma50 = pd.to_numeric(last.get("SMA50"), errors="coerce")
        if pd.isna(close) or pd.isna(sma50):
            continue
        if float(close) > float(sma50):
            candidates.append(ticker)
    return candidates


def describe_reentry_status(
    state: dict,
    buy_date: pd.Timestamp,
    *,
    strategy_id: str = DEFAULT_STRATEGY_ID,
    variant_id: str = DEFAULT_VARIANT_ID,
) -> dict:
    """Quadro dettagliato per la UI: vol_delta corrente e stato SMA50 per ogni ticker snapshot.

    A differenza di build_reentry_candidates, non applica il flag reentry_done: mostra
    sempre lo stato corrente di ogni condizione, utile per un pannello di monitoraggio.
    """
    normalized_bd = pd.Timestamp(buy_date).normalize()
    snapshot = list(dict.fromkeys(state.get("snapshot_tickers") or []))

    last_row = _latest_signal_row_before(normalized_bd, strategy_id, variant_id)
    vol_delta = None
    if last_row is not None:
        val = last_row.get("vol_delta_10d")
        vol_delta = float(val) if pd.notna(val) else None
    vol_ok = vol_delta is not None and vol_delta < VOL_THR_REENTRY

    tickers: list[dict] = []
    for ticker in snapshot:
        close = None
        sma50 = None
        above_sma50 = False
        try:
            history = load_cached_price_history(ticker)
            history["Date"] = pd.to_datetime(history["Date"], errors="coerce").dt.normalize()
            row = history.loc[history["Date"] <= normalized_bd]
            if not row.empty:
                last = row.iloc[-1]
                close_val = pd.to_numeric(last.get("Close"), errors="coerce")
                sma50_val = pd.to_numeric(last.get("SMA50"), errors="coerce")
                if pd.notna(close_val):
                    close = float(close_val)
                if pd.notna(sma50_val):
                    sma50 = float(sma50_val)
                if close is not None and sma50 is not None:
                    above_sma50 = close > sma50
        except (FileNotFoundError, ValueError):
            pass
        tickers.append({"ticker": ticker, "close": close, "sma50": sma50, "sopra_sma50": above_sma50})

    return {
        "vol_delta_10d": vol_delta,
        "vol_ok": vol_ok,
        "vol_threshold": VOL_THR_REENTRY,
        "tickers": tickers,
    }
