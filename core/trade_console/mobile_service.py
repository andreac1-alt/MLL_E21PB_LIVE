from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

from core.market.etf_context_filter import (
    MIN_CONTEXT_SCORE,
    MIN_REFERENCE_ETF_PERCENTILE,
    compute_context_score,
)
from core.screening.second_screen import (
    SecondScreenConfig,
    analyze_ticker as analyze_second_screen_ticker,
    load_cached_price_history as load_second_screen_price_history,
)
from core.market.semaforo import compute_blue_on_for_date, compute_market_street_light_for_date, load_daily_history_from_cache
from tools.strategy_EMA21_SMA50 import run_trade_for_ticker
from tools.strategy_EMA21_SMA50 import (
    FIRST_TARGET_R_MULTIPLE,
    calculate_quantity,
    load_cached_price_history as load_strategy_price_history,
    resolve_stop_loss,
)


SECOND_SCREEN_PATTERN = re.compile(r"second_screen_passed_(\d{8})\.csv$")
ETF_SCORE_PASS_MULTIPLIER = 1.25
ETF_SCORE_FAIL_MULTIPLIER = 0.50
DEFAULT_RISK_AMOUNT = 25.0
BASE_DIR = Path(__file__).resolve().parents[2]
SCREENING_DAY_DIR = BASE_DIR / "output" / "screening_day"
BREADTH_HISTORY_PATH = BASE_DIR / "output" / "breadth" / "history" / "universe_breadth_daily.csv"
SLOPE_THRESHOLD = 0.45
SLOPE_ADD = 0.25
MOMENTUM_ADD = 0.25
BREADTH_P20_ADD = 0.25
BREADTH_P10_ADD = 0.50
ETF_PASS_MULTIPLIER = 1.25
ETF_FAIL_MULTIPLIER = 0.50
MOM5D_BOOTSTRAP_MIN = 4


@dataclass
class SecondScreenArchive:
    screen_date: pd.Timestamp
    path: Path
    rows: pd.DataFrame


def parse_second_screen_date(path: Path) -> pd.Timestamp | None:
    match = SECOND_SCREEN_PATTERN.search(path.name)
    if not match:
        return None
    return pd.Timestamp(match.group(1)).normalize()


def screening_day_dir(screen_date: pd.Timestamp) -> Path:
    target_ts = pd.Timestamp(screen_date).normalize()
    return (
        SCREENING_DAY_DIR
        / target_ts.strftime("%Y")
        / target_ts.strftime("%m")
        / target_ts.strftime("%Y%m%d")
    )


def resolve_second_screen_passed_path(screen_date: pd.Timestamp) -> Path:
    target_ts = pd.Timestamp(screen_date).normalize()
    filename = f"second_screen_passed_{target_ts.strftime('%Y%m%d')}.csv"
    day_dir = screening_day_dir(target_ts)
    direct_path = day_dir / filename
    if direct_path.exists():
        return direct_path
    candidates = sorted(day_dir.glob(f"*/{filename}"))
    if candidates:
        return candidates[-1]
    return direct_path


def find_latest_second_screen_passed() -> Path | None:
    candidates: list[tuple[pd.Timestamp, float, Path]] = []
    for path in SCREENING_DAY_DIR.glob("**/second_screen_passed_*.csv"):
        screen_date = parse_second_screen_date(path)
        if screen_date is None:
            continue
        candidates.append((screen_date, path.stat().st_mtime, path))
    if not candidates:
        return None
    return sorted(candidates, key=lambda item: (item[0], item[1]))[-1][2]


def load_second_screen_archive(path: Path | None = None) -> SecondScreenArchive:
    effective_path = path or find_latest_second_screen_passed()
    if effective_path is None:
        raise FileNotFoundError("Nessun second_screen_passed_*.csv trovato in output/screening_day.")
    screen_date = parse_second_screen_date(effective_path)
    if screen_date is None:
        raise ValueError(f"Nome file second screen non riconosciuto: {effective_path}")
    rows = pd.read_csv(effective_path, keep_default_na=False)
    return SecondScreenArchive(screen_date=screen_date, path=effective_path, rows=rows)


