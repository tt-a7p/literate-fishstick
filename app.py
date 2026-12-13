"""
Polymarket-style 5m Paper Terminal — independent single-file adaptation.
Paper-only: this application NEVER signs or submits Polymarket orders.
Market data: public Coinbase candles. Signals are technical estimates, not guarantees.
"""
import sqlite3, time
from datetime import datetime, timezone
from pathlib import Path
import os

import pandas as pd
import requests
import streamlit as st

APP_TITLE = "Crypto 5-Min Paper Terminal"
DB_PATH = Path(os.environ.get("DB_PATH", "paper_trades.db"))
ASSETS = {"BTC": "BTC-USD", "ETH": "ETH-USD", "SOL": "SOL-USD"}
COINBASE_URL = "https://api.exchange.coinbase.com/products/{product}/candles"
ROUND_SECONDS = 300

st.set_page_config(page_title=APP_TITLE, page_icon="📈", layout="wide")
st.markdown("""
<style>
.stApp {background:#0d1424;color:#eef3ff}
[data-testid="stMetric"] {background:#182338;border:1px solid #293852;padding:16px;border-radius:14px}
div[data-testid="stAlert"] {border-radius:12px}
.small-muted {color:#9baac2}
</style>
""", unsafe_allow_html=True)

def db():
    con = sqlite3.connect(DB_PATH, check_same_thread=False)
    con.execute("""CREATE TABLE IF NOT EXISTS trades (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        asset TEXT NOT NULL, direction TEXT NOT NULL, entry_price REAL NOT NULL,
        entry_time INTEGER NOT NULL, settle_time INTEGER NOT NULL,
        stake REAL NOT NULL, confidence REAL NOT NULL, status TEXT NOT NULL,
        exit_price REAL, pnl REAL
    )""")
    con.execute("""CREATE TABLE IF NOT EXISTS signal_snapshots (
        asset TEXT NOT NULL, window_start INTEGER NOT NULL,
        direction TEXT NOT NULL, confidence REAL NOT NULL,
        rsi REAL NOT NULL, ema9 REAL NOT NULL, ema21 REAL NOT NULL,
        signal_price REAL NOT NULL,
        PRIMARY KEY(asset, window_start)
    )""")
    con.commit()
    return con

def get_candles(product):
    now = int(time.time())
    params = {"granularity": 60, "start": now - 60*240, "end": now}
    r = requests.get(COINBASE_URL.format(product=product), params=params,
                    headers={"User-Agent": "paper-terminal/1.0"}, timeout=12)
    r.raise_for_status()
    rows = r.json()
    if not isinstance(rows, list) or len(rows) < 30:
        raise ValueError("Coinbase повернув недостатньо свічок")
    df = pd.DataFrame(rows, columns=["time","low","high","open","close","volume"])
    df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
    df = df.sort_values("time").drop_duplicates("time").set_index("time")
    return df[["open","high","low","close","volume"]].astype(float)

def indicators(df):
    # Build true 5-minute candles from Coinbase 1-minute candles.
    bars = df.resample("5min").agg({
        "open":"first","high":"max","low":"min","close":"last","volume":"sum"
    }).dropna()
    if len(bars) < 25:
        raise ValueError("Недостатньо 5-хвилинних даних")
    c = bars["close"]
    ema_fast = c.ewm(span=9, adjust=False).mean()
    ema_slow = c.ewm(span=21, adjust=False).mean()
    delta = c.diff()
    gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
    rs = gain / loss.replace(0, float("nan"))
    rsi = 100 - (100 / (1 + rs))
    macd = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    signal = macd.ewm(span=9, adjust=False).mean()
    mom = (c.iloc[-1] / c.iloc[-4] - 1) * 100 if len(c) >= 4 else 0
    score = 0
    score += 1 if ema_fast.iloc[-1] > ema_slow.iloc[-1] else -1
    score += 1 if macd.iloc[-1] > signal.iloc[-1] else -1
    score += 1 if mom > 0 else (-1 if mom < 0 else 0)
    rv = float(rsi.iloc[-1]) if pd.notna(rsi.iloc[-1]) else (100.0 if float(loss.iloc[-1]) == 0 and float(gain.iloc[-1]) > 0 else 50.0)
    # Avoid blindly buying overbought/oversold extremes.
    if rv >= 75: score -= 1
    elif rv <= 25: score += 1
    direction = "UP" if score >= 2 else ("DOWN" if score <= -2 else "WAIT")
    confidence = min(95.0, 50.0 + abs(score)*11.0)
    return {
        "price": float(c.iloc[-1]), "direction": direction,
        "confidence": confidence, "rsi": rv,
        "ema9": float(ema_fast.iloc[-1]), "ema21": float(ema_slow.iloc[-1]),
        "macd": float(macd.iloc[-1]), "bars": bars
    }

