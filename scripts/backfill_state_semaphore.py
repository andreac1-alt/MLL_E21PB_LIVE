"""Compila lo storico del semaforo di mercato in portfolio_state_daily.csv.

Per ogni riga (date = BD) valorizza semaphore_color, blue_on, blue_on_weak_count e
semaphore_sd con il semaforo della SD concatenata (seduta NYSE precedente alla BD),
calcolato con le stesse funzioni dello screening e dello step 3.

Tocca solo queste quattro colonne: le altre colonne dello state, positions,
actions e trade_state restano invariati.

    venv/bin/python scripts/backfill_state_semaphore.py            # dry-run, solo riepilogo
    venv/bin/python scripts/backfill_state_semaphore.py --write    # salva full + yearly
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from core.market.semaforo import (  # noqa: E402
    DEFAULT_TICKER,
    compute_blue_on_for_date,
    compute_market_street_light_for_date,
    load_daily_history_from_cache,
)
from core.portfolio.paths import get_portfolio_full_dir, get_portfolio_yearly_dir  # noqa: E402
from core.portfolio.schema import PORTFOLIO_STATE_DAILY_COLUMNS  # noqa: E402
from core.trade_state import previous_market_session  # noqa: E402


def load_step3_module():
    spec = importlib.util.spec_from_file_location("build_portfolio_day", PROJECT_ROOT / "3_build_portfolio_day.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--strategy-id", default="MLL_PB")
    parser.add_argument("--variant-id", default="base")
    parser.add_argument("--layer", default="live", choices=["live", "frozen"])
    parser.add_argument("--write", action="store_true", help="Salva i file (default: dry-run).")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    step3 = load_step3_module()
    full_dir = get_portfolio_full_dir(args.strategy_id, args.variant_id, layer=args.layer)
    state = step3.load_existing_output(full_dir / "portfolio_state_daily.csv", PORTFOLIO_STATE_DAILY_COLUMNS)
    if state.empty:
        print("Nessuno state da aggiornare.")
        return

    history = load_daily_history_from_cache(DEFAULT_TICKER)
    for idx, row in state.iterrows():
        buy_date = pd.Timestamp(row["date"]).normalize()
        screen_date = previous_market_session(buy_date)
        color = compute_market_street_light_for_date(screen_date, daily_df=history).market_street_light
        blue_on, weak_count = compute_blue_on_for_date(screen_date, daily_df=history)
        state.at[idx, "semaphore_color"] = str(color).strip().upper()
        state.at[idx, "blue_on"] = bool(blue_on)
        state.at[idx, "blue_on_weak_count"] = int(weak_count)
        state.at[idx, "semaphore_sd"] = screen_date.strftime("%Y-%m-%d")

    print(f"Righe state: {len(state)} ({state['date'].min()} -> {state['date'].max()})")
    print(state["semaphore_color"].value_counts().to_string())
    print(f"blue_on True: {int(state['blue_on'].astype(bool).sum())}")
    print(state[["date", "semaphore_sd", "semaphore_color", "blue_on", "blue_on_weak_count"]].tail(5).to_string(index=False))

    if not args.write:
        print("Dry-run: nessun file scritto (usa --write).")
        return

    state = state.sort_values("date")
    full_path = full_dir / "portfolio_state_daily.csv"
    state.to_csv(full_path, index=False)
    print(f"Scritto {full_path}")
    years = pd.to_datetime(state["date"], errors="coerce").dt.year
    for year, group in state.groupby(years):
        year_dir = get_portfolio_yearly_dir(int(year), args.strategy_id, args.variant_id, layer=args.layer)
        year_dir.mkdir(parents=True, exist_ok=True)
        year_path = year_dir / "portfolio_state_daily.csv"
        group.to_csv(year_path, index=False)
        print(f"Scritto {year_path}")


if __name__ == "__main__":
    main()