def load_second_screen_archive_for_date(screen_date: pd.Timestamp) -> SecondScreenArchive:
    target_ts = pd.Timestamp(screen_date).normalize()
    archive_path = resolve_second_screen_passed_path(target_ts)
    if not archive_path.exists():
        return SecondScreenArchive(screen_date=target_ts, path=archive_path, rows=pd.DataFrame())
    rows = pd.read_csv(archive_path, keep_default_na=False)
    return SecondScreenArchive(screen_date=target_ts, path=archive_path, rows=rows)


def find_second_screen_row_for_date(ticker: str, screen_date: pd.Timestamp) -> pd.Series | None:
    archive = load_second_screen_archive_for_date(screen_date)
    if archive.rows.empty or "ticker" not in archive.rows.columns:
        return None
    ticker_label = str(ticker).strip().upper()
    matches = archive.rows[archive.rows["ticker"].astype(str).str.strip().str.upper() == ticker_label]
    if matches.empty:
        return None
    return matches.iloc[0]


def format_value(value: Any, digits: int = 2, suffix: str = "") -> str:
    if value is None or pd.isna(value):
        return "N/D"
    try:
        return f"{float(value):.{digits}f}{suffix}"
    except Exception:
        return str(value)


def format_bool(value: Any) -> str:
    if value is None or pd.isna(value):
        return "N/D"
    if isinstance(value, str):
        return "OK" if value.strip().lower() in {"true", "1", "yes", "ok"} else "NO"
    return "OK" if bool(value) else "NO"


def load_breadth_row_for_sd(sd: pd.Timestamp) -> dict[str, float | None]:
    empty: dict[str, float | None] = {"above_sma20_pct": None, "p20_threshold": None, "p10_threshold": None}
    if not BREADTH_HISTORY_PATH.exists():
        return empty
    df = pd.read_csv(BREADTH_HISTORY_PATH, keep_default_na=False)
    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.normalize()
    row = df.loc[df["date"] == pd.Timestamp(sd).normalize()]
    if row.empty:
        return empty
    r = row.iloc[-1]
    return {
        "above_sma20_pct": pd.to_numeric(r.get("above_sma20_pct"), errors="coerce"),
        "p20_threshold": pd.to_numeric(r.get("above_sma20_pct_p20"), errors="coerce"),
        "p10_threshold": pd.to_numeric(r.get("above_sma20_pct_p10"), errors="coerce"),
    }


def get_mom5d_info_for_sd(sd: pd.Timestamp) -> tuple[float | None, float | None, bool]:
    from core.portfolio.momentum_signal import load_momentum_signal
    signal_df = load_momentum_signal("MLL_PB", "base", layer="live")
    if signal_df.empty:
        return None, None, False
    sd_ts = pd.Timestamp(sd).normalize()
    valid = signal_df.loc[signal_df["bd"] <= sd_ts]
    if valid.empty:
        return None, None, False
    latest = valid.iloc[-1]
    mom5d_pass = bool(latest.get("prev_momentum_5d_top_half", False)) and not bool(latest.get("bootstrap_neutral", False))
    raw_val = pd.to_numeric(latest.get("prev_momentum_5d_sum"), errors="coerce")
    mom5d_value = float(raw_val) if pd.notna(raw_val) else None
    valid_values = signal_df.loc[
        (signal_df["bd"] <= sd_ts)
        & signal_df["prev_momentum_5d_sum"].notna()
        & ~signal_df["bootstrap_neutral"]
    ]["prev_momentum_5d_sum"]
    mom5d_threshold = float(valid_values.quantile(0.50)) if len(valid_values) >= MOM5D_BOOTSTRAP_MIN else None
    return mom5d_value, mom5d_threshold, mom5d_pass


