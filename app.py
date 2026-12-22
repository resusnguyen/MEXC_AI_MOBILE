import streamlit as st
import ccxt
import pandas as pd
import numpy as np
import plotly.graph_objects as go
import sqlite3, json, time
from datetime import datetime, timezone

APP_TITLE = "MEXC AI MOBILE – DEMO"
DB_PATH = "mex c_ai_mobile_demo.db".replace(" ", "")
START_BALANCE = 1000.0
MAX_POSITIONS = 5
RISK_PCT = 0.01
MIN_SCORE = 80
MAX_SCAN = 50
DEEP_SCAN = 15
REFRESH_SECONDS = 60

st.set_page_config(page_title=APP_TITLE, page_icon="🤖", layout="wide")
st.markdown("""
<style>
.block-container {padding-top:1rem; padding-bottom:2rem; max-width:1200px}
[data-testid="stMetric"] {background:rgba(100,110,130,.10); padding:12px; border-radius:12px}
div.stButton > button {border-radius:10px; min-height:42px}
.small-note {opacity:.75;font-size:.85rem}
</style>
""", unsafe_allow_html=True)

def db():
    con = sqlite3.connect(DB_PATH, check_same_thread=False)
    con.execute("""CREATE TABLE IF NOT EXISTS state
                   (id INTEGER PRIMARY KEY CHECK(id=1), balance REAL, realized REAL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS positions
                   (id INTEGER PRIMARY KEY AUTOINCREMENT, symbol TEXT, side TEXT,
                    entry REAL, qty REAL, sl REAL, tp REAL, opened TEXT,
                    status TEXT, exit REAL, pnl REAL, score INTEGER, reason TEXT)""")
    con.execute("INSERT OR IGNORE INTO state(id,balance,realized) VALUES(1,?,0)", (START_BALANCE,))
    con.commit()
    return con

con = db()

def state():
    return con.execute("SELECT balance,realized FROM state WHERE id=1").fetchone()

def positions(open_only=False):
    q = "SELECT id,symbol,side,entry,qty,sl,tp,opened,status,exit,pnl,score,reason FROM positions"
    if open_only: q += " WHERE status='OPEN'"
    q += " ORDER BY id DESC"
    return pd.read_sql_query(q, con)

def update_balance(delta):
    bal, realized = state()
    con.execute("UPDATE state SET balance=?, realized=? WHERE id=1",
                (bal + delta, realized + delta))
    con.commit()

def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()

def rsi(s, n=14):
    d=s.diff()
    up=d.clip(lower=0).ewm(alpha=1/n, adjust=False).mean()
    down=(-d.clip(upper=0)).ewm(alpha=1/n, adjust=False).mean()
    rs=up/(down.replace(0,np.nan))
    return 100-(100/(1+rs))

def atr(df, n=14):
    pc=df.close.shift(1)
    tr=pd.concat([(df.high-df.low),(df.high-pc).abs(),(df.low-pc).abs()],axis=1).max(axis=1)
    return tr.rolling(n).mean()

def candles(ex, symbol, tf, limit=120):
    raw=ex.fetch_ohlcv(symbol, timeframe=tf, limit=limit)
    d=pd.DataFrame(raw,columns=["time","open","high","low","close","volume"])
    d["time"]=pd.to_datetime(d.time,unit="ms",utc=True)
    return d