def lock_signal_for_window(asset, values):
    """Persist the first forecast for each asset in each 5-minute window."""
    now = int(time.time())
    window = now - (now % ROUND_SECONDS)
    con = db()
    con.execute("""INSERT OR IGNORE INTO signal_snapshots
        (asset,window_start,direction,confidence,rsi,ema9,ema21,signal_price)
        VALUES (?,?,?,?,?,?,?,?)""",
        (asset, window, values["direction"], values["confidence"],
         values["rsi"], values["ema9"], values["ema21"], values["price"]))
    row = con.execute("""SELECT direction,confidence,rsi,ema9,ema21,signal_price
        FROM signal_snapshots WHERE asset=? AND window_start=?""",
        (asset, window)).fetchone()
    con.commit()
    con.close()
    locked = dict(zip(("direction","confidence","rsi","ema9","ema21","signal_price"), row))
    locked["price"] = values["price"]
    locked["bars"] = values.get("bars")
    return locked


def settle_trades(prices):
    now = int(time.time())
    con = db()
    rows = con.execute("SELECT id,asset,direction,entry_price,stake FROM trades WHERE status='PENDING' AND settle_time<=?", (now,)).fetchall()
    for tid, asset, direction, entry, stake in rows:
        exit_price = prices.get(asset)
        if exit_price is None:
            continue
        won = (exit_price > entry) if direction == "UP" else (exit_price < entry)
        # Paper-only fixed payout assumption, not a quoted Polymarket price.
        pnl = stake * 0.80 if won else -stake
        con.execute("UPDATE trades SET status=?,exit_price=?,pnl=? WHERE id=?",
                    ("WIN" if won else "LOSS", exit_price, pnl, tid))
    con.commit()
    con.close()

def open_paper_trade(asset, direction, price, confidence, stake):
    now = int(time.time())
    # One simulated entry per asset per 5-minute UTC window.
    window = now - (now % ROUND_SECONDS)
    con = db()
    exists = con.execute("SELECT 1 FROM trades WHERE asset=? AND entry_time>=? LIMIT 1",
                         (asset, window)).fetchone()
    if not exists:
        con.execute("""INSERT INTO trades
          (asset,direction,entry_price,entry_time,settle_time,stake,confidence,status)
          VALUES (?,?,?,?,?,?,?,'PENDING')""",
          (asset,direction,price,now,window+ROUND_SECONDS,stake,confidence))
        con.commit()
    con.close()

st.title("📈 Crypto 5-Min Paper Terminal")
st.caption("BTC · ETH · SOL | прогноз фіксується на кожні 5 хвилин")
mode = st.radio("Режим роботи", ["Paper Trading", "Live (майбутнє оновлення)"],
                 horizontal=True, help="Зараз доступний лише Paper Trading. Live не реалізований і не надсилає ордери.")
if mode != "Paper Trading":
    st.warning("Live Trading поки не підключений. Реальні ордери не надсилаються. Перемкнись на Paper Trading.")

with st.sidebar:
    st.header("Налаштування")
    selected = st.multiselect("Монети", list(ASSETS), default=["BTC","ETH","SOL"])
    stake = st.number_input("Віртуальна ставка ($)", min_value=1.0, max_value=100.0,
                            value=1.0, step=1.0)
    min_conf = st.slider("Мінімальна впевненість для Paper-входу", 50, 95, 72)
    auto_paper = st.toggle("Автоматично записувати Paper-угоди", value=False)
    st.info("Paper Trading активний. Live-торгівля відокремлена та поки не реалізована. Приватний ключ, API secret і passphrase не потрібні.")
    st.caption("Умовна виплата: +80% при виграші / −100% при програші. Це припущення симулятора, не реальна ціна контракту.")

if "last_refresh" not in st.session_state:
    st.session_state.last_refresh = 0
if "last_data" not in st.session_state:
    st.session_state.last_data = {}
if st.button("Оновити дані зараз"):
    st.session_state.last_refresh = 0