def compute_multiplier_detail(
    analysis_row: dict,
    screen_ts: pd.Timestamp,
    etf_context: object,
) -> dict[str, object]:
    slope_val = pd.to_numeric(analysis_row.get("ema21_slope_pct_5"), errors="coerce")
    slope_pass = bool(pd.notna(slope_val) and float(slope_val) > SLOPE_THRESHOLD)
    slope_add = SLOPE_ADD if slope_pass else 0.0

    mom5d_value, mom5d_threshold, mom5d_pass = get_mom5d_info_for_sd(screen_ts)
    mom_add = MOMENTUM_ADD if mom5d_pass else 0.0

    breadth = load_breadth_row_for_sd(screen_ts)
    above_sma20 = breadth["above_sma20_pct"]
    p20_thr = breadth["p20_threshold"]
    p10_thr = breadth["p10_threshold"]
    p20_pass = bool(pd.notna(above_sma20) and pd.notna(p20_thr) and float(above_sma20) < float(p20_thr))
    p10_pass = bool(pd.notna(above_sma20) and pd.notna(p10_thr) and float(above_sma20) < float(p10_thr))
    breadth_add = BREADTH_P10_ADD if p10_pass else (BREADTH_P20_ADD if p20_pass else 0.0)

    etf_pass = bool(getattr(etf_context, "allowed", False))
    etf_mult = ETF_PASS_MULTIPLIER if etf_pass else ETF_FAIL_MULTIPLIER

    r_final = round((1.0 + slope_add + mom_add + breadth_add) * etf_mult, 4)

    return {
        "slope_pass": slope_pass,
        "slope_value": float(slope_val) if pd.notna(slope_val) else None,
        "mom5d_pass": mom5d_pass,
        "mom5d_value": mom5d_value,
        "mom5d_threshold": mom5d_threshold,
        "p20_pass": p20_pass,
        "p10_pass": p10_pass,
        "above_sma20_pct": float(above_sma20) if pd.notna(above_sma20) else None,
        "p20_threshold": float(p20_thr) if pd.notna(p20_thr) else None,
        "p10_threshold": float(p10_thr) if pd.notna(p10_thr) else None,
        "etf_pass": etf_pass,
        "r_multiplier_final": r_final,
    }


def get_target_day_price_snapshot(ticker: str, screen_date: pd.Timestamp) -> dict[str, float | None]:
    history = load_second_screen_price_history(ticker, screen_date)
    if history is None or history.empty:
        return {
            "close": None,
            "high": None,
            "low": None,
            "previous_close": None,
            "price_change_pct": None,
            "close_range_position_pct": None,
        }

    screen_ts = pd.Timestamp(screen_date).normalize()
    row = history.loc[screen_ts]
    close = pd.to_numeric(row.get("Close"), errors="coerce")
    high = pd.to_numeric(row.get("High"), errors="coerce")
    low = pd.to_numeric(row.get("Low"), errors="coerce")
    previous_close = None
    price_change_pct = None
    previous_rows = history.loc[pd.to_datetime(history.index) < screen_ts]
    if not previous_rows.empty:
        previous_close_raw = pd.to_numeric(previous_rows.iloc[-1].get("Close"), errors="coerce")
        if pd.notna(previous_close_raw):
            previous_close = float(previous_close_raw)
            if pd.notna(close) and previous_close != 0:
                price_change_pct = ((float(close) - previous_close) / previous_close) * 100.0
    range_position = None
    if pd.notna(close) and pd.notna(high) and pd.notna(low) and float(high) != float(low):
        range_position = ((float(close) - float(low)) / (float(high) - float(low))) * 100.0

    return {
        "close": float(close) if pd.notna(close) else None,
        "high": float(high) if pd.notna(high) else None,
        "low": float(low) if pd.notna(low) else None,
        "previous_close": previous_close,
        "price_change_pct": price_change_pct,
        "close_range_position_pct": range_position,
    }


