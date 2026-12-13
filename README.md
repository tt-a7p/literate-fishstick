# Crypto 5-Min Paper Terminal

## Render
Create a **Web Service** from this repository.

- Build Command: `pip install -r requirements.txt`
- Start Command: `streamlit run app.py --server.address 0.0.0.0 --server.port $PORT --server.headless true`

No Polymarket wallet private key or CLOB API credentials are required. Live trading is not implemented and no real orders are sent.

Market data is fetched from the public Coinbase Exchange candles endpoint. Signals use EMA(9/21), MACD, RSI(14), and short momentum on resampled 5-minute candles.

Paper PnL is illustrative: a win adds 80% of stake and a loss subtracts 100%. This is a fixed simulator assumption, not an actual Polymarket quote or expected return.

For persistence across Render deploys/restarts, attach a Persistent Disk and set the app's `DB_PATH` to a path on that disk (edit `app.py`, default `paper_trades.db`).
