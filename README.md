# orderbook-sim

Price-Time Priority (FIFO) **Limit Order Book Matching Engine** & **TWAP / VWAP Execution Simulator** built with Python, FastAPI, and Pytest.

## Key Capabilities

- **FIFO Matching Engine (`book.py`)**: Exact Price-Time Priority matching using sorted price levels and `collections.deque` queues, supporting Limit/Market orders, partial fills, multi-level sweeps, and O(1) order cancellation.
- **Algorithmic Execution Simulator (`execution.py`)**: Compares **Market Sweep** vs **TWAP** vs **VWAP** (U-shaped intraday volume profile) on identical initial liquidity with natural market-maker replenishment, reporting average fill price and implementation shortfall (`bps`).
- **Interactive Dashboard (`api.py`, `dashboard/index.html`)**: HiDPI L2 cumulative depth chart, live order ticket, resting orders with 1-click cancel, recent trades tape, `EN / 繁中` UI, Light/Dark themes, and interactive matching flowchart.

## Quickstart

```bash
pip install -r requirements.txt
pytest -v
uvicorn orderbook_sim.api:app --app-dir src --reload
```

### Docker

```bash
docker build -t orderbook-sim .
docker run -p 8000:8000 orderbook-sim
```