def assess(ex, symbol):
    # Three timeframe agreement: H1 trend, M15 pullback, M5 closed-candle trigger.
    h1=candles(ex,symbol,"1h",120)
    m15=candles(ex,symbol,"15m",120)
    m5=candles(ex,symbol,"5m",120)
    if min(len(h1),len(m15),len(m5)) < 60: return None
    # Exclude the still-forming candle for signal calculations.
    h1=h1.iloc[:-1].copy(); m15=m15.iloc[:-1].copy(); m5=m5.iloc[:-1].copy()
    for d in (h1,m15,m5):
        d["ema20"]=ema(d.close,20); d["ema50"]=ema(d.close,50)
        d["rsi"]=rsi(d.close); d["atr"]=atr(d)
    h=h1.iloc[-1]; hp=h1.iloc[-2]
    p=m15.iloc[-1]; pp=m15.iloc[-2]
    t=m5.iloc[-1]; tp=m5.iloc[-2]
    side=None; score=0; reasons=[]
    # H1 trend is authoritative.
    if h.close > h.ema20 > h.ema50 and h.ema20 > hp.ema20:
        side="LONG"; score+=35; reasons.append("H1 tăng: giá trên EMA20/50")
    elif h.close < h.ema20 < h.ema50 and h.ema20 < hp.ema20:
        side="SHORT"; score+=35; reasons.append("H1 giảm: giá dưới EMA20/50")
    else:
        return {"symbol":symbol,"side":"WAIT","score":0,"reason":"H1 chưa có xu hướng rõ"}
    # H1 momentum.
    if side=="LONG" and 48 <= h.rsi <= 70: score+=10; reasons.append("RSI H1 thuận xu hướng")
    elif side=="SHORT" and 30 <= h.rsi <= 52: score+=10; reasons.append("RSI H1 thuận xu hướng")
    # M15 pullback toward EMA20 then close back in trend direction.
    if side=="LONG" and p.low <= p.ema20*1.004 and p.close > p.ema20 and p.close > p.open:
        score+=20; reasons.append("M15 hồi và đóng nến tăng trên EMA20")
    elif side=="SHORT" and p.high >= p.ema20*0.996 and p.close < p.ema20 and p.close < p.open:
        score+=20; reasons.append("M15 hồi và đóng nến giảm dưới EMA20")
    # M5 trigger: directional candle and local structure break.
    if side=="LONG" and t.close>t.open and t.close>pp.high:
        score+=20; reasons.append("M5 xác nhận lực mua")
    elif side=="SHORT" and t.close<t.open and t.close<pp.low:
        score+=20; reasons.append("M5 xác nhận lực bán")
    # Volume confirmation.
    volbase=m5.volume.iloc[-21:-1].mean()
    if volbase>0 and t.volume >= volbase*1.15:
        score+=10; reasons.append("Khối lượng M5 tăng")
    # Avoid chasing an extended M5 candle.
    candle_range=max(t.high-t.low, 1e-12)
    if candle_range > max(t.atr*2.2, t.close*0.012):
        return {"symbol":symbol,"side":"WAIT","score":score,"reason":"Nến M5 quá dài, tránh đuổi giá"}
    a=float(m15.atr.iloc[-1])
    if not np.isfinite(a) or a<=0: return None
    entry=float(t.close)
    # SL outside the M15 swing structure, with ATR buffer.
    recent=m15.tail(12)
    if side=="LONG":
        sl=min(float(recent.low.min()), entry-1.2*a)-0.15*a
        risk=entry-sl
        tp=entry+2*risk
    else:
        sl=max(float(recent.high.max()), entry+1.2*a)+0.15*a
        risk=sl-entry
        tp=entry-2*risk
    if risk<=0 or abs(entry-sl)/entry > 0.04:
        return {"symbol":symbol,"side":"WAIT","score":score,"reason":"SL quá xa hoặc cấu trúc không phù hợp"}
    return {"symbol":symbol,"side":side,"score":int(score),"entry":entry,"sl":sl,
            "tp":tp,"risk":risk,"reason":"; ".join(reasons)}

def market_scan():
    ex=ccxt.mexc({"enableRateLimit":True,"options":{"defaultType":"swap"}})
    ex.load_markets()
    tickers=ex.fetch_tickers()
    rows=[]
    for sym,m in ex.markets.items():
        if not m.get("active") or not m.get("swap") or m.get("quote")!="USDT": continue
        tk=tickers.get(sym,{})
        qv=tk.get("quoteVolume")
        last=tk.get("last")
        if qv is None or last is None or qv<=0: continue
        rows.append((sym,float(qv),float(last)))
    rows=sorted(rows,key=lambda x:x[1],reverse=True)[:MAX_SCAN]
    candidates=[]
    # Full market scan via ticker volume; deep multi-timeframe validation on the 15 most liquid pairs.
    for sym,qv,last in rows[:DEEP_SCAN]:
        try:
            s=assess(ex,sym)
            if s:
                s["volume24h"]=qv
                s["price"]=last
                candidates.append(s)
        except Exception:
            continue
    return candidates, len(rows), len(rows[:DEEP_SCAN])