def get_reference_etf_market_snapshot(screen_date: pd.Timestamp, ticker: str = "SPY") -> dict[str, float | None]:
    history = load_second_screen_price_history(ticker, pd.Timestamp(screen_date).normalize())
    if history is None or history.empty or len(history) < 50:
        return {
            "ticker": ticker,
            "dist_ema21_atr14_multiple": None,
            "dist_sma50_atr14_multiple": None,
        }

    close = pd.to_numeric(history["Close"], errors="coerce")
    high = pd.to_numeric(history["High"], errors="coerce")
    low = pd.to_numeric(history["Low"], errors="coerce")
    ema21 = close.ewm(span=21, adjust=False).mean()
    sma50 = close.rolling(50).mean()
    prev_close = close.shift(1)
    true_range = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr14_abs = true_range.rolling(14, min_periods=14).mean()

    last_close = close.iloc[-1]
    last_ema21 = ema21.iloc[-1]
    last_sma50 = sma50.iloc[-1]
    last_atr14_abs = atr14_abs.iloc[-1]
    if pd.isna(last_close) or pd.isna(last_ema21) or pd.isna(last_sma50) or pd.isna(last_atr14_abs) or last_atr14_abs == 0:
        return {
            "ticker": ticker,
            "dist_ema21_atr14_multiple": None,
            "dist_sma50_atr14_multiple": None,
        }

    return {
        "ticker": ticker,
        "dist_ema21_atr14_multiple": round(float((last_close - last_ema21) / last_atr14_abs), 4),
        "dist_sma50_atr14_multiple": round(float((last_close - last_sma50) / last_atr14_abs), 4),
    }


def compute_next_market_date(screen_date: pd.Timestamp) -> pd.Timestamp:
    import pandas_market_calendars as mcal

    target_ts = pd.Timestamp(screen_date).normalize()
    schedule = mcal.get_calendar("NYSE").schedule(
        start_date=target_ts + pd.Timedelta(days=1),
        end_date=target_ts + pd.Timedelta(days=14),
    )
    sessions = [pd.Timestamp(session_date).normalize() for session_date in schedule.index]
    if not sessions:
        raise FileNotFoundError(f"Nessuna BD trovata dopo SD={target_ts.date()}.")
    return sessions[0]


def compute_previous_market_date(screen_date: pd.Timestamp) -> pd.Timestamp:
    import pandas_market_calendars as mcal

    target_ts = pd.Timestamp(screen_date).normalize()
    schedule = mcal.get_calendar("NYSE").schedule(
        start_date=target_ts - pd.Timedelta(days=14),
        end_date=target_ts - pd.Timedelta(days=1),
    )
    sessions = [pd.Timestamp(session_date).normalize() for session_date in schedule.index]
    if not sessions:
        raise FileNotFoundError(f"Nessuna SD trovata prima di BD={target_ts.date()}.")
    return sessions[-1]


def recompute_second_screen_row(ticker: str, screen_date: pd.Timestamp) -> dict[str, object] | None:
    history = load_second_screen_price_history(ticker, screen_date)
    if history is None or history.empty:
        return None
    semaforo_result = compute_market_street_light_for_date(screen_date, ticker="SPY")
    blue_on, blue_on_weak_count = compute_blue_on_for_date(screen_date)
    return analyze_second_screen_ticker(
        ticker,
        history,
        SecondScreenConfig(),
        requested_screen_date=screen_date,
        effective_screen_date=screen_date,
        semaforo_color=semaforo_result.market_street_light,
        blue_on=blue_on,
        blue_on_weak_count=blue_on_weak_count,
    )