data = {}
errors = {}
for asset in selected:
    try:
        df = get_candles(ASSETS[asset])
        calculated = indicators(df)
        data[asset] = lock_signal_for_window(asset, calculated)
    except Exception as e:
        errors[asset] = str(e)

prices = {a: v["price"] for a,v in data.items()}
if prices:
    settle_trades(prices)

if auto_paper and mode == "Paper Trading":
    for asset, v in data.items():
        if v["direction"] in ("UP","DOWN") and v["confidence"] >= min_conf:
            open_paper_trade(asset, v["direction"], v["price"], v["confidence"], stake)

cards = st.columns(max(1, len(selected)))
for i, asset in enumerate(selected):
    with cards[i % len(cards)]:
        if asset in data:
            v = data[asset]
            st.metric(asset, f"${v['price']:,.4f}", v["direction"])
            st.write(f"**Зафіксований прогноз на цей 5-хвилинний інтервал:** {v['direction']}")
            st.write(f"**Впевненість моделі:** {v['confidence']:.0f}%")
            st.write(f"RSI: {v['rsi']:.1f}")
            st.write(f"EMA 9 / 21: {v['ema9']:.4f} / {v['ema21']:.4f}")
            st.progress(int(v["confidence"]))
        else:
            st.metric(asset, "Немає даних", "—")
            if asset in errors: st.error(errors[asset])

st.divider()
st.subheader("Графік ціни та EMA")
chart_assets = [asset for asset in selected if asset in data and data[asset].get("bars") is not None]
if chart_assets:
    chart_asset = st.selectbox("Монета для графіка", chart_assets, key="chart_asset")
    chart_bars = data[chart_asset]["bars"].tail(48).copy()
    chart_df = pd.DataFrame(index=chart_bars.index)
    chart_df["Ціна"] = chart_bars["close"]
    chart_df["EMA 9"] = chart_bars["close"].ewm(span=9, adjust=False).mean()
    chart_df["EMA 21"] = chart_bars["close"].ewm(span=21, adjust=False).mean()
    st.line_chart(chart_df, use_container_width=True)
    st.caption("Показано останні 48 п'ятихвилинних свічок Coinbase. Це графік базової ціни, не ціни контракту Polymarket.")
else:
    st.info("Графік з'явиться, коли завантажаться ринкові дані.")

con = db()
trades = pd.read_sql_query("SELECT * FROM trades ORDER BY id DESC", con)
con.close()
closed = trades[trades["status"].isin(["WIN","LOSS"])] if not trades.empty else pd.DataFrame()
wins = int((closed["status"]=="WIN").sum()) if not closed.empty else 0
losses = int((closed["status"]=="LOSS").sum()) if not closed.empty else 0
pnl = float(closed["pnl"].sum()) if not closed.empty else 0.0
m1,m2,m3,m4 = st.columns(4)
m1.metric("Закриті угоди", len(closed))
m2.metric("Win rate", f"{(wins/len(closed)*100):.1f}%" if len(closed) else "—")
m3.metric("Paper PnL", f"${pnl:+.2f}")
m4.metric("Очікують завершення", int((trades["status"]=="PENDING").sum()) if not trades.empty else 0)

st.subheader("Історія Paper-угод")
if trades.empty:
    st.info("Поки немає угод. Увімкни автоматичний Paper-вхід або дочекайся сигналу.")
else:
    show = trades[["asset","direction","entry_price","exit_price","confidence","stake","status","pnl","entry_time"]].copy()
    show["entry_time"] = pd.to_datetime(show["entry_time"], unit="s", utc=True).dt.strftime("%Y-%m-%d %H:%M:%S UTC")
    st.dataframe(show, use_container_width=True, hide_index=True)
    csv = trades.to_csv(index=False).encode("utf-8")
    st.download_button("Завантажити журнал CSV", csv, "paper_trades.csv", "text/csv")

st.caption("Прогноз фіксується один раз для кожної монети на поточний 5-хвилинний інтервал і не змінюється до наступного інтервалу. Ціна продовжує оновлюватися. Модель є технічним індикатором для експерименту й не гарантує напрямок ціни. Знімки прогнозів та історія угод зберігаються у SQLite.")
st.caption("Для Render: додай Persistent Disk і задай DB_PATH=/var/data/paper_trades.db, щоб зберігати SQLite між перезапусками/деплоями.")

