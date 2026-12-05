"""Algorithmic execution simulator comparing Market Sweep, TWAP, and VWAP."""

from __future__ import annotations

import copy
import math
import random
from typing import Dict, List

from .book import Order, OrderBook, Side, seed_realistic_book


def _u_shaped_profile(n_slices: int) -> List[float]:
    """Generate realistic U-shaped intraday volume weights (open/close heavier)."""
    if n_slices <= 1:
        return [1.0]
    raw = []
    for i in range(n_slices):
        x = (2.0 * i / (n_slices - 1)) - 1.0  # [-1, 1]
        raw.append(1.0 + 1.4 * (x * x))
    tot = sum(raw)
    return [w / tot for w in raw]


def _replenish_top_levels(book: OrderBook, base_mid: float, tick_size: float, step_idx: int) -> None:
    """Simulate natural market-maker liquidity replenishment between execution slices."""
    for lvl in range(1, 4):
        bid_p = round(base_mid - lvl * tick_size, 4)
        ask_p = round(base_mid + lvl * tick_size, 4)
        book.submit_order(Order(f"mm-b-{step_idx}-{lvl}", "buy", "limit", 55, bid_p))
        book.submit_order(Order(f"mm-s-{step_idx}-{lvl}", "sell", "limit", 55, ask_p))


def _allocate_slices(total_qty: int, weights: List[float]) -> List[int]:
    """Integer slice allocation summing strictly to total_qty."""
    raw = [total_qty * w for w in weights]
    floored = [int(math.floor(x)) for x in raw]
    rem = total_qty - sum(floored)
    remainders = sorted(range(len(weights)), key=lambda i: raw[i] - floored[i], reverse=True)
    for idx in remainders[:rem]:
        floored[idx] += 1
    return floored


def _run_single_algo(
    base_book: OrderBook,
    algo_name: str,
    side: Side,
    slices: List[int],
    arrival_mid: float,
    tick_size: float = 0.05,
) -> Dict:
    book = copy.deepcopy(base_book)
    total_notional = 0.0
    total_filled = 0
    slice_history: List[Dict] = []

    for step_idx, qty in enumerate(slices):
        if qty <= 0:
            continue
        if step_idx > 0:
            _replenish_top_levels(book, arrival_mid, tick_size, step_idx)

        trades = book.submit_order(Order(f"{algo_name}-{step_idx}", side, "market", qty))
        step_filled = sum(t.qty for t in trades)
        step_notional = sum(t.qty * t.price for t in trades)
        total_filled += step_filled
        total_notional += step_notional
        step_vwap = (step_notional / step_filled) if step_filled > 0 else arrival_mid
        slice_history.append({
            "step": step_idx + 1,
            "qty": step_filled,
            "avg_price": round(step_vwap, 4),
        })

    avg_fill = (total_notional / total_filled) if total_filled > 0 else arrival_mid
    # Implementation shortfall in bps (positive = worse than arrival mid)
    if side == "buy":
        slippage_bps = ((avg_fill - arrival_mid) / arrival_mid) * 10000.0
    else:
        slippage_bps = ((arrival_mid - avg_fill) / arrival_mid) * 10000.0

    return {
        "algo": algo_name,
        "filled_qty": total_filled,
        "avg_fill_price": round(avg_fill, 4),
        "arrival_mid": arrival_mid,
        "slippage_bps": round(slippage_bps, 2),
        "slices": slice_history,
    }


def compare_execution_algos(
    total_qty: int = 450,
    side: Side = "buy",
    n_slices: int = 6,
    seed: int = 42,
) -> Dict:
    """Compare Market Sweep vs TWAP vs VWAP on identical initial book liquidity."""
    base_book = seed_realistic_book(mid=100.0, tick_size=0.05, levels=12, seed=seed)
    arrival_mid = base_book.mid_price() or 100.0

    sweep_res = _run_single_algo(base_book, "Market Sweep", side, [total_qty], arrival_mid)
    twap_slices = _allocate_slices(total_qty, [1.0 / n_slices] * n_slices)
    twap_res = _run_single_algo(base_book, "TWAP", side, twap_slices, arrival_mid)
    vwap_slices = _allocate_slices(total_qty, _u_shaped_profile(n_slices))
    vwap_res = _run_single_algo(base_book, "VWAP", side, vwap_slices, arrival_mid)

    return {
        "total_qty": total_qty,
        "side": side,
        "arrival_mid": arrival_mid,
        "results": [sweep_res, twap_res, vwap_res],
    }


def simulate_market_making(
    n_steps: int = 60,
    gamma: float = 0.05,
    half_spread: float = 0.10,
    order_size: int = 10,
    max_inventory: int = 50,
    seed: int = 42,
) -> Dict:
    """Compare Naive Symmetric vs Inventory-Skewed (Avellaneda-Stoikov) Market Making."""
    rng = random.Random(seed)
    mid = 100.0

    # Generate identical market mid-price path and incoming toxic/flow arrivals
    path = []
    for t in range(n_steps):
        # Mild trending regime + noise to expose inventory risk
        drift = 0.04 if (15 <= t <= 35) else -0.02 if (40 <= t <= 55) else 0.0
        mid = max(50.0, round(mid + drift + rng.gauss(0.0, 0.14), 4))
        flow_buy_bias = 0.65 if drift > 0 else 0.35 if drift < 0 else 0.50
        u1 = rng.random()
        u2 = rng.random()
        path.append((mid, flow_buy_bias, u1, u2))

    def _run_mm(skew_gamma: float) -> Dict:
        cash = 0.0
        inv = 0
        fills = 0
        max_abs_inv = 0
        pnl_series = []
        inv_series = []

        for m, bias, u1, u2 in path:
            res_price = m - skew_gamma * inv
            bid = res_price - half_spread
            ask = res_price + half_spread

            # Probability of incoming sell hitting our bid vs incoming buy lifting our ask
            bid_fill_prob = min(0.85, max(0.05, 0.55 - (m - bid) * 1.2 + (1.0 - bias - 0.5) * 0.4))
            ask_fill_prob = min(0.85, max(0.05, 0.55 - (ask - m) * 1.2 + (bias - 0.5) * 0.4))

            if u1 < bid_fill_prob and inv + order_size <= max_inventory:
                inv += order_size
                cash -= order_size * bid
                fills += 1
            if u2 < ask_fill_prob and inv - order_size >= -max_inventory:
                inv -= order_size
                cash += order_size * ask
                fills += 1

            max_abs_inv = max(max_abs_inv, abs(inv))
            mtm_pnl = cash + inv * m
            pnl_series.append(round(mtm_pnl, 2))
            inv_series.append(inv)

        return {
            "final_pnl": round(pnl_series[-1] if pnl_series else 0.0, 2),
            "final_inventory": inv,
            "max_abs_inventory": max_abs_inv,
            "fills": fills,
            "pnl_series": pnl_series,
            "inv_series": inv_series,
        }

    naive = _run_mm(0.0)
    skewed = _run_mm(gamma)
    return {
        "n_steps": n_steps,
        "gamma": gamma,
        "mid_series": [round(p[0], 3) for p in path],
        "naive": naive,
        "skewed": skewed,
    }