def build_trade_console_payload(
    ticker: str,
    screen_date: pd.Timestamp,
    *,
    second_screen_row: pd.Series | None = None,
) -> dict[str, object]:
    ticker_label = str(ticker).strip().upper()
    screen_ts = pd.Timestamp(screen_date).normalize()
    buy_ts = compute_next_market_date(screen_ts)

    analysis_row: dict[str, object] | None = None
    if second_screen_row is not None and not second_screen_row.empty:
        analysis_row = second_screen_row.to_dict()
    if analysis_row is None:
        analysis_row = recompute_second_screen_row(ticker_label, screen_ts)

    price_snapshot = get_target_day_price_snapshot(ticker_label, screen_ts)
    reference_etf_snapshot = get_reference_etf_market_snapshot(screen_ts, ticker="SPY")

    dist_ema21_atr14_multiple = None
    if analysis_row is not None:
        dist_ema21_atr14_multiple = analysis_row.get("dist_ema21_atr14_multiple")
        if dist_ema21_atr14_multiple is None or pd.isna(dist_ema21_atr14_multiple):
            close_value = analysis_row.get("close")
            atr14_pct = analysis_row.get("atr14_pct")
            dist_ema21_pct = analysis_row.get("dist_ema21_pct")
            if pd.notna(close_value) and pd.notna(atr14_pct) and pd.notna(dist_ema21_pct):
                close_float = float(close_value)
                atr_abs = (float(atr14_pct) / 100.0) * close_float
                ema21_value = close_float / (1.0 + (float(dist_ema21_pct) / 100.0))
                if atr_abs != 0:
                    dist_ema21_atr14_multiple = (close_float - ema21_value) / atr_abs

    etf_context = compute_context_score(ticker_label, screen_date=screen_ts)
    multiplier_detail = compute_multiplier_detail(analysis_row or {}, screen_ts, etf_context)
    adjusted_risk = DEFAULT_RISK_AMOUNT * float(multiplier_detail["r_multiplier_final"])

    trade_result = None
    trade_error = ""
    try:
        trade_result = run_trade_for_ticker(ticker_label, buy_ts, DEFAULT_RISK_AMOUNT, "system")
    except Exception as exc:  # noqa: BLE001
        trade_error = str(exc)

    try:
        estimated_trade = build_estimated_trade_payload(ticker_label, screen_ts, price_snapshot, risk_amount=adjusted_risk)
    except Exception:
        estimated_trade = None

    return {
        "ticker": ticker_label,
        "screen_date": screen_ts,
        "bd": buy_ts,
        "etf_context": etf_context,
        "analysis_row": analysis_row or {},
        "price_snapshot": price_snapshot,
        "reference_etf_snapshot": reference_etf_snapshot,
        "dist_ema21_atr14_multiple": dist_ema21_atr14_multiple,
        "trade_result": trade_result,
        "trade_error": trade_error,
        "estimated_trade": estimated_trade,
        "multiplier_detail": multiplier_detail,
    }


def build_estimated_trade_payload(
    ticker: str,
    screen_date: pd.Timestamp,
    price_snapshot: dict[str, float | None],
    risk_amount: float = DEFAULT_RISK_AMOUNT,
) -> dict[str, object] | None:
    entry_proxy = price_snapshot.get("close")
    if entry_proxy is None or pd.isna(entry_proxy):
        return None

    history = load_strategy_price_history(ticker)
    screen_ts = pd.Timestamp(screen_date).normalize()
    if screen_ts not in set(pd.to_datetime(history["Date"], errors="coerce").dt.normalize()):
        return None

    stop_loss, stop_loss_reason = resolve_stop_loss(
        history=history,
        requested_buy_date=screen_ts,
        stop_loss_mode="system",
        custom_stop_loss=None,
    )
    quantity = calculate_quantity(float(entry_proxy), float(stop_loss), risk_amount)
    risk_per_share = float(entry_proxy) - float(stop_loss)
    target_2r = float(entry_proxy) + (risk_per_share * FIRST_TARGET_R_MULTIPLE)
    return {
        "entry_proxy": float(entry_proxy),
        "entry_proxy_source": "close_screen_date",
        "stop_loss": float(stop_loss),
        "stop_loss_reason": stop_loss_reason,
        "quantity": int(quantity),
        "risk_amount": float(risk_amount),
        "risk_per_share": risk_per_share,
        "initial_value": float(entry_proxy) * int(quantity),
        "target_2r": target_2r,
    }


