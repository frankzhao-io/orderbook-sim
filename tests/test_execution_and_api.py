from fastapi.testclient import TestClient

from orderbook_sim.api import create_app
from orderbook_sim.execution import compare_execution_algos, simulate_market_making


def test_execution_algos_conservation_and_slippage_order():
    res = compare_execution_algos(total_qty=450, side="buy", n_slices=6, seed=42)
    algos = {r["algo"]: r for r in res["results"]}

    assert algos["Market Sweep"]["filled_qty"] == 450
    assert algos["TWAP"]["filled_qty"] == 450
    assert algos["VWAP"]["filled_qty"] == 450
    # Slicing with natural liquidity replenishment beats sweeping deep into the book
    assert algos["Market Sweep"]["slippage_bps"] > algos["TWAP"]["slippage_bps"]
    assert algos["Market Sweep"]["slippage_bps"] > algos["VWAP"]["slippage_bps"]


def test_api_order_cancel_and_simulation():
    app = create_app(seed=42)
    client = TestClient(app)

    assert client.get("/health").status_code == 200
    snap = client.get("/api/book").json()
    assert snap["best_bid"] < snap["best_ask"]
    assert -1.0 <= snap["imbalance"] <= 1.0

    placed = client.post("/api/order", json={"side": "buy", "order_type": "limit", "qty": 30, "price": 99.0})
    assert placed.status_code == 200
    oid = placed.json()["order_id"]

    cancelled = client.delete(f"/api/order/{oid}")
    assert cancelled.status_code == 200
    assert cancelled.json()["cancelled"] == oid

    missing = client.delete("/api/order/nonexistent")
    assert missing.status_code == 404

    sim = client.post("/api/simulate-execution", json={"total_qty": 300, "side": "sell", "n_slices": 5})
    assert sim.status_code == 200
    assert len(sim.json()["results"]) == 3

    rst = client.post("/api/reset")
    assert rst.status_code == 200

    # API IOC & Iceberg order
    ice = client.post("/api/order", json={"side": "sell", "order_type": "limit", "qty": 120, "price": 102.0, "display_qty": 40})
    assert ice.status_code == 200
    ioc = client.post("/api/order", json={"side": "buy", "order_type": "ioc", "qty": 500, "price": 100.15})
    assert ioc.status_code == 200

    mm = client.post("/api/simulate-mm", json={"n_steps": 60, "gamma": 0.05, "half_spread": 0.10})
    assert mm.status_code == 200
    mdata = mm.json()
    assert mdata["skewed"]["max_abs_inventory"] <= mdata["naive"]["max_abs_inventory"]

    mm_direct = simulate_market_making(n_steps=60, gamma=0.08, seed=42)
    assert mm_direct["skewed"]["max_abs_inventory"] < mm_direct["naive"]["max_abs_inventory"]


def test_market_impact_endpoint_is_non_mutating():
    app = create_app(seed=42)
    client = TestClient(app)

    before = client.get("/api/book").json()
    res = client.get("/api/impact", params={"side": "buy", "qty": 300})
    assert res.status_code == 200
    imp = res.json()
    assert imp["side"] == "buy"
    assert imp["requested_qty"] == 300
    assert imp["fillable_qty"] == 300
    assert imp["levels_consumed"] >= 2
    assert imp["vwap"] >= imp["best_price"]
    assert imp["slippage_bps"] >= 0.0

    after = client.get("/api/book").json()
    assert after["total_trades"] == before["total_trades"]
    assert after["resting_count"] == before["resting_count"]
