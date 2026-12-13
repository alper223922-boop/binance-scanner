"""
Futures Scanner - MEXC API
Gelişmiş Sürüm: ADX, Funding Rate & OI, VWAP, VPVR, SMC (Likidite) entegre edilmiş,
ağırlıklı puanlama, trend filtresi, TP/SL koruması ve flood kontrolü içerir.
"""

import asyncio
import os
import sys
import time
import json
import logging
import re
from datetime import datetime, timezone, timedelta
import pandas as pd
import numpy as np
import requests
from telegram import Bot
from telegram.constants import ParseMode
from dotenv import load_dotenv

load_dotenv()

TELEGRAM_TOKEN   = os.getenv("TELEGRAM_TOKEN", "YOUR_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
TIMEFRAME        = os.getenv("TIMEFRAME", "Min60")
TOP_RESULTS      = int(os.getenv("TOP_RESULTS", "10"))
MIN_VOLUME_USDT  = float(os.getenv("MIN_VOLUME_USDT", "1000000"))
SIGNALS_FILE     = "signals.json"

MEXC_BASE = "https://contract.mexc.com"
HEADERS   = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}

# ============================================================
# AYARLAR (Ağırlıklar ve Eşikler)
# ============================================================
TREND_FILTER = {"enabled": True, "min_aligned": 2}
MIN_SCORE = 4.0
MIN_DIRECTION_SIGNALS = 5

TP_SL = {
    "tp1_atr_mult": 1.5, "tp2_atr_mult": 3.0, "tp3_atr_mult": 5.0, "sl_atr_mult": 1.5,
    "min_tp1_percent": 1.0, "min_tp3_percent": 3.0, "max_sl_percent": 3.0,
}

# Yeni göstergelerin ağırlıkları eklendi
INDICATOR_WEIGHTS = {
    "Supertrend": 2.0, "Ichimoku": 2.0, "EMA": 2.0, "ADX": 1.5, "SMC": 1.5,
    "MACD": 1.5, "RSI": 1.5, "CMF": 1.5, "Funding": 1.0, "OI": 1.0,
    "WaveTrend": 1.0, "CCI": 1.0, "W%R": 1.0, "Donchian": 1.0, "VWAP": 1.0,
    "BB%": 0.5, "Fib": 0.5, "Squeeze": 0.5, "VPVR": 0.5, "ATR%": 0.0,
}

TF_PARAMS = {
    "Min15": {
        "min_candles": 40, "rsi_p": 7, "macd_fast": 6, "macd_slow": 13, "macd_sig": 4,
        "bb_p": 10, "ema_fast": 10, "ema_slow": 25, "atr_p": 7, "cci_p": 10, "wr_p": 7, "fib_p": 20,
        "st_p": 7, "st_mult": 2.0, "sq_kc_mult": 1.0, "cmf_p": 10, "wt_n1": 6, "wt_n2": 14,
        "adx_p": 14, "vp_lookback": 50, "vp_bins": 20,
    },
    "Min60": {
        "min_candles": 60, "rsi_p": 14, "macd_fast": 12, "macd_slow": 26, "macd_sig": 9,
        "bb_p": 20, "ema_fast": 20, "ema_slow": 50, "atr_p": 14, "cci_p": 20, "wr_p": 14, "fib_p": 50,
        "st_p": 10, "st_mult": 3.0, "sq_kc_mult": 1.5, "cmf_p": 20, "wt_n1": 10, "wt_n2": 21,
        "adx_p": 14, "vp_lookback": 100, "vp_bins": 20,
    },
    "Hour4": {
        "min_candles": 60, "rsi_p": 14, "macd_fast": 12, "macd_slow": 26, "macd_sig": 9,
        "bb_p": 20, "ema_fast": 20, "ema_slow": 50, "atr_p": 14, "cci_p": 20, "wr_p": 14, "fib_p": 100,
        "st_p": 10, "st_mult": 3.5, "sq_kc_mult": 2.0, "cmf_p": 20, "wt_n1": 10, "wt_n2": 21,
        "adx_p": 14, "vp_lookback": 100, "vp_bins": 20,
    },
}

def get_tf_params(): return TF_PARAMS.get(TIMEFRAME, TF_PARAMS["Min60"])

log_formatter  = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
file_handler   = logging.FileHandler("scanner.log", encoding="utf-8")
file_handler.setFormatter(log_formatter)
if sys.platform == "win32":
    try: sys.stdout.reconfigure(encoding="utf-8")
    except: pass