def format_trade_console_payload(payload: dict[str, object]) -> str:
    ticker = str(payload["ticker"])
    screen_date = pd.Timestamp(payload["screen_date"]).strftime("%Y-%m-%d")
    buy_date = pd.Timestamp(payload["bd"]).strftime("%Y-%m-%d")
    analysis = payload.get("analysis_row", {})
    price = payload.get("price_snapshot", {})
    trade = payload.get("trade_result")
    trade_error = str(payload.get("trade_error") or "")
    estimated_trade = payload.get("estimated_trade")
    etf_context = payload.get("etf_context")

    lines = [
        ticker,
        f"Close {screen_date}: {format_value(price.get('close'))}",
        f"High {screen_date}: {format_value(price.get('high'))}",
        f"Low {screen_date}: {format_value(price.get('low'))}",
        f"Close Range Position: {format_value(price.get('close_range_position_pct'), 1, '%')}",
        f"EMA21 slope 5d: {format_value(analysis.get('ema21_slope_pct_5'), 4, '%')}",
        f"BD: {buy_date}",
    ]
    mult = payload.get("multiplier_detail")
    if mult is not None:
        def si_no(b: bool) -> str:
            return "SI" if b else "NO"
        slope_str = f"{mult['slope_value']:.4f}%" if mult["slope_value"] is not None else "N/D"
        mom_val_str = f"{mult['mom5d_value']:.2f}" if mult["mom5d_value"] is not None else "N/D"
        mom_thr_str = f"{mult['mom5d_threshold']:.2f}" if mult["mom5d_threshold"] is not None else "N/D"
        above_str = f"{mult['above_sma20_pct']:.1f}%" if mult["above_sma20_pct"] is not None else "N/D"
        p20_str = f"{mult['p20_threshold']:.1f}%" if mult["p20_threshold"] is not None else "N/D"
        p10_str = f"{mult['p10_threshold']:.1f}%" if mult["p10_threshold"] is not None else "N/D"
        lines.extend([
            f"molt E21: {si_no(mult['slope_pass'])} ({slope_str})",
            f"molt MOM5D: {si_no(mult['mom5d_pass'])} ({mom_val_str} | soglia: {mom_thr_str})",
            f"molt %SMA20 p20: {si_no(mult['p20_pass'])} (soglia {p20_str} vs {above_str})",
            f"molt %SMA20 p10: {si_no(mult['p10_pass'])} (soglia {p10_str} vs {above_str})",
            f"molt ETF: {si_no(mult['etf_pass'])}",
            f"molt totale: {format_value(mult['r_multiplier_final'], 4)}",
        ])

    dist = payload.get("dist_ema21_atr14_multiple")
    if dist is not None and not pd.isna(dist):
        entry_type = "Entry at open" if float(dist) > 0 else "U&R"
    else:
        dist_pct = analysis.get("dist_ema21_pct")
        try:
            entry_type = "Entry at open" if float(dist_pct) > 0 else "U&R"
        except (TypeError, ValueError):
            entry_type = "N/D"

    if estimated_trade:
        risk_per_share = estimated_trade.get("risk_per_share")
        if risk_per_share is None:
            risk_per_share = float(estimated_trade.get("entry_proxy", 0.0)) - float(
                estimated_trade.get("stop_loss", 0.0)
            )
        estimated_loss = float(risk_per_share) * int(estimated_trade.get("quantity", 0))
        lines.extend(
            [
                f"Tipo entry: {entry_type}",
                f"Entry stimata (Close screen): {format_value(estimated_trade.get('entry_proxy'))}",
                f"SL sistema stimato: {format_value(estimated_trade.get('stop_loss'))}",
                f"Loss per share stimata: {format_value(risk_per_share)}",
                f"Loss stimata: {format_value(estimated_loss)}",
                f"Target 2R stimato: {format_value(estimated_trade.get('target_2r'))}",
                f"Quantity stimata: {estimated_trade.get('quantity')}",
                f"Initial value stimato: {format_value(estimated_trade.get('initial_value'))}",
            ]
        )
    else:
        lines.append(f"Trade: N/D ({trade_error or 'errore non disponibile'})")

    return "\n".join(lines)


def build_latest_second_screen_message() -> str:
    archive = load_second_screen_archive()
    target_label = archive.screen_date.strftime("%Y-%m-%d")
    if archive.rows.empty:
        return f"Second Screen ultimo: {target_label}\nTicker passati: 0"

    sections = [
        f"Ticker passati: {len(archive.rows)}",
    ]

    for _, row in archive.rows.head(10).iterrows():
        ticker = str(row.get("ticker", "")).strip().upper()
        if not ticker:
            continue
        payload = build_trade_console_payload(ticker, archive.screen_date, second_screen_row=row)
        sections.append(format_trade_console_payload(payload))

    return "\n\n".join(sections)