def live_price(ex, symbol):
    try: return float(ex.fetch_ticker(symbol)["last"])
    except Exception: return None

def open_demo(signal):
    bal,_=state()
    opens=positions(True)
    if len(opens)>=MAX_POSITIONS: return "Đã đủ 5 vị thế."
    if signal["score"]<MIN_SCORE or signal["side"] not in ("LONG","SHORT"):
        return "Setup chưa đạt chuẩn."
    if signal["symbol"] in opens.symbol.tolist(): return "Cặp này đã có vị thế."
    risk_cash=bal*RISK_PCT
    qty=risk_cash/signal["risk"]
    # Approximate notional cap protects against oversized positions.
    qty=min(qty, (bal*3)/signal["entry"])
    con.execute("""INSERT INTO positions(symbol,side,entry,qty,sl,tp,opened,status,score,reason)
                   VALUES(?,?,?,?,?,?,?,'OPEN',?,?)""",
                (signal["symbol"],signal["side"],signal["entry"],qty,signal["sl"],signal["tp"],
                 datetime.now(timezone.utc).isoformat(),signal["score"],signal["reason"]))
    con.commit()
    return "Đã mở lệnh Demo."

def close_position(pid, price):
    row=con.execute("SELECT side,entry,qty,status FROM positions WHERE id=?",(int(pid),)).fetchone()
    if not row or row[3]!="OPEN": return
    side,entry,qty,_=row
    pnl=(price-entry)*qty if side=="LONG" else (entry-price)*qty
    con.execute("UPDATE positions SET status='CLOSED',exit=?,pnl=? WHERE id=?",(price,pnl,int(pid)))
    con.commit(); update_balance(pnl)

def manage_positions(ex):
    for r in positions(True).itertuples(index=False):
        px=live_price(ex,r.symbol)
        if px is None: continue
        hit=(r.side=="LONG" and (px<=r.sl or px>=r.tp)) or (r.side=="SHORT" and (px>=r.sl or px<=r.tp))
        if hit: close_position(r.id,px)

def chart_for(ex, symbol, selected):
    d=candles(ex,symbol,"5m",150)
    fig=go.Figure(data=[go.Candlestick(x=d.time,open=d.open,high=d.high,low=d.low,close=d.close,name="Nến M5")])
    if selected is not None:
        for val,label,color in [(selected.entry,"ENTRY","#eab308"),(selected.sl,"SL","#ef4444"),(selected.tp,"TP","#22c55e")]:
            fig.add_hline(y=val,line_dash="dash",line_color=color,annotation_text=label)
    fig.update_layout(height=430,margin=dict(l=5,r=5,t=30,b=5),xaxis_rangeslider_visible=False,
                      template="plotly_dark",showlegend=False)
    return fig

st.title("🤖 MEXC AI MOBILE – DEMO")
st.caption("AI TREND PULLBACK PRO · Dữ liệu thị trường MEXC · Mô phỏng, không gửi lệnh thật")
st.warning("Bản Demo: giá và khớp lệnh mô phỏng; có thể trượt giá thực tế. Không kết nối API giao dịch.")

bal,realized=state()
op=positions(True)
equity=bal
c1,c2,c3,c4=st.columns(4)
c1.metric("Số dư Demo",f"{bal:,.2f} USDT")
c2.metric("Lãi/lỗ đã chốt",f"{realized:+,.2f} USDT")
c3.metric("Lệnh đang mở",f"{len(op)}/{MAX_POSITIONS}")
c4.metric("Rủi ro/lệnh",f"{RISK_PCT*100:.1f}%")

if "scan_results" not in st.session_state: st.session_state.scan_results=[]
if "last_scan" not in st.session_state: st.session_state.last_scan="Chưa quét"

