import pytest

from orderbook_sim.book import Order, OrderBook


def test_price_time_priority_fifo_matching():
    book = OrderBook()
    book.submit_order(Order("s1", "sell", "limit", 50, 100.0))
    book.submit_order(Order("s2", "sell", "limit", 50, 100.0))
    book.submit_order(Order("s3", "sell", "limit", 50, 100.5))

    trades = book.submit_order(Order("b1", "buy", "market", 70))
    assert len(trades) == 2
    assert trades[0].sell_order_id == "s1" and trades[0].qty == 50
    assert trades[1].sell_order_id == "s2" and trades[1].qty == 20
    assert book.best_ask() == 100.0
    assert book.orders_by_id["s2"].qty == 30


def test_limit_order_crosses_then_rests_remainder():
    book = OrderBook()
    book.submit_order(Order("s1", "sell", "limit", 40, 99.5))

    trades = book.submit_order(Order("b1", "buy", "limit", 100, 100.0))
    assert len(trades) == 1
    assert trades[0].qty == 40
    assert trades[0].price == 99.5
    assert book.best_bid() == 100.0
    assert book.orders_by_id["b1"].qty == 60


def test_cancel_order_and_validation():
    book = OrderBook()
    book.submit_order(Order("b1", "buy", "limit", 25, 98.0))
    assert book.cancel_order("b1") is True
    assert book.cancel_order("b1") is False
    assert book.best_bid() is None

    with pytest.raises(ValueError):
        book.submit_order(Order("bad", "buy", "limit", -10, 99.0))


def test_ioc_and_fok_semantics():
    book = OrderBook()
    book.submit_order(Order("s1", "sell", "limit", 30, 100.0))

    # IOC fills 30 and cancels remaining 20 (never rests on book)
    trades_ioc = book.submit_order(Order("b-ioc", "buy", "ioc", 50, 100.0))
    assert sum(t.qty for t in trades_ioc) == 30
    assert book.best_bid() is None
    assert "b-ioc" not in book.orders_by_id

    # FOK kills completely when liquidity < qty
    book.submit_order(Order("s2", "sell", "limit", 40, 101.0))
    trades_fok_fail = book.submit_order(Order("b-fok-fail", "buy", "fok", 60, 101.0))
    assert trades_fok_fail == []
    assert book.orders_by_id["s2"].qty == 40

    # FOK fills completely when liquidity >= qty
    trades_fok_ok = book.submit_order(Order("b-fok-ok", "buy", "fok", 40, 101.0))
    assert sum(t.qty for t in trades_fok_ok) == 40
    assert book.best_ask() is None


def test_iceberg_order_replenishes_and_requeues_fifo():
    book = OrderBook()
    # Iceberg sell: total 100, display 30 -> 30 visible, 70 hidden
    book.submit_order(Order("ice", "sell", "limit", 100, 100.0, display_qty=30))
    # Regular sell behind iceberg at same price
    book.submit_order(Order("reg", "sell", "limit", 20, 100.0))

    assert book.orders_by_id["ice"].qty == 30
    assert book.orders_by_id["ice"].hidden_qty == 70

    # Buy 30 consumes visible iceberg slice; iceberg replenishes 30 and moves behind reg
    t1 = book.submit_order(Order("b1", "buy", "market", 30))
    assert t1[0].sell_order_id == "ice" and t1[0].qty == 30
    assert book.orders_by_id["ice"].qty == 30
    assert book.orders_by_id["ice"].hidden_qty == 40

    # Next buy 20 must match reg first (FIFO priority after iceberg re-queued)
    t2 = book.submit_order(Order("b2", "buy", "market", 20))
    assert t2[0].sell_order_id == "reg" and t2[0].qty == 20


def test_order_book_imbalance():
    book = OrderBook()
    assert book.order_book_imbalance() is None

    book.submit_order(Order("b1", "buy", "limit", 150, 99.5))
    book.submit_order(Order("s1", "sell", "limit", 50, 100.5))
    # (150 - 50) / (150 + 50) = 0.5
    assert book.order_book_imbalance(levels=5) == 0.5
