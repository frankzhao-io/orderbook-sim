"""Price-Time Priority (FIFO) Limit Order Book matching engine."""

from __future__ import annotations

import bisect
import random
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Literal, Optional


Side = Literal["buy", "sell"]
OrderType = Literal["limit", "market", "ioc", "fok"]


@dataclass
class Order:
    """Single limit, market, IOC, FOK, or iceberg order in the matching engine."""

    order_id: str
    side: Side
    order_type: OrderType
    qty: int
    price: Optional[float] = None
    timestamp: int = 0
    display_qty: Optional[int] = None
    hidden_qty: int = 0


@dataclass(frozen=True)
class Trade:
    """Executed fill generated when an incoming order crosses the spread."""

    trade_id: str
    buy_order_id: str
    sell_order_id: str
    price: float
    qty: int
    aggressor_side: Side
    timestamp: int


class OrderBook:
    """Deterministic FIFO Price-Time Priority Limit Order Book."""

    def __init__(self) -> None:
        self.bids: Dict[float, Deque[Order]] = {}
        self.asks: Dict[float, Deque[Order]] = {}
        self.bid_prices: List[float] = []  # ascending; best bid is [-1]
        self.ask_prices: List[float] = []  # ascending; best ask is [0]
        self.orders_by_id: Dict[str, Order] = {}
        self.trades: List[Trade] = []
        self._seq: int = 0
        self._trade_seq: int = 0

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def best_bid(self) -> Optional[float]:
        return self.bid_prices[-1] if self.bid_prices else None

    def best_ask(self) -> Optional[float]:
        return self.ask_prices[0] if self.ask_prices else None

    def spread(self) -> Optional[float]:
        bb, ba = self.best_bid(), self.best_ask()
        if bb is None or ba is None:
            return None
        return round(ba - bb, 4)

    def mid_price(self) -> Optional[float]:
        bb, ba = self.best_bid(), self.best_ask()
        if bb is None or ba is None:
            return None
        return round((bb + ba) / 2.0, 4)

    def _add_resting_order(self, order: Order) -> None:
        assert order.price is not None
        p = round(float(order.price), 4)
        order.price = p
        book = self.bids if order.side == "buy" else self.asks
        prices = self.bid_prices if order.side == "buy" else self.ask_prices
        if p not in book:
            book[p] = deque()
            bisect.insort(prices, p)
        book[p].append(order)
        self.orders_by_id[order.order_id] = order

    def _remove_empty_level(self, side: Side, price: float) -> None:
        book = self.bids if side == "buy" else self.asks
        prices = self.bid_prices if side == "buy" else self.ask_prices
        if price in book and not book[price]:
            del book[price]
            idx = bisect.bisect_left(prices, price)
            if idx < len(prices) and prices[idx] == price:
                prices.pop(idx)

    def _available_liquidity(self, side: Side, limit_price: float) -> int:
        """Compute total fillable opposite-side liquidity at or better than limit_price."""
        total = 0
        if side == "buy":
            for p in self.ask_prices:
                if p > limit_price:
                    break
                total += sum(o.qty + o.hidden_qty for o in self.asks[p])
        else:
            for p in reversed(self.bid_prices):
                if p < limit_price:
                    break
                total += sum(o.qty + o.hidden_qty for o in self.bids[p])
        return total

    def submit_order(self, order: Order) -> List[Trade]:
        """Match incoming order against opposite side (FIFO) and handle limit/IOC/FOK/Iceberg."""
        if order.qty <= 0:
            raise ValueError("Order quantity must be positive")
        if order.order_type in ("limit", "ioc", "fok") and (order.price is None or order.price <= 0):
            raise ValueError(f"{order.order_type} order must have a positive price")
        if order.display_qty is not None and order.display_qty <= 0:
            raise ValueError("display_qty must be positive")
        if order.order_id in self.orders_by_id:
            raise ValueError(f"Duplicate order_id: {order.order_id}")

        if order.timestamp == 0:
            order.timestamp = self._next_seq()
        if order.price is not None:
            order.price = round(float(order.price), 4)

        if order.order_type == "fok":
            avail = self._available_liquidity(order.side, order.price)  # type: ignore[arg-type]
            if avail < order.qty:
                return []

        executed: List[Trade] = []
        remaining = order.qty

        def _consume_level(level_q: Deque[Order], best_p: float, side_label: Side) -> None:
            nonlocal remaining
            while remaining > 0 and level_q:
                resting = level_q[0]
                fill_qty = min(remaining, resting.qty)
                remaining -= fill_qty
                resting.qty -= fill_qty
                self._trade_seq += 1
                tr = Trade(
                    trade_id=f"tr-{self._trade_seq}",
                    buy_order_id=order.order_id if side_label == "buy" else resting.order_id,
                    sell_order_id=resting.order_id if side_label == "buy" else order.order_id,
                    price=best_p,
                    qty=fill_qty,
                    aggressor_side=side_label,
                    timestamp=order.timestamp,
                )
                executed.append(tr)
                self.trades.append(tr)
                if resting.qty == 0:
                    level_q.popleft()
                    if resting.hidden_qty > 0 and resting.display_qty is not None:
                        replenish = min(resting.hidden_qty, resting.display_qty)
                        resting.qty = replenish
                        resting.hidden_qty -= replenish
                        resting.timestamp = self._next_seq()
                        level_q.append(resting)  # Re-queue iceberg slice at back of FIFO
                    else:
                        self.orders_by_id.pop(resting.order_id, None)

        if order.side == "buy":
            while remaining > 0 and self.ask_prices:
                best_p = self.ask_prices[0]
                if order.order_type in ("limit", "ioc", "fok") and best_p > order.price:  # type: ignore[operator]
                    break
                _consume_level(self.asks[best_p], best_p, "buy")
                self._remove_empty_level("sell", best_p)
        else:
            while remaining > 0 and self.bid_prices:
                best_p = self.bid_prices[-1]
                if order.order_type in ("limit", "ioc", "fok") and best_p < order.price:  # type: ignore[operator]
                    break
                _consume_level(self.bids[best_p], best_p, "sell")
                self._remove_empty_level("buy", best_p)

        if remaining > 0 and order.order_type == "limit":
            if order.display_qty is not None and remaining > order.display_qty:
                order.qty = order.display_qty
                order.hidden_qty = remaining - order.display_qty
            else:
                order.qty = remaining
            self._add_resting_order(order)

        return executed

    def cancel_order(self, order_id: str) -> bool:
        """Cancel a resting order by ID. Returns True if found and removed."""
        order = self.orders_by_id.pop(order_id, None)
        if order is None or order.price is None:
            return False
        book = self.bids if order.side == "buy" else self.asks
        q = book.get(order.price)
        if q is not None:
            try:
                q.remove(order)
            except ValueError:
                pass
            self._remove_empty_level(order.side, order.price)
        return True

    def l2_depth(self, levels: int = 10) -> Dict[str, List[Dict]]:
        """Return aggregated Level-2 depth for top N bid and ask price levels."""
        bid_lvls = []
        for p in reversed(self.bid_prices[-levels:]):
            q = self.bids[p]
            bid_lvls.append({"price": p, "qty": sum(o.qty for o in q), "orders": len(q)})

        ask_lvls = []
        for p in self.ask_prices[:levels]:
            q = self.asks[p]
            ask_lvls.append({"price": p, "qty": sum(o.qty for o in q), "orders": len(q)})

        return {"bids": bid_lvls, "asks": ask_lvls}

    def order_book_imbalance(self, levels: int = 5) -> Optional[float]:
        """Compute top-N level Order Book Imbalance: (V_bid - V_ask) / (V_bid + V_ask) in [-1, 1]."""
        depth = self.l2_depth(levels=levels)
        bid_vol = sum(lvl["qty"] for lvl in depth["bids"])
        ask_vol = sum(lvl["qty"] for lvl in depth["asks"])
        total = bid_vol + ask_vol
        if total == 0:
            return None
        return round((bid_vol - ask_vol) / total, 4)

    def estimate_market_impact(self, side: str, qty: int) -> Dict:
        """Estimate non-mutating VWAP, price levels swept, and slippage (bps) for a market order."""
        if side not in ("buy", "sell"):
            raise ValueError(f"Unsupported side: {side}")
        if qty <= 0:
            raise ValueError("qty must be positive")

        prices = self.ask_prices if side == "buy" else list(reversed(self.bid_prices))
        book = self.asks if side == "buy" else self.bids

        remaining = qty
        filled = 0
        notional = 0.0
        levels_consumed = 0
        best_price: Optional[float] = None
        worst_price: Optional[float] = None

        for p in prices:
            if remaining <= 0:
                break
            level_qty = sum(o.qty + o.hidden_qty for o in book[p])
            if level_qty <= 0:
                continue
            take = min(remaining, level_qty)
            if best_price is None:
                best_price = p
            worst_price = p
            filled += take
            notional += take * p
            remaining -= take
            levels_consumed += 1

        if filled == 0 or best_price is None:
            return {
                "side": side,
                "requested_qty": qty,
                "fillable_qty": 0,
                "unfilled_qty": qty,
                "best_price": None,
                "worst_price": None,
                "vwap": None,
                "slippage_abs": 0.0,
                "slippage_bps": 0.0,
                "levels_consumed": 0,
                "fully_fillable": False,
            }

        vwap = round(notional / filled, 4)
        slippage_abs = round(abs(vwap - best_price), 4)
        slippage_bps = round((slippage_abs / best_price) * 10000.0, 2) if best_price > 0 else 0.0
        return {
            "side": side,
            "requested_qty": qty,
            "fillable_qty": filled,
            "unfilled_qty": qty - filled,
            "best_price": best_price,
            "worst_price": worst_price,
            "vwap": vwap,
            "slippage_abs": slippage_abs,
            "slippage_bps": slippage_bps,
            "levels_consumed": levels_consumed,
            "fully_fillable": filled == qty,
        }

    def resting_orders(self, limit: int = 30) -> List[Dict]:
        """Return active resting orders for UI inspection and cancellation."""
        out = []
        for oid, o in list(self.orders_by_id.items())[-limit:]:
            out.append({
                "order_id": oid,
                "side": o.side,
                "price": o.price,
                "qty": o.qty,
                "hidden_qty": o.hidden_qty,
                "timestamp": o.timestamp,
            })
        return list(reversed(out))


def seed_realistic_book(
    mid: float = 100.0,
    tick_size: float = 0.05,
    levels: int = 10,
    seed: int = 42,
) -> OrderBook:
    """Create an OrderBook seeded with realistic multi-level bid/ask liquidity."""
    rng = random.Random(seed)
    book = OrderBook()
    idx = 0
    for lvl in range(1, levels + 1):
        bid_p = round(mid - lvl * tick_size, 4)
        ask_p = round(mid + lvl * tick_size, 4)
        for _ in range(rng.randint(1, 3)):
            idx += 1
            book.submit_order(Order(f"seed-b-{idx}", "buy", "limit", rng.randint(25, 90), bid_p))
            idx += 1
            book.submit_order(Order(f"seed-s-{idx}", "sell", "limit", rng.randint(25, 90), ask_p))
    return book
