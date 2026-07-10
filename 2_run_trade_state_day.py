from __future__ import annotations

import argparse

import pandas as pd

from core.risk.forced_flat_overlay import (
    OVERLAY_STATUS_ACTIVE_FLAT,
    OVERLAY_STATUS_REENTRY,
    build_reentry_candidates,
    check_and_update_overlay,
    mark_reentry_done,
)
from core.trade_state import (
    CLOSED_STATUSES,
    LIVE_STATUSES,
    TRADE_STATE_COLUMNS,
    build_new_trade_row,
    build_reentry_trade_row,
    find_screen_dates_for_buy_date,
    force_close_row,
    load_previous_trade_state,
    load_second_screen_passed,
    previous_market_session,
    save_trade_state,
    update_live_trade_row,
)


def build_overlay_skipped_row(
    ticker: str,
    screen_date: pd.Timestamp,
    buy_date: pd.Timestamp,
    overlay_status: str,
) -> dict[str, object]:
    normalized_bd = pd.Timestamp(buy_date).normalize()
    normalized_sd = pd.Timestamp(screen_date).normalize()
    return {
        "trade_id": f"{ticker}_{normalized_sd.strftime('%Y%m%d')}",
        "ticker": ticker,
        "screen_date": normalized_sd,
        "buy_date": normalized_bd,
        "trade_status": "SKIPPED",
        "entry_date": pd.NaT,
        "entry_price": pd.NA,
        "entry_mode": "",
        "stop_loss_mode": "system",
        "initial_stop_loss": pd.NA,
        "current_stop_loss": pd.NA,
        "target_close_price": pd.NA,
        "first_take_profit_done": False,
        "first_take_profit_date": pd.NaT,
        "second_exit_done": False,
        "second_exit_date": pd.NaT,
        "skip_reason": f"forced flat overlay attivo ({overlay_status})",
        "close_reason": "",
        "bars_seen_until": normalized_bd,
        "last_update_date": normalized_bd,
    }


def is_trade_source_allowed(second_row: pd.Series, buy_date: pd.Timestamp) -> bool:
    semaforo_color = str(second_row.get("semaforo_color", "")).strip().upper()
    if semaforo_color != "BLUE":
        return False
    if pd.Timestamp(buy_date).day_name().upper() != "MONDAY":
        return True
    return str(second_row.get("blue_on", "")).strip().lower() in {"true", "1", "yes"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Step 2 live: aggiorna il trade_state alla chiusura di una buy date."
    )
    parser.add_argument("--buy-date", required=True, help="BD in formato YYYY-MM-DD.")
    parser.add_argument(
        "--stop-loss-mode",
        default="system",
        choices=["system"],
        help="Modalita stop iniziale. Per ora il live supporta solo system.",
    )
    return parser


def build_trade_state_for_buy_date(
    buy_date: pd.Timestamp,
    *,
    stop_loss_mode: str = "system",
) -> pd.DataFrame:
    normalized_bd = pd.Timestamp(buy_date).normalize()
    previous_df = load_previous_trade_state(normalized_bd)

    overlay_state = check_and_update_overlay(normalized_bd)
    overlay_status = overlay_state["status"]
    is_action_day = (
        overlay_status == OVERLAY_STATUS_ACTIVE_FLAT
        and overlay_state.get("action_date") == normalized_bd.strftime("%Y-%m-%d")
    )
    entries_blocked = overlay_status in (OVERLAY_STATUS_ACTIVE_FLAT, OVERLAY_STATUS_REENTRY)
    action_suffix = " (ACTION DAY: force close all)" if is_action_day else ""
    print(f"Overlay status: {overlay_status}{action_suffix}", flush=True)

    carried_rows: list[dict[str, object]] = []
    if not previous_df.empty:
        for _, row in previous_df.iterrows():
            status = str(row.get("trade_status", "")).strip().upper()
            if status in CLOSED_STATUSES:
                carried = row.to_dict()
                carried["last_update_date"] = normalized_bd
                carried_rows.append(carried)
            elif is_action_day and status in LIVE_STATUSES:
                carried_rows.append(force_close_row(row, normalized_bd))
            else:
                carried_rows.append(update_live_trade_row(row, normalized_bd))

    existing_ids = {str(row.get("trade_id")) for row in carried_rows}
    new_rows: list[dict[str, object]] = []
    for screen_date in find_screen_dates_for_buy_date(normalized_bd):
        second_df = load_second_screen_passed(screen_date)
        if second_df.empty:
            continue
        for _, second_row in second_df.iterrows():
            if not is_trade_source_allowed(second_row, normalized_bd):
                continue
            ticker = str(second_row.get("ticker", "")).strip().upper()
            if not ticker:
                continue
            trade_id = f"{ticker}_{pd.Timestamp(screen_date).strftime('%Y%m%d')}"
            if trade_id in existing_ids:
                continue
            if entries_blocked:
                new_rows.append(
                    build_overlay_skipped_row(ticker, screen_date, normalized_bd, overlay_status)
                )
                continue
            new_rows.append(
                build_new_trade_row(
                    ticker=ticker,
                    screen_date=screen_date,
                    buy_date=normalized_bd,
                    stop_loss_mode=stop_loss_mode,
                )
            )

    if overlay_status == OVERLAY_STATUS_REENTRY:
        reentry_tickers = build_reentry_candidates(overlay_state, normalized_bd)
        if reentry_tickers:
            reentry_screen_date = previous_market_session(normalized_bd)
            for ticker in reentry_tickers:
                reentry_id = f"{ticker}_{normalized_bd.strftime('%Y%m%d')}_REENTRY"
                if reentry_id in existing_ids:
                    continue
                new_rows.append(build_reentry_trade_row(ticker, reentry_screen_date, normalized_bd))
            mark_reentry_done(normalized_bd)

    if not carried_rows and not new_rows:
        return pd.DataFrame(columns=TRADE_STATE_COLUMNS)
    return pd.DataFrame([*carried_rows, *new_rows]).reindex(columns=TRADE_STATE_COLUMNS)


def main() -> None:
    args = build_parser().parse_args()
    buy_date = pd.Timestamp(args.buy_date).normalize()
    trade_state_df = build_trade_state_for_buy_date(
        buy_date,
        stop_loss_mode=args.stop_loss_mode,
    )
    output_path = save_trade_state(trade_state_df, buy_date)
    print(f"BD: {buy_date.strftime('%Y-%m-%d')}")
    print(f"Trade state rows: {len(trade_state_df)}")
    print(f"Output: {output_path}")


if __name__ == "__main__":
    main()
