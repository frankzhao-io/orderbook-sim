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
