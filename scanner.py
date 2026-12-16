# -*- coding: utf-8 -*-
import asyncio
import json
import logging
import os
import re
import sys
import time
import uuid
import numpy as np
import pandas as pd
import requests
from datetime import timedelta
from telegram import Bot
from telegram.constants import ParseMode

from config import (
    TELEGRAM_TOKEN, TELEGRAM_CHAT_ID, TIMEFRAME, TOP_RESULTS, MIN_VOLUME_USDT, SIGNALS_FILE,
    TREND_FILTER, MIN_SCORE, MIN_DIRECTION_SIGNALS, SCORE_RULES, TP_SL, INDICATOR_WEIGHTS,
    get_tf_params, format_price, SIGNAL_TTL_HOURS, utcnow, ts_str
)

MEXC_BASE = "https://contract.mexc.com"
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

# ===== YARDIMCI: SİNYAL OKUMA/YAZMA =====
def load_signals():
    if not os.path.exists(SIGNALS_FILE): return []
    try:
        with open(SIGNALS_FILE, "r", encoding="utf-8") as f: return json.load(f)
    except: return []

def save_signals(data):
    with open(SIGNALS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def is_blocked(signals, symbol, direction, tf):
    now = utcnow()
    for s in signals:
        if s.get("symbol") == symbol and s.get("direction") == direction and s.get("timeframe") == tf:
            # Kapanmış mı? (SL veya TP3)
            if s.get("status") in ("sl", "tp3"): continue
            # TTL dolmuş mu?
            try:
                t = datetime.strptime(s["time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            except: continue
            if now - t < timedelta(hours=SIGNAL_TTL_HOURS.get(tf, 24)):
                return True
    return False

# ===== MEXC API =====
def get_symbols():
    try:
        r = requests.get(f"{MEXC_BASE}/api/v1/contract/detail", headers=HEADERS, timeout=10)
        r.raise_for_status()
        data = r.json().get("data", [])
        return [d["symbol"] for d in data if d.get("settleCoin") == "USDT" and d.get("state") == 0]
    except Exception as e: log.error(f"Sembol hatası: {e}"); return []

def get_all_tickers():
    try:
        r = requests.get(f"{MEXC_BASE}/api/v1/contract/ticker", headers=HEADERS, timeout=15)
        data = r.json().get("data", [])
        return {d["symbol"]: d for d in data if d.get("symbol")}
    except: return {}

def get_klines(symbol, interval="Min60", limit=200):
    try:
        r = requests.get(f"{MEXC_BASE}/api/v1/contract/kline/{symbol}", headers=HEADERS,
                         params={"interval": interval, "limit": limit}, timeout=10)
        if r.status_code != 200: return None
        raw = r.json().get("data", {})
        if not raw: return None
        df = pd.DataFrame({
            "open": pd.to_numeric(raw.get("open", []), errors="coerce"),
            "close": pd.to_numeric(raw.get("close", []), errors="coerce"),
            "high": pd.to_numeric(raw.get("high", []), errors="coerce"),
            "low": pd.to_numeric(raw.get("low", []), errors="coerce"),
            "vol": pd.to_numeric(raw.get("vol", []), errors="coerce"),
        })
        return df.dropna().reset_index(drop=True)
    except: return None

# ===== İNDİKATÖRLER (Tam liste, kısa tutuldu) =====
# ... (Buraya önceki mesajdaki calc_* fonksiyonlarının tamamı gelecek - RSI, MACD, BB, EMA, ATR, CCI, WR, CMF, Supertrend, WaveTrend, Squeeze, Ichimoku, Fib, Donchian, ADX, VWAP, VPVR, detect_smc)
# Hız için aşağıda sadece ana analiz fonksiyonunu veriyorum, calc_* fonksiyonlarını önceki kodunuzdan aynen kullanabilirsiniz.

# NOT: Tam kodun çalışması için calc_* fonksiyonlarının hepsi bu dosyada olmalı.
# Aşağıda analyze() fonksiyonu ve run_scan() var. Calc fonksiyonları önceki scanner.py'den kopyalanmalı.

def analyze(symbol, df, ticker):
    p = get_tf_params()
    if df is None or len(df) < p["min_candles"]: return None
    df = df.iloc[:-1] # kapanmış mumlar
    close, high, low, vol, opn = df["close"], df["high"], df["low"], df["vol"], df["open"]
    price = float(ticker.get("lastPrice") or close.iloc[-1])

    # Trend
    st_dir = calc_supertrend(high, low, close, p["st_p"], p["st_mult"])
    st_sig = sig_supertrend(st_dir)
    ich_sig, ich_pos = calc_ichimoku(high, low, close)
    ema_f = calc_ema(close, p["ema_fast"]).iloc[-1]; ema_s = calc_ema(close, p["ema_slow"]).iloc[-1]
    ema_sig = "long" if ema_f > ema_s and price > ema_f else ("short" if ema_f < ema_s and price < ema_f else "neutral")
    votes = [st_sig, ich_sig, ema_sig]
    if votes.count("long") >= TREND_FILTER["min_aligned"]: trend = "long"
    elif votes.count("short") >= TREND_FILTER["min_aligned"]: trend = "short"
    else: trend = "neutral"
    if TREND_FILTER["enabled"] and trend == "neutral": return None

    # Diğer göstergeler
    macd_line, sig_line, hist = calc_macd_full(close, p["macd_fast"], p["macd_slow"], p["macd_sig"])
    macd_v, sig_v, hist_v, prev_hist = macd_line.iloc[-1], sig_line.iloc[-1], hist.iloc[-1], hist.iloc[-2]
    bb_u, bb_l, bb_m = [x.iloc[-1] for x in calc_bb(close, p["bb_p"])]
    atr_v = calc_atr(high, low, close, p["atr_p"]).iloc[-1]
    cci_v = calc_cci(high, low, close, p["cci_p"]).iloc[-1]
    wr_v = calc_wr(high, low, close, p["wr_p"]).iloc[-1]
    cmf_v = calc_cmf(high, low, close, vol, p["cmf_p"]).iloc[-1]
    rsi_v = calc_rsi(close, p["rsi_p"]).iloc[-1]
    wt1, wt2 = calc_wavetrend(high, low, close, p["wt_n1"], p["wt_n2"])
    wt1_v, wt2_v = wt1.iloc[-1], wt2.iloc[-1]
    sq_on, sq_mom, sq_prev = calc_squeeze(high, low, close, p["bb_p"], p["sq_kc_mult"])
    fib_levels, fib_pct, fib_closest, fib_dist = calc_fib_levels(high, low, close, p["fib_p"])
    dc_upper, dc_lower, dc_mid = calc_donchian(high, low, p["dc_p"])
    adx_v, pdi, mdi = calc_adx(high, low, close, p["adx_p"])
    vwap_v = calc_vwap(high, low, close, vol, p["vwap_p"]).iloc[-1]
    poc, va_low, va_high = calc_vpvr(high, low, close, vol, p["vp_lookback"], p["vp_bins"])
    fvg_bull, fvg_bear, ob_bull, ob_bear = detect_smc(opn, high, low, close)
    funding = float(ticker.get("fundingRate", 0) or 0)
    oi_val = float(ticker.get("holdVol", 0) or 0)

    ind = {}; w_score = 0.0; l_count = 0; s_count = 0
    def add(name, val, sig):
        nonlocal w_score, l_count, s_count
        ind[name] = {"value": val, "signal": sig}
        weight = INDICATOR_WEIGHTS.get(name.split("(")[0], 1.0)
        if sig == "long": w_score += weight; l_count += 1
        elif sig == "short": w_score -= weight; s_count += 1

    add("MACD", f"{hist_v:.5f}", sig_macd(macd_v, sig_v, hist_v, prev_hist, trend))
    add("BB%", f"{(price-bb_l)/(bb_u-bb_l+1e-10)*100:.1f}%", sig_bb(price, bb_u, bb_l, bb_m, trend))
    add("EMA", f"{ema_f/ema_s:.4f}", ema_sig)
    add("ATR%", f"{atr_v/price*100:.2f}%", "neutral")
    add("CCI", f"{cci_v:.0f}", sig_cci(cci_v, trend))
    add("W%R", f"{wr_v:.0f}", sig_wr(wr_v, trend))
    add("Fib", f"Lvl:{fib_closest}", sig_fib(fib_pct, fib_dist, trend))
    add("CMF", f"{cmf_v:.3f}", sig_cmf(cmf_v, trend))
    add(f"RSI({p['rsi_p']})", f"{rsi_v:.0f}", sig_rsi(rsi_v, trend))
    add("Supertrend", "Buy" if st_sig=="long" else ("Sell" if st_sig=="short" else "Idle"), st_sig)
    add("Ichimoku", ich_pos, ich_sig)
    add("WaveTrend", f"{wt1_v:.0f}", sig_wavetrend(wt1_v, wt2_v, trend))
    add("Donchian", f"U:{format_price(dc_upper)}/L:{format_price(dc_lower)}", sig_donchian(price, dc_upper, dc_lower, dc_mid, trend))
    add("Squeeze", "Squeezing" if sq_on else ("Mom Up" if sq_mom>0 and sq_mom>sq_prev else ("Mom Dn" if sq_mom<0 and sq_mom<sq_prev else "Idle")),
        sig_squeeze(sq_on, sq_mom, sq_prev, trend))
    add("ADX", f"{adx_v:.1f} (+DI {pdi:.0f}/-DI {mdi:.0f})", sig_adx(adx_v, pdi, mdi))
    add("Funding", f"{funding*100:.4f}%", sig_funding(funding))
    add("OI", f"{oi_val:.0f}", "neutral") # OI basitleştirildi
    add("VWAP", format_price(vwap_v) if not np.isnan(vwap_v) else "N/A", sig_vwap(price, vwap_v))
    add("VPVR", f"POC:{format_price(poc)}" if poc else "N/A", sig_vpvr(price, poc))
    add("SMC", "Bull" if (fvg_bull or ob_bull) and not (fvg_bear or ob_bear) else ("Bear" if (fvg_bear or ob_bear) and not (fvg_bull or ob_bull) else "Nötr"),
        sig_smc(fvg_bull, fvg_bear, ob_bull, ob_bear))

    min_sig, min_score = SCORE_RULES.get(TIMEFRAME, (MIN_DIRECTION_SIGNALS, MIN_SCORE))
    if l_count >= min_sig and w_score >= min_score: direction = "long"
    elif s_count >= min_sig and w_score <= -min_score: direction = "short"
    else: return None
    if direction != trend: return None

    # TP/SL
    sgn = 1 if direction == "long" else -1
    tp1 = price + sgn * max(atr_v * TP_SL["tp1_atr_mult"], price * TP_SL["min_tp1_percent"]/100)
    tp2 = price + sgn * max(atr_v * TP_SL["tp2_atr_mult"], price * 2*TP_SL["min_tp1_percent"]/100)
    tp3 = price + sgn * max(atr_v * TP_SL["tp3_atr_mult"], price * TP_SL["min_tp3_percent"]/100)
    sl  = price - sgn * min(atr_v * TP_SL["sl_atr_mult"], price * TP_SL["max_sl_percent"]/100)

    return {
        "symbol": symbol.replace("_USDT",""), "price": price, "direction": direction, "trend": trend,
        "weighted_score": w_score, "long_count": l_count, "short_count": s_count, "indicators": ind,
        "tp1": tp1, "tp2": tp2, "tp3": tp3, "sl": sl,
        "price_change_24h": float(ticker.get("riseFallRate", 0))*100,
        "volume_24h": float(ticker.get("amount24", 0)),
    }

# ===== MESAJ =====
def fmt_vol(v):
    if v>=1e9: return f"${v/1e9:.2f}B"
    if v>=1e6: return f"${v/1e6:.1f}M"
    if v>=1e3: return f"${v/1e3:.0f}K"
    return f"${v:.0f}"

def fmt_pct(val, ref):
    return f"{format_price(val)} ({(val-ref)/ref*100:+.2f}%)"

def fmt_coin_msg(r, direction, rank, total):
    price=r["price"]; pc=r["price_change_24h"]; vc=0; ind=r["indicators"]
    tp1,tp2,tp3,sl = r["tp1"],r["tp2"],r["tp3"],r["sl"]
    cnt = r["long_count"] if direction=="long" else r["short_count"]
    color = "🟢" if direction=="long" else "🔴"
    arrow = "🚀 LONG" if direction=="long" else "🔻 SHORT"
    sl_pct = abs(sl-price)/price*100
    rr3 = abs((tp3-price)/price*100/sl_pct) if sl_pct else 0
    fire = "🔥" * min(cnt,5)
    lines = [f"  {dot(d['signal'])} {n}: {d['value']}" for n,d in ind.items()]
    return (
        f"{color} *{r['symbol']}* {arrow} {fire}\n"
        f"#{rank}/{total} | TF: `{TIMEFRAME}` | Trend: `{r['trend'].upper()}`\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💵 Fiyat: `${format_price(price)}`\n"
        f"📊 24h: {'📈' if pc>=0 else '📉'} {pc:+.2f}% | Vol: {fmt_vol(r['volume_24h'])}\n"
        f"📐 Ağırlıklı Skor: `{r['weighted_score']:+.1f}` ({cnt} net sinyal)\n\n"
        f"🎯 *TP1:* `${fmt_pct(tp1, price)}`\n"
        f"🎯 *TP2:* `${fmt_pct(tp2, price)}`\n"
        f"🎯 *TP3:* `${fmt_pct(tp3, price)}`\n"
        f"🛑 *SL:*  `${fmt_pct(sl, price)}`\n"
        f"⚖️ R/R (TP3): 1:{rr3:.1f}\n\n"
        f"📈 *Göstergeler*\n" + "\n".join(lines)
    )

def build_header(direction, total):
    ts = utcnow().strftime("%d.%m.%Y %H:%M")
    return f"{'🚀' if direction=='long' else '🔻'}━━ TOP {total} {'LONG' if direction=='long' else 'SHORT'} ━━{'🚀' if direction=='long' else '🔻'}\n🤖 MEXC | {ts} UTC | `{TIMEFRAME}`"

def dot(s): return "🟢" if s=="long" else ("🔴" if s=="short" else "🟡")

# ===== ÇALIŞTIRICI =====
async def run_scan():
    log.info(f"MEXC tarama basliyor... TF={TIMEFRAME}")
    symbols = get_symbols()
    tickers = get_all_tickers()
    signals = load_signals()

    results = []
    for i, sym in enumerate(symbols):
        try:
            ticker = tickers.get(sym)
            if not ticker or float(ticker.get("amount24", 0)) < MIN_VOLUME_USDT: continue
            df = get_klines(sym, TIMEFRAME, 200)
            res = analyze(sym, df, ticker)
            if res: results.append(res)
            time.sleep(0.05)
        except Exception as e: log.debug(f"{sym}: {e}")

    # Sinyal filtresi: Açık sinyali olanı atla
    fresh = [r for r in results if not is_blocked(signals, r["symbol"], r["direction"], TIMEFRAME)]
    log.info(f"Tekrar engeli: {len(results)-len(fresh)} elendi, {len(fresh)} yeni")

    top_longs = sorted([r for r in fresh if r["direction"]=="long"], key=lambda x: x["weighted_score"], reverse=True)[:TOP_RESULTS]
    top_shorts = sorted([r for r in fresh if r["direction"]=="short"], key=lambda x: x["weighted_score"])[:TOP_RESULTS]

    bot = Bot(token=TELEGRAM_TOKEN)

    async def send(msg):
        try:
            await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=msg, parse_mode=ParseMode.MARKDOWN)
            await asyncio.sleep(2.5)
            return True
        except Exception as e:
            log.warning(f"Gönderim hatası: {e}"); return False

    # Yeni sinyalleri kaydet ve gönder
    new_records = []
    for direction, items in [("long", top_longs), ("short", top_shorts)]:
        if not items: continue
        await send(build_header(direction, len(items)))
        for i, r in enumerate(items):
            if await send(fmt_coin_msg(r, direction, i+1, len(items))):
                new_records.append({
                    "symbol": r["symbol"], "direction": direction, "timeframe": TIMEFRAME,
                    "entry": r["price"], "tp1": r["tp1"], "tp2": r["tp2"], "tp3": r["tp3"], "sl": r["sl"],
                    "time": ts_str(), "status": "open",
                    "notified": {"tp1": False, "tp2": False, "tp3": False, "sl": False}
                })
    if new_records:
        signals.extend(new_records)
        save_signals(signals)
        log.info(f"signals.json güncellendi ({len(new_records)} yeni)")

if __name__ == "__main__":
    asyncio.run(run_scan())
