"""FastAPI service for Limit Order Book matching and TWAP/VWAP execution simulation."""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .book import Order, seed_realistic_book
from .execution import compare_execution_algos, simulate_market_making


class OrderRequest(BaseModel):
    side: Literal["buy", "sell"]
    order_type: Literal["limit", "market", "ioc", "fok"] = "limit"
    qty: int = Field(..., ge=1, le=5000)
    price: Optional[float] = Field(default=None, gt=0)
    display_qty: Optional[int] = Field(default=None, ge=1, le=5000)


class ExecutionSimRequest(BaseModel):
    total_qty: int = Field(default=450, ge=50, le=3000)
    side: Literal["buy", "sell"] = "buy"
    n_slices: int = Field(default=6, ge=2, le=20)


class MarketMakingRequest(BaseModel):
    n_steps: int = Field(default=60, ge=20, le=200)
    gamma: float = Field(default=0.05, ge=0.0, le=0.25)
    half_spread: float = Field(default=0.10, ge=0.02, le=0.50)


def create_app(seed: int = 42) -> FastAPI:
    """Create and configure the Order Book Simulator FastAPI application."""
    app = FastAPI(title="orderbook-sim", version="0.5.0")
    state = {"book": seed_realistic_book(mid=100.0, tick_size=0.05, levels=10, seed=seed), "oid": 0}
    dashboard_path = Path(__file__).resolve().parents[2] / "dashboard" / "index.html"

    def _book_snapshot() -> dict:
        b = state["book"]
        return {
            "best_bid": b.best_bid(),
            "best_ask": b.best_ask(),
            "spread": b.spread(),
            "mid_price": b.mid_price(),
            "imbalance": b.order_book_imbalance(levels=5),
            "total_trades": len(b.trades),
            "resting_count": len(b.orders_by_id),
            "depth": b.l2_depth(levels=10),
            "resting_orders": b.resting_orders(limit=25),
            "recent_trades": [
                {
                    "trade_id": t.trade_id,
                    "price": t.price,
                    "qty": t.qty,
                    "aggressor_side": t.aggressor_side,
                    "timestamp": t.timestamp,
                }
                for t in reversed(b.trades[-20:])
            ],
        }

    @app.get("/", response_class=HTMLResponse)
    def serve_dashboard() -> str:
        if dashboard_path.exists():
            return dashboard_path.read_text(encoding="utf-8")
        return "<h1>orderbook-sim API</h1>"

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "resting_orders": len(state["book"].orders_by_id)}

    @app.get("/api/book")
    def get_book() -> dict:
        return _book_snapshot()

    @app.get("/api/impact")
    def get_market_impact(
        side: Literal["buy", "sell"] = Query(default="buy"),
        qty: int = Query(default=200, ge=1, le=5000),
    ) -> dict:
        return state["book"].estimate_market_impact(side=side, qty=qty)

    @app.post("/api/order")
    def submit_order(req: OrderRequest) -> dict:
        if req.order_type in ("limit", "ioc", "fok") and req.price is None:
            raise HTTPException(status_code=400, detail=f"{req.order_type} order requires a positive price")
        state["oid"] += 1
        oid = f"usr-{state['oid']}"
        trades = state["book"].submit_order(
            Order(
                order_id=oid,
                side=req.side,
                order_type=req.order_type,
                qty=req.qty,
                price=req.price,
                display_qty=req.display_qty,
            )
        )
        return {
            "order_id": oid,
            "filled_qty": sum(t.qty for t in trades),
            "trades_count": len(trades),
            "book": _book_snapshot(),
        }

    @app.delete("/api/order/{order_id}")
    def cancel_order(order_id: str) -> dict:
        if not state["book"].cancel_order(order_id):
            raise HTTPException(status_code=404, detail=f"Order not found: {order_id}")
        return {"cancelled": order_id, "book": _book_snapshot()}

    @app.post("/api/reset")
    def reset_book() -> dict:
        state["book"] = seed_realistic_book(mid=100.0, tick_size=0.05, levels=10, seed=seed)
        state["oid"] = 0
        return _book_snapshot()

    @app.post("/api/simulate-execution")
    def simulate_execution(req: ExecutionSimRequest) -> dict:
        return compare_execution_algos(total_qty=req.total_qty, side=req.side, n_slices=req.n_slices, seed=seed)

    @app.post("/api/simulate-mm")
    def simulate_mm(req: MarketMakingRequest) -> dict:
        return simulate_market_making(
            n_steps=req.n_steps,
            gamma=req.gamma,
            half_spread=req.half_spread,
            seed=seed,
        )

    return app


app = create_app()
