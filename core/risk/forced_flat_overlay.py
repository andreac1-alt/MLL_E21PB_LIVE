from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from core.portfolio.paths import get_portfolio_full_dir
from core.risk.flat_out_signal import compute_flat_out_signal
from core.trade_state import (
    LIVE_STATUSES,
    normalize_trade_state_df,
    previous_market_session,
    trade_state_path_for_date,
)
from tools.strategy_EMA21_SMA50 import load_cached_price_history

DEFAULT_STRATEGY_ID = "MLL_PB"
DEFAULT_VARIANT_ID = "base"
DEFAULT_MARKET_CALENDAR = "NYSE"

# Parametri identici alla logica FROZEN (experiments/forced_flat), adattati alla cadenza live.
FLAT_DAYS = 20
STERILIZE_DAYS = 40
VIX_TICKER = "^VIX"
VIX_ABS_THRESHOLD = 20.0
VIX_SMA_WINDOW = 21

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


def _vix_market_calm(as_of_date: pd.Timestamp) -> tuple[bool | None, dict]:
    """Mercato calmo se VIX < soglia assoluta E VIX < propria SMA21. None se dati insufficienti.

    Sostituisce il vecchio check su vol_delta_10d del portfolio: durante la finestra di
    re-entry il portfolio ha 0 posizioni aperte, quindi quel segnale restava congelato a
    ~0 (condizione sempre banalmente vera, non un vero indicatore di calma di mercato).
    Logica e soglie validate in MLL1_E21PB_FROZEN
    (experiments/forced_flat/reentry_regime_filter_20260708/), gia' in uso in
    scripts/frozenportfolio_forced_flat_reentry.py.
    """
    try:
        history = load_cached_price_history(VIX_TICKER)
    except (FileNotFoundError, ValueError):
        return None, {}
    history = history.copy()
    history["Date"] = pd.to_datetime(history["Date"], errors="coerce").dt.normalize()
    history = history.loc[history["Date"] <= pd.Timestamp(as_of_date).normalize()]
    if len(history) < VIX_SMA_WINDOW:
        return None, {}
    sma21 = history["Close"].rolling(VIX_SMA_WINDOW).mean()
    vix_last = float(history["Close"].iloc[-1])
    sma21_last = float(sma21.iloc[-1])
    if pd.isna(sma21_last):
        return None, {}
    calm = vix_last < VIX_ABS_THRESHOLD and vix_last < sma21_last
    return calm, {"vix_close": vix_last, "vix_sma21": sma21_last}


def build_reentry_candidates(state: dict, buy_date: pd.Timestamp) -> list[str]:
    """Durante REENTRY_WINDOW: ritorna i ticker snapshot candidati al re-entry sulla BD indicata.

    Condizioni (entrambe il primo giorno in cui sono vere), valutate sulla SD —
    la seduta precedente la cui BD canonica e' la BD indicata — cosi' che il piano
    sia gia' noto la sera di SD, come per uno screening normale, invece di richiedere
    il Close della BD stessa (non ancora noto al momento della decisione):
      - mercato calmo: VIX < soglia assoluta e VIX < propria SMA21
      - Close del ticker > SMA50
    L'entry effettiva (a cura di build_reentry_trade_row) applica poi la stessa
    policy E21 buffer/reclaim dei trade normali, quindi puo' comunque risultare
    SKIPPED per un singolo ticker anche se qui e' risultato candidato.
    """
    if state.get("reentry_done"):
        return []
    snapshot = list(dict.fromkeys(state.get("snapshot_tickers") or []))
    if not snapshot:
        return []

    normalized_bd = pd.Timestamp(buy_date).normalize()
    screen_date = previous_market_session(normalized_bd)

    calm, _ = _vix_market_calm(screen_date)
    if not calm:
        return []

    candidates: list[str] = []
    for ticker in snapshot:
        try:
            history = load_cached_price_history(ticker)
        except (FileNotFoundError, ValueError):
            continue
        history["Date"] = pd.to_datetime(history["Date"], errors="coerce").dt.normalize()
        row = history.loc[history["Date"] <= screen_date]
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
) -> dict:
    """Quadro dettagliato per la UI: stato VIX e SMA50 per ogni ticker snapshot.

    Valuta le condizioni sulla SD (seduta precedente la BD indicata), come
    build_reentry_candidates — vedi li' per il perche'.

    A differenza di build_reentry_candidates, non applica il flag reentry_done: mostra
    sempre lo stato corrente di ogni condizione, utile per un pannello di monitoraggio.
    """
    normalized_bd = pd.Timestamp(buy_date).normalize()
    screen_date = previous_market_session(normalized_bd)
    snapshot = list(dict.fromkeys(state.get("snapshot_tickers") or []))

    calm, vix_info = _vix_market_calm(screen_date)

    tickers: list[dict] = []
    for ticker in snapshot:
        close = None
        sma50 = None
        above_sma50 = False
        try:
            history = load_cached_price_history(ticker)
            history["Date"] = pd.to_datetime(history["Date"], errors="coerce").dt.normalize()
            row = history.loc[history["Date"] <= screen_date]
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
        "screen_date": screen_date.strftime("%Y-%m-%d"),
        "vix_close": vix_info.get("vix_close"),
        "vix_sma21": vix_info.get("vix_sma21"),
        "vix_threshold": VIX_ABS_THRESHOLD,
        "market_calm": bool(calm),
        "tickers": tickers,
    }