stream_handler = logging.StreamHandler(sys.stdout)
stream_handler.setFormatter(log_formatter)
logging.basicConfig(level=logging.INFO, handlers=[file_handler, stream_handler])
log = logging.getLogger(__name__)

# ============================================================
# MEXC API (Fiyat, Funding, OI)
# ============================================================
def get_symbols():
    try:
        r = requests.get(f"{MEXC_BASE}/api/v1/contract/detail", headers=HEADERS, timeout=10)
        r.raise_for_status()
        data = r.json().get("data", [])
        symbols = [d["symbol"] for d in data if d.get("settleCoin") == "USDT" and d.get("state") == 0]
        log.info(f"Toplam: {len(data)}, USDT: {len(symbols)}")
        return symbols
    except Exception as e:
        log.error(f"Sembol listesi hatası: {e}"); return []

def get_klines(symbol, interval="Min60", limit=200):
    try:
        url = f"{MEXC_BASE}/api/v1/contract/kline/{symbol}"
        r = requests.get(url, headers=HEADERS, params={"interval": interval, "limit": limit}, timeout=10)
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
        return df.dropna()
    except: return None

def get_ticker(symbol):
    try:
        r = requests.get(f"{MEXC_BASE}/api/v1/contract/ticker?symbol={symbol}", headers=HEADERS, timeout=5)
        if r.status_code != 200: return None
        return r.json().get("data", None)
    except: return None

def get_funding_rate(symbol):
    try:
        url = f"{MEXC_BASE}/api/v1/contract/funding_rate/{symbol}"
        r = requests.get(url, headers=HEADERS, timeout=5)
        if r.status_code != 200: return 0.0
        data = r.json().get("data", {})
        return float(data.get("fundingRate", 0.0))
    except: return 0.0

def get_open_interest(symbol):
    try:
        url = f"{MEXC_BASE}/api/v1/contract/open_interest/{symbol}"
        r = requests.get(url, headers=HEADERS, timeout=5)
        if r.status_code != 200: return 0.0
        data = r.json().get("data", {})
        return float(data.get("openInterest", 0.0))
    except: return 0.0

# ============================================================
# İNDİKATÖRLER (Mevcut + Yeni)
# ============================================================
def calc_rsi(close, p=14):
    d = close.diff(); g = d.clip(lower=0).rolling(p).mean(); l = (-d.clip(upper=0)).rolling(p).mean()
    return 100 - (100 / (1 + g / (l + 1e-10)))

def calc_macd_full(close, fast=12, slow=26, sig=9):
    ml = close.ewm(span=fast, adjust=False).mean() - close.ewm(span=slow, adjust=False).mean()
    sl = ml.ewm(span=sig, adjust=False).mean()
    return ml, sl, ml - sl

def calc_bb(close, p=20, s=2):
    sma = close.rolling(p).mean(); sd = close.rolling(p).std()
    return sma + s*sd, sma - s*sd, sma

def calc_ema(close, p): return close.ewm(span=p, adjust=False).mean()

def calc_atr(high, low, close, p=14):
    tr = pd.concat([high-low, (high-close.shift()).abs(), (low-close.shift()).abs()], axis=1).max(axis=1)
    return tr.rolling(p).mean()

def calc_cci(high, low, close, p=20):
    tp = (high+low+close)/3; sma = tp.rolling(p).mean()
    mad = tp.rolling(p).apply(lambda x: np.abs(x-x.mean()).mean())
    return (tp-sma)/(0.015*mad+1e-10)

def calc_wr(high, low, close, p=14):
    return -100*(high.rolling(p).max()-close)/(high.rolling(p).max()-low.rolling(p).min()+1e-10)

def calc_cmf(high, low, close, vol, period=20):
    mfv = ((close - low) - (high - close)) / (high - low + 1e-10) * vol
    return mfv.rolling(period).sum() / (vol.rolling(period).sum() + 1e-10)

def calc_supertrend(high, low, close, period=10, multiplier=3.0):
    atr = calc_atr(high, low, close, period); hl2 = (high + low) / 2
    upper = hl2 + multiplier * atr; lower = hl2 - multiplier * atr
    direction = pd.Series(1, index=close.index)
    for i in range(1, len(close)):
        if close.iloc[i] > upper.iloc[i-1]: direction.iloc[i] = 1
        elif close.iloc[i] < lower.iloc[i-1]: direction.iloc[i] = -1
        else: direction.iloc[i] = direction.iloc[i-1]
    return direction