left,right=st.columns([1,1])
with left:
    if st.button("🔎 Quét thị trường ngay",use_container_width=True):
        with st.spinner("Đang quét MEXC..."):
            try:
                results,total,deep=market_scan()
                st.session_state.scan_results=results
                st.session_state.last_scan=f"{datetime.now().strftime('%H:%M:%S')} · {total} cặp · phân tích sâu {deep} cặp"
            except Exception as e:
                st.error(f"Lỗi dữ liệu MEXC: {e}")
    st.caption("Lần quét: "+st.session_state.last_scan)
with right:
    auto=st.toggle("Tự mở lệnh Demo khi setup đạt chuẩn",value=False)
    st.caption("Chỉ mở khi điểm ≥80, còn chỗ trống và đủ điều kiện chiến lược.")

if st.session_state.scan_results:
    df=pd.DataFrame(st.session_state.scan_results)
    show=[c for c in ["symbol","side","score","price","volume24h","reason"] if c in df.columns]
    st.subheader("Kết quả phân tích")
    st.dataframe(df[show],use_container_width=True,hide_index=True)
    if auto:
        messages=[]
        for s in st.session_state.scan_results:
            if s.get("score",0)>=MIN_SCORE and s.get("side") in ("LONG","SHORT"):
                messages.append(f"{s['symbol']}: {open_demo(s)}")
        if messages: st.info(" · ".join(messages))

st.subheader("📌 Lệnh đang mở")
op=positions(True)
if op.empty:
    st.info("Chưa có lệnh Demo. Bot có thể đứng ngoài khi chưa có setup đạt chuẩn.")
else:
    view=op[["id","symbol","side","entry","sl","tp","qty","score","opened"]].copy()
    st.dataframe(view,use_container_width=True,hide_index=True)
    choices={f"#{r.id} · {r.symbol} · {r.side}":r.id for r in op.itertuples(index=False)}
    selected_label=st.selectbox("Chọn lệnh để xem biểu đồ",list(choices))
    pid=choices[selected_label]
    selected=op[op.id==pid].iloc[0]
    try:
        ex=ccxt.mexc({"enableRateLimit":True,"options":{"defaultType":"swap"}})
        px=live_price(ex,selected.symbol)
        if px:
            pnl=(px-selected.entry)*selected.qty if selected.side=="LONG" else (selected.entry-px)*selected.qty
            st.metric("Giá hiện tại",f"{px:.8g}",f"{pnl:+.3f} USDT")
            st.plotly_chart(chart_for(ex,selected.symbol,selected),use_container_width=True)
            a,b=st.columns(2)
            with a:
                if st.button("Đóng 50%",use_container_width=True):
                    half=selected.qty/2
                    part=(px-selected.entry)*half if selected.side=="LONG" else (selected.entry-px)*half
                    con.execute("UPDATE positions SET qty=qty-? WHERE id=?",(half,int(pid))); con.commit()
                    update_balance(part)
                    st.success(f"Đã mô phỏng đóng 50%, PnL {part:+.3f} USDT"); st.rerun()
            with b:
                if st.button("Đóng toàn bộ",use_container_width=True):
                    close_position(pid,px); st.success("Đã đóng lệnh Demo."); st.rerun()
    except Exception as e:
        st.error(f"Không tải được biểu đồ: {e}")

st.subheader("🧾 Lịch sử giao dịch")
hist=positions(False)
closed=hist[hist.status=="CLOSED"]
if closed.empty: st.caption("Chưa có lệnh đã đóng.")
else:
    st.dataframe(closed[["id","symbol","side","entry","exit","qty","pnl","score","opened"]]
                 .sort_values("id",ascending=False),use_container_width=True,hide_index=True)
    csv=closed.to_csv(index=False).encode("utf-8-sig")
    st.download_button("Tải lịch sử CSV (mở bằng Excel)",csv,"mexc_demo_history.csv","text/csv")

st.divider()
st.caption("Lưu ý kỹ thuật: Community Cloud miễn phí có thể ngủ khi không hoạt động. Bot chỉ quét/quản lý khi ứng dụng còn hoạt động; bản này chưa bảo đảm chạy 24/7. Dữ liệu SQLite trên host miễn phí có thể mất khi khởi động lại. Đây là bản khởi đầu để kiểm thử, chưa phải hệ thống giao dịch đã được kiểm chứng.")
