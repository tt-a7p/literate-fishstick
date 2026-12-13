# Crypto 5-Min Paper Terminal

## Render deployment
Create a **Web Service** from this repository.

- Build Command: `pip install -r requirements.txt`
- Start Command: `streamlit run app.py --server.address 0.0.0.0 --server.port $PORT --server.headless true`

## Included scope
- Assets: BTC, ETH, SOL.
- Paper Trading is the only implemented trading mode.
- Live is shown separately as a future mode; it is not connected and cannot submit real orders.
- Existing EMA(9/21), MACD, RSI(14), and short-momentum signal logic is retained.
- Public Coinbase candles are used for market data.
- No wallet private key or Polymarket API credentials are required.

Paper PnL uses the original illustrative assumption: +80% of stake for a win and -100% for a loss. This is not a real Polymarket quote or expected return.

## Persistent history on Render
Attach a Persistent Disk mounted at `/var/data`, then add this environment variable:

`DB_PATH=/var/data/paper_trades.db`

Without a persistent disk, the SQLite trade history may be lost when the service restarts or redeploys.