def calc_wavetrend(high, low, close, n1=10, n2=21):
    hlc3 = (high + low + close) / 3
    esa = hlc3.ewm(span=n1, adjust=False).mean()
    d = (hlc3 - esa).abs().ewm(span=n1, adjust=False).mean()
    ci = (hlc3 - esa) / (0.015 * d + 1e-10)
    wt1 = ci.ewm(span=n2, adjust=False).mean()
    return wt1, wt1.rolling(4).mean()

def calc_squeeze(high, low, close, vol, bb_period=20, kc_mult=1.5):
    bb_mid = close.rolling(bb_period).mean(); bb_std = close.rolling(bb_period).std()
    kc_atr = calc_atr(high, low, close, bb_period)
    sq = (bb_mid + 2*bb_std < bb_mid + kc_mult*kc_atr) & (bb_mid - 2*bb_std > bb_mid - kc_mult*kc_atr)
    delta = close - (high.rolling(bb_period).max() + low.rolling(bb_period).min()) / 2
    mom = delta.rolling(bb_period).mean()
    return sq.iloc[-1], mom.iloc[-1], mom.iloc[-2]

def calc_ichimoku(high, low, close):
    tenkan = (high.rolling(9).max() + low.rolling(9).min()) / 2
    kijun = (high.rolling(26).max() + low.rolling(26).min()) / 2
    senkou_a = ((tenkan + kijun) / 2).shift(26)
    senkou_b = ((high.rolling(52).max() + low.rolling(52).min()) / 2).shift(26)
    price = close.iloc[-1]
    top = max(senkou_a.iloc[-1], senkou_b.iloc[-1]); bot = min(senkou_a.iloc[-1], senkou_b.iloc[-1])
    if price > top: return "long", "Above"
    elif price < bot: return "short", "Below"
    return "neutral", "Inside"

def calc_fib_levels(high, low, close, period=50):
    hh = high.rolling(period).max().iloc[-1]; ll = low.rolling(period).min().iloc[-1]
    price = close.iloc[-1]; diff = hh - ll
    if diff == 0: return {}, 0.5, "0.5", 999
    levels = {"0.236": hh - 0.236*diff, "0.382": hh - 0.382*diff, "0.500": hh - 0.500*diff, "0.618": hh - 0.618*diff, "0.786": hh - 0.786*diff}
    pct_pos = (price - ll) / diff
    closest = min(levels, key=lambda k: abs(levels[k] - price) / price)
    dist = abs(price - levels[closest]) / price * 100
    return levels, pct_pos, closest, dist

def calc_donchian(high, low, period=20):
    upper = high.rolling(period).max().iloc[-1]
    lower = low.rolling(period).min().iloc[-1]
    mid = (upper + lower) / 2
    return upper, lower, mid

