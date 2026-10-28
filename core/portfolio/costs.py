"""Costi di transazione del portfolio live.

I parametri vivono in config/broker_costs.py (profili con valid_from). Qui solo
il calcolo: ogni BUY/SELL di portfolio_actions_daily paga il proprio costo nel
giorno dell'azione; positions e state ricevono colonne nette affiancate a
quelle lorde, che restano invariate perche' alimentano Flat-Out Signal,
forced-flat overlay e momentum signal.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass

import pandas as pd

from core.portfolio.drawdown import drawdown_from_peak


@dataclass(frozen=True)
class CostProfile:
    name: str
    valid_from: pd.Timestamp
    commission_per_order: float = 0.0
    commission_per_share: float = 0.0
    commission_pct: float = 0.0
    commission_min: float = 0.0
    commission_max: float | None = None
    fx_pct_buy: float = 0.0
    fx_pct_sell: float = 0.0
    sell_fee_pct: float = 0.0


def load_cost_profiles() -> list[CostProfile]:
    module = importlib.reload(importlib.import_module("config.broker_costs"))
    raw_profiles = getattr(module, "COST_PROFILES", [])
    if not raw_profiles:
        raise ValueError("config/broker_costs.py: COST_PROFILES vuoto.")
    profiles = []
    for raw in raw_profiles:
        values = dict(raw)
        values["valid_from"] = pd.Timestamp(values["valid_from"]).normalize()
        profiles.append(CostProfile(**values))
    profiles.sort(key=lambda profile: profile.valid_from)
    dates = [profile.valid_from for profile in profiles]
    if len(set(dates)) != len(dates):
        raise ValueError("config/broker_costs.py: due profili con lo stesso valid_from.")
    return profiles


def profile_for_date(profiles: list[CostProfile], action_date: pd.Timestamp) -> CostProfile | None:
    normalized = pd.Timestamp(action_date).normalize()
    eligible = [profile for profile in profiles if profile.valid_from <= normalized]
    return eligible[-1] if eligible else None


def action_cost_cash(profile: CostProfile, *, side: str, price: float, shares: int) -> float:
    shares = abs(int(shares))
    if shares <= 0:
        return 0.0
    value = abs(float(price)) * shares
    commission = (
        profile.commission_per_order
        + profile.commission_per_share * shares
        + profile.commission_pct * value
    )
    commission = max(commission, profile.commission_min)
    if profile.commission_max is not None:
        commission = min(commission, profile.commission_max)
    if side == "BUY":
        return commission + value * profile.fx_pct_buy
    return commission + value * (profile.fx_pct_sell + profile.sell_fee_pct)


def apply_action_costs(
    actions: pd.DataFrame,
    risk_amount: float,
    profiles: list[CostProfile] | None = None,
) -> pd.DataFrame:
    """Ricalcola trade_value/cost_* su tutte le azioni con price valorizzato."""
    result = actions.copy()
    if result.empty:
        return result
    profiles = profiles if profiles is not None else load_cost_profiles()
    prices = pd.to_numeric(result["price"], errors="coerce")
    shares = pd.to_numeric(result["shares_delta"], errors="coerce").fillna(0).astype(int)
    action_dates = pd.to_datetime(result["action_date"], errors="coerce").dt.normalize()

    trade_value = []
    cost_cash = []
    cost_profile = []
    for price, share_count, action_date, action_type in zip(prices, shares, action_dates, result["action_type"]):
        profile = profile_for_date(profiles, action_date) if pd.notna(action_date) else None
        if pd.isna(price) or profile is None:
            trade_value.append(pd.NA)
            cost_cash.append(pd.NA)
            cost_profile.append("")
            continue
        side = "BUY" if str(action_type).upper() == "BUY" else "SELL"
        trade_value.append(round(abs(price * share_count), 4))
        cost_cash.append(round(action_cost_cash(profile, side=side, price=price, shares=share_count), 4))
        cost_profile.append(profile.name)

    result["trade_value"] = trade_value
    result["cost_cash"] = cost_cash
    result["cost_profile"] = cost_profile
    cost_r = pd.to_numeric(result["cost_cash"], errors="coerce") / risk_amount if risk_amount > 0 else 0.0
    result["cost_r"] = cost_r.round(4)

    order = result.assign(_date=action_dates, _seq=pd.to_numeric(result["action_seq"], errors="coerce"))
    order = order.sort_values(["position_id", "_date", "_seq"], kind="stable")
    cum = pd.to_numeric(order["cost_r"], errors="coerce").fillna(0.0).groupby(order["position_id"]).cumsum()
    result["cost_r_cum_position"] = cum.reindex(result.index).round(4)
    return result


def actions_missing_price(actions: pd.DataFrame) -> int:
    if actions.empty or "price" not in actions.columns:
        return 0
    return int(pd.to_numeric(actions["price"], errors="coerce").isna().sum())


def _cumulative_costs_by_position(actions: pd.DataFrame) -> pd.DataFrame:
    costs = actions[["position_id", "action_date", "cost_r"]].copy()
    costs["action_date"] = pd.to_datetime(costs["action_date"], errors="coerce").dt.normalize()
    costs["cost_r"] = pd.to_numeric(costs["cost_r"], errors="coerce").fillna(0.0)
    costs = costs.groupby(["position_id", "action_date"], as_index=False)["cost_r"].sum()
    costs = costs.sort_values(["position_id", "action_date"])
    costs["costs_r"] = costs.groupby("position_id")["cost_r"].cumsum()
    return costs[["position_id", "action_date", "costs_r"]]


def add_position_costs(positions: pd.DataFrame, actions: pd.DataFrame) -> pd.DataFrame:
    """costs_r = costi cumulati della posizione fino alla data della riga."""
    result = positions.copy()
    if result.empty:
        return result
    result["costs_r"] = 0.0
    if not actions.empty:
        costs = _cumulative_costs_by_position(actions)
        dates = pd.to_datetime(result["date"], errors="coerce").dt.normalize()
        left = pd.DataFrame({"_idx": result.index, "position_id": result["position_id"].astype(str), "date": dates})
        left = left.dropna(subset=["date"]).sort_values("date")
        costs["position_id"] = costs["position_id"].astype(str)
        merged = pd.merge_asof(
            left,
            costs.sort_values("action_date"),
            left_on="date",
            right_on="action_date",
            by="position_id",
            direction="backward",
        )
        result.loc[merged["_idx"], "costs_r"] = merged["costs_r"].fillna(0.0).to_numpy()
    total = pd.to_numeric(result["total_mtm_r"], errors="coerce")
    result["costs_r"] = result["costs_r"].astype(float).round(4)
    result["total_mtm_r_net"] = (total - result["costs_r"]).round(4)
    return result


def add_state_costs(state: pd.DataFrame, actions: pd.DataFrame) -> pd.DataFrame:
    """Colonne nette dello state: costi cumulati, realized/equity netti, drawdown netto da picco."""
    result = state.copy()
    if result.empty:
        return result
    dates = pd.to_datetime(result["date"], errors="coerce").dt.normalize()
    daily_costs = pd.Series(dtype=float)
    if not actions.empty:
        costs = actions[["action_date", "cost_r"]].copy()
        costs["action_date"] = pd.to_datetime(costs["action_date"], errors="coerce").dt.normalize()
        costs["cost_r"] = pd.to_numeric(costs["cost_r"], errors="coerce").fillna(0.0)
        daily_costs = costs.groupby("action_date")["cost_r"].sum().sort_index().cumsum()

    if daily_costs.empty:
        costs_cum = pd.Series(0.0, index=result.index)
    else:
        lookup = daily_costs.reindex(daily_costs.index.union(dates.dropna().unique())).ffill().fillna(0.0)
        costs_cum = dates.map(lookup).fillna(0.0)

    realized = pd.to_numeric(result["realized_r_cum"], errors="coerce")
    equity = pd.to_numeric(result["equity_mtm_r"], errors="coerce")
    result["costs_r_cum"] = costs_cum.round(4)
    result["realized_r_cum_net"] = (realized - costs_cum).round(4)
    result["equity_mtm_r_net"] = (equity - costs_cum).round(4)
    result["drawdown_mtm_r_net"] = drawdown_from_peak(result, "equity_mtm_r_net")
    return result