def build_check_message(ticker: str, screen_date: pd.Timestamp | None = None) -> str:
    if screen_date is None:
        archive = load_second_screen_archive()
        screen_date = archive.screen_date
    screen_ts = pd.Timestamp(screen_date).normalize()
    payload = build_trade_console_payload(ticker, screen_ts)
    return format_trade_console_payload(payload)


def build_buy_message(ticker: str, bd: pd.Timestamp) -> str:
    buy_ts = pd.Timestamp(bd).normalize()
    screen_ts = compute_previous_market_date(buy_ts)
    ticker_label = str(ticker).strip().upper()
    second_screen_row = find_second_screen_row_for_date(ticker_label, screen_ts)
    in_second_screen = second_screen_row is not None
    price_snapshot = get_target_day_price_snapshot(ticker_label, screen_ts)
    etf_context = compute_context_score(ticker_label, screen_date=screen_ts)
    etf_allowed = bool(getattr(etf_context, "allowed", False))
    etf_multiplier = ETF_SCORE_PASS_MULTIPLIER if etf_allowed else ETF_SCORE_FAIL_MULTIPLIER
    adjusted_risk_amount = float(DEFAULT_RISK_AMOUNT) * float(etf_multiplier)

    trade_result = run_trade_for_ticker(ticker_label, buy_ts, adjusted_risk_amount, "system")
    entry_type_map = {
        "buy_at_open": "BUY AT OPEN",
        "buy_stop_reclaim_close_d1": "U&R",
    }
    entry_type = entry_type_map.get(trade_result.entry_mode, trade_result.entry_mode)
    total_initial_risk = (float(trade_result.entry_price) - float(trade_result.initial_stop_loss)) * int(
        trade_result.quantity
    )

    return "\n".join(
        [
            ticker_label,
            f"Screen Date: {screen_ts.strftime('%Y-%m-%d')}",
            f"BD: {buy_ts.strftime('%Y-%m-%d')}",
            f"Low SD: {format_value(price_snapshot.get('low'))}",
            f"Close SD: {format_value(price_snapshot.get('close'))}",
            f"MLL1_E21PB_BLUE: {'SI' if in_second_screen else 'NO'}",
            f"Tipo di entry: {entry_type}",
            f"Moltiplicatore: {format_value(etf_multiplier, 2, 'x')}",
            f"R a valle del moltiplicatore: {format_value(adjusted_risk_amount)}",
            f"Quantity: {trade_result.quantity}",
            f"SL iniziale: {format_value(trade_result.initial_stop_loss)}",
            f"Total initial risk: {format_value(total_initial_risk)}",
            f"Target primo partial sell: {format_value(trade_result.target_close_price)}",
        ]
    )


def build_buy_day_message(bd: pd.Timestamp) -> str:
    buy_ts = pd.Timestamp(bd).normalize()
    screen_ts = compute_previous_market_date(buy_ts)
    archive = load_second_screen_archive_for_date(screen_ts)
    if archive.rows.empty:
        return (
            f"BD: {buy_ts.strftime('%Y-%m-%d')}\n"
            f"Screen Date: {screen_ts.strftime('%Y-%m-%d')}\n"
            "Nessun second_screen_passed disponibile per questa screen date."
        )

    sections = [
        f"BD: {buy_ts.strftime('%Y-%m-%d')}",
        f"Screen Date: {screen_ts.strftime('%Y-%m-%d')}",
        f"Ticker passati: {len(archive.rows)}",
    ]
    for _, row in archive.rows.iterrows():
        ticker = str(row.get("ticker", "")).strip().upper()
        if not ticker:
            continue
        try:
            sections.append(build_buy_message(ticker, buy_ts))
        except Exception as exc:  # noqa: BLE001
            sections.append(f"{ticker}\nErrore: {exc}")
    return "\n\n".join(sections)