# --- YENİ GÖSTERGELER ---
def calc_adx(high, low, close, p=14):
    up = high.diff()
    down = -low.diff()
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    tr = pd.concat([high-low, (high-close.shift()).abs(), (low-close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(p).mean()
    plus_di = 100 * (pd.Series(plus_dm, index=high.index).rolling(p).mean() / (atr + 1e-10))
    minus_di = 100 * (pd.Series(minus_dm, index=high.index).rolling(p).mean() / (atr + 1e-10))
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di + 1e-10)
    adx = dx.rolling(p).mean()
    return adx.iloc[-1]

def calc_vwap(high, low, close, vol):
    tp = (high + low + close) / 3
    return (tp * vol).cumsum() / (vol.cumsum() + 1e-10)

def calc_vpvr(high, low, close, vol, lookback=100, bins=20):
    df = pd.DataFrame({'high': high, 'low': low, 'close': close, 'vol': vol}).tail(lookback)
    price_min, price_max = df['low'].min(), df['high'].max()
    if price_max == price_min: return None, None, None
    bin_size = (price_max - price_min) / bins
    profile = np.zeros(bins)
    for _, row in df.iterrows():
        idx_low = int((row['low'] - price_min) / bin_size)
        idx_high = int((row['high'] - price_min) / bin_size)
        idx_low = max(0, min(idx_low, bins-1))
        idx_high = max(0, min(idx_high, bins-1))
        profile[idx_low:idx_high+1] += row['vol'] / (idx_high - idx_low + 1)
    poc_idx = np.argmax(profile)
    poc = price_min + (poc_idx + 0.5) * bin_size
    total_vol = profile.sum()
    sorted_idx = np.argsort(profile)[::-1]
    cum_vol = 0; va_indices = []
    for idx in sorted_idx:
        cum_vol += profile[idx]
        va_indices.append(idx)
        if cum_vol >= total_vol * 0.70:
            break
    va_low = price_min + (min(va_indices) + 0.5) * bin_size
    va_high = price_min + (max(va_indices) + 0.5) * bin_size
    return poc, va_low, va_high

def detect_smc(high, low, close):
    # Basit FVG ve Order Block tespiti
    fvg_bull = False; fvg_bear = False; ob_bull = False; ob_bear = False
    if len(high) >= 3:
        if high.iloc[-3] < low.iloc[-1]: fvg_bull = True
        if low.iloc[-3] > high.iloc[-1]: fvg_bear = True
    if len(close) >= 10:
        last_body = abs(close.iloc[-1] - close.iloc[-2])
        avg_body = abs(close - close.shift()).rolling(10).mean().iloc[-1]
        if close.iloc[-1] > close.iloc[-2] and last_body > avg_body * 1.5: ob_bull = True
        if close.iloc[-1] < close.iloc[-2] and last_body > avg_body * 1.5: ob_bear = True
    return fvg_bull, fvg_bear, ob_bull, ob_bear

# ============================================================
# SİNYAL YORUMLAYICILARI
# ============================================================
def sig_macd(ml, sl, hist, prev_hist, trend):
    macd_above = ml > sl; rising = hist > prev_hist; pos = hist > 0
    if macd_above and rising and pos: return "long"
    if not macd_above and not rising and not pos: return "short"
    if trend == "long" and macd_above: return "long"
    if trend == "short" and not macd_above: return "short"
    return "neutral"

def sig_rsi(val, trend):
    if trend == "long":
        if val < 30: return "long"
        if val > 75: return "short"
        if 40 <= val <= 60: return "long"
    elif trend == "short":
        if val > 70: return "short"
        if val < 25: return "long"
        if 40 <= val <= 60: return "short"
    return "neutral"

def sig_cci(val, trend):
    if trend == "long":
        if val < -100: return "long"
        if val > 200: return "short"
        if -100 <= val <= 100: return "long"
    elif trend == "short":
        if val > 100: return "short"
        if val < -200: return "long"
        if -100 <= val <= 100: return "short"
    return "neutral"

def sig_wr(val, trend):
    if trend == "long":
        if val < -80: return "long"
        if val > -20: return "short"
    elif trend == "short":
        if val > -20: return "short"
        if val < -80: return "long"
    return "neutral"

def sig_cmf(val, trend):
    if val > 0.15: return "long"
    if val < -0.15: return "short"
    if val > 0.05 and trend == "long": return "long"
    if val < -0.05 and trend == "short": return "short"
    return "neutral"

def sig_bb(price, u, l, m, trend):
    pct_b = (price - l) / (u - l + 1e-10)
    if pct_b < 0.05: return "long" if trend != "short" else "neutral"
    if pct_b > 0.95: return "short" if trend != "long" else "neutral"
    if trend == "long" and price > m: return "long"
    if trend == "short" and price < m: return "short"
    return "neutral"

def sig_supertrend(dir_series):
    if len(dir_series) < 3: return "neutral"
    c, p1, p2 = dir_series.iloc[-1], dir_series.iloc[-2], dir_series.iloc[-3]
    if c == 1 and p1 == 1 and p2 == 1: return "long"
    if c == -1 and p1 == -1 and p2 == -1: return "short"
    return "neutral"

def sig_wavetrend(wt1, wt2, trend):
    if wt1 < -60 and wt1 > wt2: return "long"
    if wt1 > 60 and wt1 < wt2: return "short"
    if trend == "long" and wt1 > wt2 and wt1 > -20: return "long"
    if trend == "short" and wt1 < wt2 and wt1 < 20: return "short"
    return "neutral"

def sig_fib(pct, dist, trend):
    if dist > 1.5: return "neutral"
    if pct >= 0.5 and trend == "long": return "long"
    if pct <= 0.5 and trend == "short": return "short"
    return "neutral"

def sig_squeeze(sq_on, mom, prev, trend):
    if sq_on: return "neutral"
    if mom > 0 and mom > prev and trend == "long": return "long"
    if mom < 0 and mom < prev and trend == "short": return "short"
    return "neutral"

def sig_donchian(price, upper, lower, mid, trend):
    if price >= upper: return "long"
    if price <= lower: return "short"
    if trend == "long" and price > mid: return "long"
    if trend == "short" and price < mid: return "short"
    return "neutral"

def sig_adx(adx, trend):
    if adx > 25:
        return trend if trend in ("long", "short") else "neutral"
    return "neutral"

def sig_funding(funding, trend):
    if funding < -0.0001: return "long"  # Negatif funding long fırsatı
    if funding > 0.0001: return "short"  # Pozitif funding short fırsatı
    return "neutral"

def sig_oi(oi, price_change, trend):
    if oi > 0 and price_change > 0: return "long"
    if oi > 0 and price_change < 0: return "short"
    return "neutral"

def sig_vwap(price, vwap_val, trend):
    if price > vwap_val: return "long"
    if price < vwap_val: return "short"
    return "neutral"

def sig_vpvr(price, poc, va_low, va_high, trend):
    if price > poc: return "long"
    if price < poc: return "short"
    return "neutral"

def sig_smc(fvg_bull, fvg_bear, ob_bull, ob_bear):
    if fvg_bull or ob_bull: return "long"
    if fvg_bear or ob_bear: return "short"
    return "neutral"

def dot(s): 
    return "🟢" if s=="long" else ("🔴" if s=="short" else "🟡")

# ============================================================
# ANA ANALİZ
# ============================================================
def analyze(symbol, df, ticker):
    p = get_tf_params()
    if df is None or len(df) < p["min_candles"]: return None
    try:
        close, high, low, vol = df["close"], df["high"], df["low"], df["vol"]
        price = close.iloc[-1]
    except: return None

    # Ham veriler
    macd_line, sig_line, hist = calc_macd_full(close, p["macd_fast"], p["macd_slow"], p["macd_sig"])
    macd_v, sig_v, hist_v, prev_hist = macd_line.iloc[-1], sig_line.iloc[-1], hist.iloc[-1], hist.iloc[-2]
    
    bb_u, bb_l, bb_m = [x.iloc[-1] for x in calc_bb(close, p["bb_p"])]
    ema_f = calc_ema(close, p["ema_fast"]).iloc[-1]
    ema_s = calc_ema(close, p["ema_slow"]).iloc[-1]
    atr_v = calc_atr(high, low, close, p["atr_p"]).iloc[-1]
    cci_v = calc_cci(high, low, close, p["cci_p"]).iloc[-1]
    wr_v = calc_wr(high, low, close, p["wr_p"]).iloc[-1]
    cmf_v = calc_cmf(high, low, close, vol, p["cmf_p"]).iloc[-1]
    rsi_v = calc_rsi(close, p["rsi_p"]).iloc[-1]
    
    st_dir = calc_supertrend(high, low, close, p["st_p"], p["st_mult"])
    ich_sig, ich_pos = calc_ichimoku(high, low, close)
    wt1, wt2 = calc_wavetrend(high, low, close, p["wt_n1"], p["wt_n2"])
    wt1_v, wt2_v = wt1.iloc[-1], wt2.iloc[-1]
    sq_on, sq_mom, sq_prev = calc_squeeze(high, low, close, vol, p["bb_p"], p["sq_kc_mult"])
    fib_levels, fib_pct, fib_closest, fib_dist = calc_fib_levels(high, low, close, p["fib_p"])
    dc_upper, dc_lower, dc_mid = calc_donchian(high, low, 20)

    # Yeni göstergeler
    adx_v = calc_adx(high, low, close, p["adx_p"])
    funding = get_funding_rate(symbol)
    oi_val = get_open_interest(symbol)
    vwap_series = calc_vwap(high, low, close, vol)
    vwap_v = vwap_series.iloc[-1]
    poc, va_low, va_high = calc_vpvr(high, low, close, vol, p["vp_lookback"], p["vp_bins"])
    fvg_bull, fvg_bear, ob_bull, ob_bear = detect_smc(high, low, close)

    # TREND BELİRLEME
    st_sig = sig_supertrend(st_dir)
    ema_sig = "long" if ema_f > ema_s and price > ema_f else ("short" if ema_f < ema_s and price < ema_f else "neutral")
    long_votes = sum(1 for x in [st_sig, ich_sig, ema_sig] if x == "long")
    short_votes = sum(1 for x in [st_sig, ich_sig, ema_sig] if x == "short")
    
    if long_votes >= TREND_FILTER["min_aligned"]: trend = "long"
    elif short_votes >= TREND_FILTER["min_aligned"]: trend = "short"
    else: trend = "neutral"
    
    if TREND_FILTER["enabled"] and trend == "neutral": return None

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
    add("Donchian", f"U:{dc_upper:.2f}/L:{dc_lower:.2f}", sig_donchian(price, dc_upper, dc_lower, dc_mid, trend))
    add("Squeeze", "Squeezing" if sq_on else ("Mom Up" if sq_mom>0 and sq_mom>sq_prev else ("Mom Dn" if sq_mom<0 and sq_mom<sq_prev else "Idle")), sig_squeeze(sq_on, sq_mom, sq_prev, trend))

    # Yeni göstergelerin eklenmesi
    add("ADX", f"{adx_v:.1f}", sig_adx(adx_v, trend))
    add("Funding", f"{funding:.5f}", sig_funding(funding, trend))
    add("OI", f"{oi_val:.0f}", sig_oi(oi_val, (price - close.iloc[-2])/close.iloc[-2]*100 if len(close)>1 else 0, trend))
    add("VWAP", f"{vwap_v:.4f}", sig_vwap(price, vwap_v, trend))
    add("VPVR", f"POC:{poc:.4f}" if poc else "N/A", sig_vpvr(price, poc, va_low, va_high, trend))
    add("SMC", "Bull" if (fvg_bull or ob_bull) else ("Bear" if (fvg_bear or ob_bear) else "Nötr"), sig_smc(fvg_bull, fvg_bear, ob_bull, ob_bear))

    # EŞİK KONTROLLERİ (4 Saatlik için Özel Ayar)
    if TIMEFRAME == "Hour4":
        if l_count >= 3 and w_score >= 3.0: direction = "long"
        elif s_count >= 3 and w_score <= -3.0: direction = "short"
        else: return None
    else:
        if l_count >= MIN_DIRECTION_SIGNALS and w_score >= MIN_SCORE: direction = "long"
        elif s_count >= MIN_DIRECTION_SIGNALS and w_score <= -MIN_SCORE: direction = "short"
        else: return None

    if direction != trend: return None

    def make_levels(direction):
        if direction == "long":
            tp1 = price + max(atr_v * TP_SL["tp1_atr_mult"], price * TP_SL["min_tp1_percent"]/100)
            tp2 = price + max(atr_v * TP_SL["tp2_atr_mult"], price * 2*TP_SL["min_tp1_percent"]/100)
            tp3 = price + max(atr_v * TP_SL["tp3_atr_mult"], price * TP_SL["min_tp3_percent"]/100)
            sl  = price - min(atr_v * TP_SL["sl_atr_mult"], price * TP_SL["max_sl_percent"]/100)
        else:
            tp1 = price - max(atr_v * TP_SL["tp1_atr_mult"], price * TP_SL["min_tp1_percent"]/100)
            tp2 = price - max(atr_v * TP_SL["tp2_atr_mult"], price * 2*TP_SL["min_tp1_percent"]/100)
            tp3 = price - max(atr_v * TP_SL["tp3_atr_mult"], price * TP_SL["min_tp3_percent"]/100)
            sl  = price + min(atr_v * TP_SL["sl_atr_mult"], price * TP_SL["max_sl_percent"]/100)
        return tp1, tp2, tp3, sl

    tp1_l, tp2_l, tp3_l, sl_l = make_levels("long")
    tp1_s, tp2_s, tp3_s, sl_s = make_levels("short")

    try:
        pc = float(ticker.get("riseFallRate", 0)) * 100
        v24 = float(ticker.get("amount24", ticker.get("volume24", 0)))
        v24h = float(ticker.get("volume24", 0))
        v24h_prev = v24h / (1 + abs(pc) / 100 + 0.001)
        vol_change = ((v24h - v24h_prev) / (v24h_prev + 1)) * 100
    except: pc = 0; v24 = 0; vol_change = 0

    return {
        "symbol": symbol.replace("_USDT",""), "price": price, "direction": direction, "trend": trend,
        "weighted_score": w_score, "long_count": l_count, "short_count": s_count, "indicators": ind,
        "tp1_long": tp1_l, "tp2_long": tp2_l, "tp3_long": tp3_l, "sl_long": sl_l,
        "tp1_short": tp1_s, "tp2_short": tp2_s, "tp3_short": tp3_s, "sl_short": sl_s,
        "price_change_24h": pc, "volume_24h": v24, "vol_change_24h": vol_change,
    }

# ============================================================
# MESAJ VE KAYIT
# ============================================================
def fmt_vol(v):
    if v>=1e9: return f"${v/1e9:.2f}B"
    if v>=1e6: return f"${v/1e6:.1f}M"
    if v>=1e3: return f"${v/1e3:.0f}K"
    return f"${v:.0f}"

def format_price(price):
    if price >= 1000: return f"{price:,.2f}"
    elif price >= 1: return f"{price:.4f}"
    elif price >= 0.01: return f"{price:.5f}"
    elif price >= 0.0001: return f"{price:.6f}"
    else: return f"{price:.8f}"

def fmt_pct(val, ref):
    pct = (val - ref) / ref * 100
    return f"{format_price(val)} ({pct:+.2f}%)"

def fmt_coin_msg(r, direction, rank, total):
    price = r["price"]; pc = r["price_change_24h"]; vc = r.get("vol_change_24h", 0); ind = r["indicators"]

    if direction == "long":
        arrow = "🚀 LONG"; tp1,tp2,tp3,sl = r["tp1_long"],r["tp2_long"],r["tp3_long"],r["sl_long"]; cnt = r["long_count"]; color = "🟢"
    else:
        arrow = "🔻 SHORT"; tp1,tp2,tp3,sl = r["tp1_short"],r["tp2_short"],r["tp3_short"],r["sl_short"]; cnt = r["short_count"]; color = "🔴"

    sl_pct = abs(sl - price) / price * 100
    rr3 = abs((tp3 - price) / price * 100 / sl_pct) if sl_pct != 0 else 0
    fire = "🔥" * min(cnt, 5)
    
    lines = [f"  {dot(d['signal'])} {n}: {d['value']}" for n, d in ind.items()]

    return (
        f"{color} *{r['symbol']}* {arrow} {fire}\n"
        f"#{rank}/{total} | TF: `{TIMEFRAME}` | Trend: `{r['trend'].upper()}`\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💵 Fiyat: `${format_price(price)}`\n"
        f"📊 24h: {'📈' if pc>=0 else '📉'} {pc:+.2f}% | Vol: {fmt_vol(r['volume_24h'])} ({'📈' if vc>=0 else '📉'} {vc:+.1f}%)\n"
        f"📐 Ağırlıklı Skor: `{r['weighted_score']:+.1f}` ({cnt} net sinyal)\n\n"
        f"🎯 *TP1:* `${fmt_pct(tp1, price)}`\n"
        f"🎯 *TP2:* `${fmt_pct(tp2, price)}`\n"
        f"🎯 *TP3:* `${fmt_pct(tp3, price)}`\n"
        f"🛑 *SL:*  `${fmt_pct(sl, price)}`\n"
        f"⚖️ R/R (TP3): 1:{rr3:.1f}\n\n"
        f"📈 *Göstergeler*\n" + "\n".join(lines)
    )

def build_header(direction, total):
    ts = datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M")
    if direction == "long": return f"🚀━━ TOP {total} LONG ━━🚀\n🤖 MEXC | {ts} UTC | `{TIMEFRAME}`"
    else: return f"🔻━━ TOP {total} SHORT ━━🔻\n🤖 MEXC | {ts} UTC | `{TIMEFRAME}`"

def save_signals(top_longs, top_shorts):
    try:
        existing = []
        if os.path.exists(SIGNALS_FILE):
            with open(SIGNALS_FILE, "r", encoding="utf-8") as f: existing = json.load(f)
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        existing = [s for s in existing if not (
            (s["symbol"] in [r["symbol"] for r in top_longs] and s["direction"] == "long" and s["timeframe"] == TIMEFRAME) or
            (s["symbol"] in [r["symbol"] for r in top_shorts] and s["direction"] == "short" and s["timeframe"] == TIMEFRAME)
        )]
        for r in top_longs:
            existing.append({"symbol": r["symbol"], "direction": "long", "timeframe": TIMEFRAME, "entry": r["price"],
                "tp1": r["tp1_long"], "tp2": r["tp2_long"], "tp3": r["tp3_long"], "sl": r["sl_long"], "time": now_str,
                "notified": {"tp1": False, "tp2": False, "tp3": False, "sl": False}})
        for r in top_shorts:
            existing.append({"symbol": r["symbol"], "direction": "short", "timeframe": TIMEFRAME, "entry": r["price"],
                "tp1": r["tp1_short"], "tp2": r["tp2_short"], "tp3": r["tp3_short"], "sl": r["sl_short"], "time": now_str,
                "notified": {"tp1": False, "tp2": False, "tp3": False, "sl": False}})
        cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
        existing = [s for s in existing if s["time"] >= cutoff]
        with open(SIGNALS_FILE, "w", encoding="utf-8") as f: json.dump(existing, f, ensure_ascii=False, indent=2)
        log.info(f"signals.json güncellendi ({len(existing)} sinyal)")
    except Exception as e: log.error(f"Sinyal kaydetme hatası: {e}")

# ============================================================
# ÇALIŞTIRICI
# ============================================================
async def run_scan():
    log.info(f"MEXC tarama basliyor... TF={TIMEFRAME}")
    try: symbols = get_symbols()
    except Exception as e: log.error(f"Sembol listesi alinamadi: {e}"); return

    results = []; failed = 0
    for i, sym in enumerate(symbols):
        try:
            df = get_klines(sym, TIMEFRAME, 200)
            ticker = get_ticker(sym)
            if ticker is None: continue
            if float(ticker.get("amount24", 0)) < MIN_VOLUME_USDT: continue
            result = analyze(sym, df, ticker)
            if result: results.append(result)
            time.sleep(1 if i % 50 == 0 and i > 0 else 0.05)
        except Exception as e:
            failed += 1
            if failed <= 3: log.error(f"{sym} HATA: {type(e).__name__}: {e}")
            else: log.debug(f"{sym}: {e}")

    log.info(f"Tamamlandi: {len(results)} gecerli, {failed} hata")
    if not results: log.warning("Sonuc bulunamadi!"); return

    top_longs = sorted([r for r in results if r["direction"] == "long"], key=lambda x: x["weighted_score"], reverse=True)[:TOP_RESULTS]
    top_shorts = sorted([r for r in results if r["direction"] == "short"], key=lambda x: x["weighted_score"])[:TOP_RESULTS]
    
    if top_longs: log.info(f"En iyi long: {top_longs[0]['symbol']} skor={top_longs[0]['weighted_score']}")
    if top_shorts: log.info(f"En iyi short: {top_shorts[0]['symbol']} skor={top_shorts[0]['weighted_score']}")

    save_signals(top_longs, top_shorts)

    if "YOUR_TOKEN" in TELEGRAM_TOKEN or not TELEGRAM_TOKEN: log.error("TELEGRAM_TOKEN ayarlanmamis!"); return

    bot = Bot(token=TELEGRAM_TOKEN)

    async def send(msg):
        for attempt in range(2):
            try:
                sent = await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=msg, parse_mode=ParseMode.MARKDOWN)
                log.info(f"Mesaj OK id={sent.message_id}"); await asyncio.sleep(2.5); return
            except Exception as e:
                if "Flood control" in str(e):
                    match = re.search(r"Retry in (\d+) seconds", str(e))
                    wait = int(match.group(1)) + 2 if match else 40
                    log.warning(f"Flood control, {wait} saniye bekleniyor..."); await asyncio.sleep(wait)
                    continue
                log.warning(f"Markdown basarisiz, plain denenecek: {e}")
            
            try:
                plain = msg.replace("*", "").replace("`", "").replace("_", "")
                sent = await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=plain)
                log.info(f"Mesaj OK (plain) id={sent.message_id}"); await asyncio.sleep(2.5); return
            except Exception as e2:
                if "Flood control" in str(e2):
                    match = re.search(r"Retry in (\d+) seconds", str(e2))
                    wait = int(match.group(1)) + 2 if match else 40
                    log.warning(f"Plain Flood control, {wait} saniye bekleniyor..."); await asyncio.sleep(wait)
                else:
                    log.error(f"PLAIN DE BASARISIZ: {e2}"); return

    if top_longs:
        await send(build_header("long", len(top_longs)))
        for i, r in enumerate(top_longs): await send(fmt_coin_msg(r, "long", i+1, len(top_longs)))
        log.info("Long mesajları bitti, 5 sn bekleniyor...")
        await asyncio.sleep(5)

    if top_shorts:
        await send(build_header("short", len(top_shorts)))
        for i, r in enumerate(top_shorts): await send(fmt_coin_msg(r, "short", i+1, len(top_shorts)))

    log.info("Tum mesajlar gonderildi [OK]")

if __name__ == "__main__":
    log.info("Scanner basliyor...")
    asyncio.run(run_scan())
