"""Ricalcola i costi di transazione su tutto lo storico del portfolio live.

Da lanciare:
- una volta, per valorizzare i costi sulle azioni scritte prima che esistessero
  (ricava il price mancante da trade_state e realized_r_delta)
- ogni volta che si corregge a posteriori config/broker_costs.py

Tocca solo le colonne costi/nette di actions, positions e state, piu'
drawdown_mtm_r ricalcolato dal picco storico: le altre colonne lorde e il
trade_state restano invariati.

    venv/bin/python scripts/recompute_costs.py            # dry-run, solo riepilogo
    venv/bin/python scripts/recompute_costs.py --write    # salva full + yearly
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from core.portfolio.costs import (  # noqa: E402
    actions_missing_price,
    add_position_costs,
    add_state_costs,
    apply_action_costs,
)
from core.portfolio.drawdown import drawdown_from_peak  # noqa: E402
from core.portfolio.paths import get_portfolio_full_dir  # noqa: E402
from core.portfolio.schema import (  # noqa: E402
    PORTFOLIO_ACTIONS_DAILY_COLUMNS,
    PORTFOLIO_POSITIONS_DAILY_COLUMNS,
    PORTFOLIO_STATE_DAILY_COLUMNS,
)


def load_step3_module():
    spec = importlib.util.spec_from_file_location("build_portfolio_day", PROJECT_ROOT / "3_build_portfolio_day.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def entry_price_by_position(step3, buy_dates: list[pd.Timestamp], strategy_id: str, variant_id: str) -> dict[str, float]:
    """entry_price per position_id, letto dal trade_state della BD di ingresso."""
    prices: dict[str, float] = {}
    for buy_date in sorted(set(buy_dates)):
        try:
            trade_state = step3.load_trade_state_for_bd(buy_date)
        except FileNotFoundError:
            print(f"  trade_state mancante per BD {buy_date.date()}", flush=True)
            continue
        entry_seq_by_trade = step3.build_position_indexes(trade_state)
        entered = trade_state.loc[trade_state["bd"].notna()]
        entered = entered.loc[pd.to_datetime(entered["bd"]).dt.normalize().eq(buy_date)]
        for _, row in entered.iterrows():
            entry_seq = entry_seq_by_trade.get(str(row["trade_id"]), 1)
            position_id = step3.position_id_for_row(row, strategy_id=strategy_id, variant_id=variant_id, entry_seq=entry_seq)
            prices[position_id] = float(row["entry_price"])
    return prices


def fill_missing_prices(step3, actions: pd.DataFrame, risk_amount: float, strategy_id: str, variant_id: str) -> pd.DataFrame:
    result = actions.copy()
    price = pd.to_numeric(result["price"], errors="coerce")
    missing = price.isna()
    if not missing.any():
        return result

    buy_dates = pd.to_datetime(result.loc[missing, "bd"], errors="coerce").dt.normalize().dropna().tolist()
    entry_prices = entry_price_by_position(step3, buy_dates, strategy_id, variant_id)
    entry = result["position_id"].astype(str).map(entry_prices)
    shares = pd.to_numeric(result["shares_delta"], errors="coerce").abs()
    realized_delta = pd.to_numeric(result["realized_r_delta"], errors="coerce").fillna(0.0)
    is_buy = result["action_type"].astype(str).str.upper().eq("BUY")

    sell_price = entry + realized_delta * risk_amount / shares.where(shares > 0)
    derived = entry.where(is_buy, sell_price)
    result.loc[missing, "price"] = derived.loc[missing].round(4)

    unresolved = pd.to_numeric(result["price"], errors="coerce").isna()
    if unresolved.any():
        print(f"  {int(unresolved.sum())} azioni senza price ricavabile:", flush=True)
        print(result.loc[unresolved, ["action_date", "position_id", "action_type"]].to_string(index=False), flush=True)
    return result


def print_summary(actions: pd.DataFrame, state: pd.DataFrame) -> None:
    costs = actions.copy()
    costs["month"] = pd.to_datetime(costs["action_date"], errors="coerce").dt.strftime("%Y-%m")
    costs["cost_cash"] = pd.to_numeric(costs["cost_cash"], errors="coerce")
    costs["cost_r"] = pd.to_numeric(costs["cost_r"], errors="coerce")
    monthly = costs.groupby("month").agg(ordini=("cost_r", "size"), costi_usd=("cost_cash", "sum"), costi_r=("cost_r", "sum"))
    print("\nCosti per mese:")
    print(monthly.round(2).to_string())

    latest = state.assign(_date=pd.to_datetime(state["date"], errors="coerce")).sort_values("_date").iloc[-1]
    print(f"\nUltima BD {latest['date']}:")
    for label, gross, net in [
        ("Realized R", "realized_r_cum", "realized_r_cum_net"),
        ("Equity MTM R", "equity_mtm_r", "equity_mtm_r_net"),
    ]:
        print(f"  {label:<13} lordo {float(latest[gross]):>9.2f}   netto {float(latest[net]):>9.2f}")
    print(f"  Costi cum R   {float(latest['costs_r_cum']):>9.2f}")
    print(f"  Max DD        lordo {pd.to_numeric(state['drawdown_mtm_r'], errors='coerce').min():>9.2f}   netto {pd.to_numeric(state['drawdown_mtm_r_net'], errors='coerce').min():>9.2f}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Ricalcola i costi di transazione sullo storico portfolio live.")
    parser.add_argument("--write", action="store_true", help="Salva i file (default: solo dry-run).")
    parser.add_argument("--strategy-id", default="MLL_PB")
    parser.add_argument("--variant-id", default="base")
    parser.add_argument("--layer", default="live", choices=["live", "frozen"])
    args = parser.parse_args()

    step3 = load_step3_module()
    risk_amount = step3.DEFAULT_BASE_RISK_AMOUNT
    full_dir = get_portfolio_full_dir(args.strategy_id, args.variant_id, layer=args.layer)
    actions = step3.load_existing_output(full_dir / "portfolio_actions_daily.csv", PORTFOLIO_ACTIONS_DAILY_COLUMNS)
    positions = step3.load_existing_output(full_dir / "portfolio_positions_daily.csv", PORTFOLIO_POSITIONS_DAILY_COLUMNS)
    state = step3.load_existing_output(full_dir / "portfolio_state_daily.csv", PORTFOLIO_STATE_DAILY_COLUMNS)

    print(f"Azioni: {len(actions)}, senza price: {actions_missing_price(actions)}", flush=True)
    actions = fill_missing_prices(step3, actions, risk_amount, args.strategy_id, args.variant_id)
    actions = apply_action_costs(actions, risk_amount)
    positions = add_position_costs(positions, actions)
    state["drawdown_mtm_r"] = drawdown_from_peak(state, "equity_mtm_r")
    state = add_state_costs(state, actions)
    print_summary(actions, state)

    if not args.write:
        print("\nDry-run: nessun file scritto. Rilancia con --write per salvare.")
        return
    paths = step3.save_outputs(
        positions_all=positions,
        actions_all=actions,
        state_all=state,
        strategy_id=args.strategy_id,
        variant_id=args.variant_id,
        layer=args.layer,
    )
    print(f"\nScritti {len(paths)} file.")


if __name__ == "__main__":
    main()
