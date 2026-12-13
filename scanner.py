# -*- coding: utf-8 -*-
"""
Futures Scanner - MEXC API
ADX(+DI/-DI), Funding, OI (değişim), VWAP, VPVR, SMC, ağırlıklı puanlama, trend filtresi,
TP/SL seviyeleri, flood kontrolü ve AYNI SİNYALİ TEKRARLAMAMA.
Tüm ayarlar config.py içindedir.
"""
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
from telegram import Bot
from telegram.constants import ParseMode

from config import (
    TELEGRAM_TOKEN, TIMEFRAME, TOP_RESULTS, MIN_VOLUME_USDT, OI_CACHE_FILE,
    CLOSED_CANDLES_ONLY, TREND_FILTER, MIN_SCORE, MIN_DIRECTION_SIGNALS, SCORE_RULES,
    TP_SL, TP_SL_PCT, INDICATOR_WEIGHTS, TF_SECONDS, get_tf_params, format_price,
    ADX_STRONG, FUNDING_EXTREME, OI_MIN_CHANGE_PCT, VWAP_NEUTRAL_PCT, VPVR_NEUTRAL_PCT,
    signal_chat, load_signals, append_signals, is_blocked, utcnow, ts_str,
)

MEXC_BASE = "https://contract.mexc.com"
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}

log_formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
file_handler = logging.FileHandler("scanner.log", encoding="utf-8")
file_handler.setFormatter(log_formatter)
if sys.platform == "win32":
    try: sys.stdout.reconfigure(encoding="utf-8")
    except Exception: pass
stream_handler = logging.StreamHandler(sys.stdout)
stream_handler.setFormatter(log_formatter)
logging.basicConfig(level=logging.INFO, handlers=[file_handler, stream_handler])
log = logging.getLogger(__name__)

OI_CACHE = {}   # {"Min60:BTC_USDT": {"oi":..., "price":..., "ts":...}}


# ============================================================
# MEXC API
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


def get_all_tickers():
    """Tek istekte tüm ticker'lar (fiyat, hacim, fundingRate, holdVol=açık pozisyon)."""
    try:
        r = requests.get(f"{MEXC_BASE}/api/v1/contract/ticker", headers=HEADERS, timeout=15)
        r.raise_for_status()
        data = r.json().get("data", [])
        if isinstance(data, dict): data = [data]
        return {d["symbol"]: d for d in data if d.get("symbol")}
    except Exception as e:
        log.warning(f"Toplu ticker alınamadı, tek tek denenecek: {e}"); return {}


def get_ticker(symbol):
    try:
        r = requests.get(f"{MEXC_BASE}/api/v1/contract/ticker?symbol={symbol}", headers=HEADERS, timeout=5)
        if r.status_code != 200: return None
        return r.json().get("data", None)
    except Exception: return None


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
        return df.dropna().reset_index(drop=True)
    except Exception: return None


# ============================================================
# İNDİKATÖRLER
# ============================================================
def wilder(s, p):
    """Wilder (RMA) yumuşatma - TradingView ile aynı sonucu verir."""
    return s.ewm(alpha=1 / p, adjust=False, min_periods=p).mean()


def calc_rsi(close, p=14):
    d = close.diff()
    g = wilder(d.clip(lower=0), p); l = wilder(-d.clip(upper=0), p)
    return 100 - (100 / (1 + g / (l + 1e-10)))


def calc_macd_full(close, fast=12, slow=26, sig=9):
    ml = close.ewm(span=fast, adjust=False).mean() - close.ewm(span=slow, adjust=False).mean()
    sl = ml.ewm(span=sig, adjust=False).mean()
    return ml, sl, ml - sl


def calc_bb(close, p=20, s=2):
    sma = close.rolling(p).mean(); sd = close.rolling(p).std()
    return sma + s * sd, sma - s * sd, sma


def calc_ema(close, p): return close.ewm(span=p, adjust=False).mean()


def true_range(high, low, close):
    return pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)


def calc_atr(high, low, close, p=14):
    return wilder(true_range(high, low, close), p)


def calc_cci(high, low, close, p=20):
    tp = (high + low + close) / 3; sma = tp.rolling(p).mean()
    mad = tp.rolling(p).apply(lambda x: np.abs(x - x.mean()).mean(), raw=True)
    return (tp - sma) / (0.015 * mad + 1e-10)


def calc_wr(high, low, close, p=14):
    hh, ll = high.rolling(p).max(), low.rolling(p).min()
    return -100 * (hh - close) / (hh - ll + 1e-10)


def calc_cmf(high, low, close, vol, period=20):
    mfv = ((close - low) - (high - close)) / (high - low + 1e-10) * vol
    return mfv.rolling(period).sum() / (vol.rolling(period).sum() + 1e-10)


def calc_supertrend(high, low, close, period=10, multiplier=3.0):
    """Gerçek Supertrend: bantlar sadece trend lehine ilerler (eski sürüm bu mantığı yapmıyordu)."""
    atr = calc_atr(high, low, close, period).values
    hl2 = ((high + low) / 2).values
    ub, lb, c = hl2 + multiplier * atr, hl2 - multiplier * atr, close.values
    n = len(c)
    direction = np.ones(n, dtype=int)
    valid = np.where(~np.isnan(ub))[0]
    if len(valid) == 0: return pd.Series(direction, index=close.index)
    s = valid[0]
    fu, fl = ub.copy(), lb.copy()
    for i in range(s + 1, n):
        fu[i] = ub[i] if (ub[i] < fu[i - 1] or c[i - 1] > fu[i - 1]) else fu[i - 1]
        fl[i] = lb[i] if (lb[i] > fl[i - 1] or c[i - 1] < fl[i - 1]) else fl[i - 1]
        if direction[i - 1] == 1 and c[i] < fl[i - 1]: direction[i] = -1
        elif direction[i - 1] == -1 and c[i] > fu[i - 1]: direction[i] = 1
        else: direction[i] = direction[i - 1]
    return pd.Series(direction, index=close.index)


def calc_wavetrend(high, low, close, n1=10, n2=21):
    hlc3 = (high + low + close) / 3
    esa = hlc3.ewm(span=n1, adjust=False).mean()
    d = (hlc3 - esa).abs().ewm(span=n1, adjust=False).mean()
    ci = (hlc3 - esa) / (0.015 * d + 1e-10)
    wt1 = ci.ewm(span=n2, adjust=False).mean()
    return wt1, wt1.rolling(4).mean()


def calc_squeeze(high, low, close, bb_period=20, kc_mult=1.5):
    bb_mid = close.rolling(bb_period).mean(); bb_std = close.rolling(bb_period).std()
    kc_atr = calc_atr(high, low, close, bb_period)
    sq = (bb_mid + 2 * bb_std < bb_mid + kc_mult * kc_atr) & (bb_mid - 2 * bb_std > bb_mid - kc_mult * kc_atr)
    delta = close - (high.rolling(bb_period).max() + low.rolling(bb_period).min()) / 2
    mom = delta.rolling(bb_period).mean()
    return bool(sq.iloc[-1]), mom.iloc[-1], mom.iloc[-2]


def calc_ichimoku(high, low, close):
    tenkan = (high.rolling(9).max() + low.rolling(9).min()) / 2
    kijun = (high.rolling(26).max() + low.rolling(26).min()) / 2
    senkou_a = ((tenkan + kijun) / 2).shift(26)
    senkou_b = ((high.rolling(52).max() + low.rolling(52).min()) / 2).shift(26)
    price = close.iloc[-1]
    a, b = senkou_a.iloc[-1], senkou_b.iloc[-1]
    if np.isnan(a) or np.isnan(b): return "neutral", "N/A"
    if price > max(a, b): return "long", "Above"
    if price < min(a, b): return "short", "Below"
    return "neutral", "Inside"


def calc_fib_levels(high, low, close, period=50):
    hh = high.rolling(period).max().iloc[-1]; ll = low.rolling(period).min().iloc[-1]
    price = close.iloc[-1]; diff = hh - ll
    if diff == 0: return {}, 0.5, "0.5", 999
    levels = {"0.236": hh - 0.236 * diff, "0.382": hh - 0.382 * diff, "0.500": hh - 0.500 * diff,
              "0.618": hh - 0.618 * diff, "0.786": hh - 0.786 * diff}
    pct_pos = (price - ll) / diff
    closest = min(levels, key=lambda k: abs(levels[k] - price) / price)
    dist = abs(price - levels[closest]) / price * 100
    return levels, pct_pos, closest, dist


def calc_donchian(high, low, period=20):
    """Kanal ÖNCEKİ mumlardan hesaplanır; yoksa mevcut mum kanalın parçası olup kırılım hiç görünmez."""
    upper = high.shift(1).rolling(period).max().iloc[-1]
    lower = low.shift(1).rolling(period).min().iloc[-1]
    return upper, lower, (upper + lower) / 2


def calc_adx(high, low, close, p=14):
    up, down = high.diff(), -low.diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=high.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=high.index)
    atr = wilder(true_range(high, low, close), p)
    plus_di = 100 * wilder(plus_dm, p) / (atr + 1e-10)
    minus_di = 100 * wilder(minus_dm, p) / (atr + 1e-10)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di + 1e-10)
    adx = wilder(dx.fillna(0), p)
    return adx.iloc[-1], plus_di.iloc[-1], minus_di.iloc[-1]


def calc_vwap(high, low, close, vol, p=24):
    """Kayan pencere VWAP (eski sürüm tüm veriyi baştan topluyordu; anlamsız bir referans çıkıyordu)."""
    tp = (high + low + close) / 3
    return (tp * vol).rolling(p).sum() / (vol.rolling(p).sum() + 1e-10)


def calc_vpvr(high, low, close, vol, lookback=100, bins=20):
    df = pd.DataFrame({"high": high, "low": low, "close": close, "vol": vol}).tail(lookback)
    price_min, price_max = df["low"].min(), df["high"].max()
    if price_max == price_min: return None, None, None
    bin_size = (price_max - price_min) / bins
    profile = np.zeros(bins)
    for lo, hi, v in zip(df["low"].values, df["high"].values, df["vol"].values):
        il = max(0, min(int((lo - price_min) / bin_size), bins - 1))
        ih = max(0, min(int((hi - price_min) / bin_size), bins - 1))
        profile[il:ih + 1] += v / (ih - il + 1)
    poc = price_min + (np.argmax(profile) + 0.5) * bin_size
    total = profile.sum(); cum = 0; va = []
    for idx in np.argsort(profile)[::-1]:
        cum += profile[idx]; va.append(idx)
        if cum >= total * 0.70: break
    return poc, price_min + (min(va) + 0.5) * bin_size, price_min + (max(va) + 0.5) * bin_size


def detect_smc(open_, high, low, close):
    """Son 3 mumda oluşmuş ve henüz DOLDURULMAMIŞ FVG + güçlü gövdeli (displacement) mum."""
    fvg_bull = fvg_bear = False
    for k in (1, 2, 3):
        i = -k
        if len(high) < 3 + k: break
        h0, l0, h2, l2 = high.iloc[i - 2], low.iloc[i - 2], high.iloc[i], low.iloc[i]
        mid_bull = close.iloc[i - 1] > open_.iloc[i - 1]
        if l2 > h0 and mid_bull and low.iloc[i:].min() > h0: fvg_bull = True
        if h2 < l0 and not mid_bull and high.iloc[i:].max() < l0: fvg_bear = True
    body = (close - open_).abs()
    avg_body = body.iloc[-11:-1].mean()
    ob_bull = ob_bear = False
    if avg_body > 0 and body.iloc[-1] > avg_body * 1.5:
        ob_bull = close.iloc[-1] > open_.iloc[-1]
        ob_bear = close.iloc[-1] < open_.iloc[-1]
    return fvg_bull, fvg_bear, ob_bull, ob_bear


# ============================================================
# AÇIK POZİSYON (OI) DEĞİŞİMİ - önceki taramayla karşılaştırır
# ============================================================
def load_oi_cache():
    global OI_CACHE
    try:
        with open(OI_CACHE_FILE, "r", encoding="utf-8") as f: OI_CACHE = json.load(f)
    except Exception: OI_CACHE = {}


def save_oi_cache():
    try:
        cutoff = time.time() - 3 * 86400
        data = {k: v for k, v in OI_CACHE.items() if v.get("ts", 0) > cutoff}
        tmp = OI_CACHE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f: json.dump(data, f)
        os.replace(tmp, OI_CACHE_FILE)
    except Exception as e: log.warning(f"OI cache yazılamadı: {e}")


def oi_signal(symbol, oi, price):
    """OI artışı + fiyat yönü: artan OI ve yükselen fiyat = yeni long'lar; artan OI ve düşen fiyat = yeni short'lar."""
    key = f"{TIMEFRAME}:{symbol}"
    prev = OI_CACHE.get(key); now = time.time(); tf_sec = TF_SECONDS.get(TIMEFRAME, 3600)
    sig, info = "neutral", "İlk ölçüm"
    refresh = True
    if prev and prev.get("oi", 0) > 0 and oi > 0:
        age = now - prev["ts"]
        if age <= tf_sec * 3:
            chg = (oi - prev["oi"]) / prev["oi"] * 100
            px = (price - prev["price"]) / prev["price"] * 100
            info = f"{chg:+.1f}%"
            if chg >= OI_MIN_CHANGE_PCT:
                sig = "long" if px > 0 else ("short" if px < 0 else "neutral")
            refresh = age >= tf_sec * 0.5       # çok sık taramada referansı koru
    if refresh and oi > 0:
        OI_CACHE[key] = {"oi": oi, "price": price, "ts": now}
    return sig, info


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
    if price > upper: return "long"
    if price < lower: return "short"
    if trend == "long" and price > mid: return "long"
    if trend == "short" and price < mid: return "short"
    return "neutral"


def sig_adx(adx, plus_di, minus_di):
    """Trend güçlüyse (ADX>eşik) yönü +DI/-DI belirler. Eski sürüm sadece trendi tekrar ediyordu."""
    if adx < ADX_STRONG: return "neutral"
    if plus_di > minus_di: return "long"
    if minus_di > plus_di: return "short"
    return "neutral"


def sig_funding(funding):
    """Kalabalık pozisyon (contrarian): aşırı pozitif funding = long'lar kalabalık, aşırı negatif = short'lar kalabalık."""
    if funding <= -FUNDING_EXTREME: return "long"
    if funding >= FUNDING_EXTREME: return "short"
    return "neutral"


def sig_vwap(price, vwap_val):
    if vwap_val is None or np.isnan(vwap_val): return "neutral"
    d = (price - vwap_val) / vwap_val * 100
    if d > VWAP_NEUTRAL_PCT: return "long"
    if d < -VWAP_NEUTRAL_PCT: return "short"
    return "neutral"


def sig_vpvr(price, poc):
    if not poc: return "neutral"
    d = (price - poc) / poc * 100
    if d > VPVR_NEUTRAL_PCT: return "long"
    if d < -VPVR_NEUTRAL_PCT: return "short"
    return "neutral"


def sig_smc(fvg_bull, fvg_bear, ob_bull, ob_bear):
    bull = int(fvg_bull) + int(ob_bull); bear = int(fvg_bear) + int(ob_bear)
    if bull > bear: return "long"
    if bear > bull: return "short"
    return "neutral"


def dot(s): return "🟢" if s == "long" else ("🔴" if s == "short" else "🟡")


# ============================================================
# ANA ANALİZ
# ============================================================
def analyze(symbol, df, ticker):
    p = get_tf_params()
    if df is None: return None
    if CLOSED_CANDLES_ONLY: df = df.iloc[:-1]      # son mum henüz kapanmadı
    if len(df) < p["min_candles"]: return None
    try:
        close, high, low, vol, opn = df["close"], df["high"], df["low"], df["vol"], df["open"]
        price = float(ticker.get("lastPrice") or close.iloc[-1])
    except Exception: return None

    # --- 1) Trend (ucuz hesap önce; nötr ise geri kalanını hesaplamaya gerek yok)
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

    # --- 2) Diğer göstergeler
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

    try: funding = float(ticker.get("fundingRate", 0) or 0)
    except Exception: funding = 0.0
    try: oi_val = float(ticker.get("holdVol", 0) or 0)
    except Exception: oi_val = 0.0
    oi_sig, oi_info = oi_signal(symbol, oi_val, price)

    ind = {}; w_score = 0.0; l_count = 0; s_count = 0

    def add(name, val, sig):
        nonlocal w_score, l_count, s_count
        ind[name] = {"value": val, "signal": sig}
        weight = INDICATOR_WEIGHTS.get(name.split("(")[0], 1.0)
        if sig == "long": w_score += weight; l_count += 1
        elif sig == "short": w_score -= weight; s_count += 1

    add("MACD", f"{hist_v:.5f}", sig_macd(macd_v, sig_v, hist_v, prev_hist, trend))
    add("BB%", f"{(price - bb_l) / (bb_u - bb_l + 1e-10) * 100:.1f}%", sig_bb(price, bb_u, bb_l, bb_m, trend))
    add("EMA", f"{ema_f / ema_s:.4f}", ema_sig)
    add("ATR%", f"{atr_v / price * 100:.2f}%", "neutral")
    add("CCI", f"{cci_v:.0f}", sig_cci(cci_v, trend))
    add("W%R", f"{wr_v:.0f}", sig_wr(wr_v, trend))
    add("Fib", f"Lvl:{fib_closest}", sig_fib(fib_pct, fib_dist, trend))
    add("CMF", f"{cmf_v:.3f}", sig_cmf(cmf_v, trend))
    add(f"RSI({p['rsi_p']})", f"{rsi_v:.0f}", sig_rsi(rsi_v, trend))
    add("Supertrend", "Buy" if st_sig == "long" else ("Sell" if st_sig == "short" else "Idle"), st_sig)
    add("Ichimoku", ich_pos, ich_sig)
    add("WaveTrend", f"{wt1_v:.0f}", sig_wavetrend(wt1_v, wt2_v, trend))
    add("Donchian", f"U:{format_price(dc_upper)}/L:{format_price(dc_lower)}", sig_donchian(price, dc_upper, dc_lower, dc_mid, trend))
    add("Squeeze", "Squeezing" if sq_on else ("Mom Up" if sq_mom > 0 and sq_mom > sq_prev else ("Mom Dn" if sq_mom < 0 and sq_mom < sq_prev else "Idle")),
        sig_squeeze(sq_on, sq_mom, sq_prev, trend))
    add("ADX", f"{adx_v:.1f} (+DI {pdi:.0f}/-DI {mdi:.0f})", sig_adx(adx_v, pdi, mdi))
    add("Funding", f"{funding * 100:.4f}%", sig_funding(funding))
    add("OI", oi_info, oi_sig)
    add("VWAP", format_price(vwap_v) if not np.isnan(vwap_v) else "N/A", sig_vwap(price, vwap_v))
    add("VPVR", f"POC:{format_price(poc)}" if poc else "N/A", sig_vpvr(price, poc))
    add("SMC", "Bull" if (fvg_bull or ob_bull) and not (fvg_bear or ob_bear) else ("Bear" if (fvg_bear or ob_bear) and not (fvg_bull or ob_bull) else "Nötr"),
        sig_smc(fvg_bull, fvg_bear, ob_bull, ob_bear))

    # --- 3) Eşikler (zaman dilimine göre)
    min_sig, min_score = SCORE_RULES.get(TIMEFRAME, (MIN_DIRECTION_SIGNALS, MIN_SCORE))
    if l_count >= min_sig and w_score >= min_score: direction = "long"
    elif s_count >= min_sig and w_score <= -min_score: direction = "short"
    else: return None
    if direction != trend: return None

    # --- 4) TP/SL (ATR tabanlı + zaman dilimine göre yüzde sınırları)
    pc_cfg = TP_SL_PCT.get(TIMEFRAME, TP_SL_PCT["Min60"])

    def make_levels(d):
        sgn = 1 if d == "long" else -1
        tp1 = price + sgn * max(atr_v * TP_SL["tp1_atr_mult"], price * pc_cfg["tp1_min"] / 100)
        tp2 = price + sgn * max(atr_v * TP_SL["tp2_atr_mult"], price * 2 * pc_cfg["tp1_min"] / 100)
        tp3 = price + sgn * max(atr_v * TP_SL["tp3_atr_mult"], price * pc_cfg["tp3_min"] / 100)
        sl = price - sgn * min(atr_v * TP_SL["sl_atr_mult"], price * pc_cfg["sl_max"] / 100)
        return tp1, tp2, tp3, sl

    tp1_l, tp2_l, tp3_l, sl_l = make_levels("long")
    tp1_s, tp2_s, tp3_s, sl_s = make_levels("short")

    try:
        pc = float(ticker.get("riseFallRate", 0)) * 100
        v24 = float(ticker.get("amount24", ticker.get("volume24", 0)))
        v24h = float(ticker.get("volume24", 0))
        v24h_prev = v24h / (1 + abs(pc) / 100 + 0.001)
        vol_change = ((v24h - v24h_prev) / (v24h_prev + 1)) * 100
    except Exception: pc = 0; v24 = 0; vol_change = 0

    return {
        "symbol": symbol.replace("_USDT", ""), "price": price, "direction": direction, "trend": trend,
        "weighted_score": w_score, "long_count": l_count, "short_count": s_count, "indicators": ind,
        "tp1_long": tp1_l, "tp2_long": tp2_l, "tp3_long": tp3_l, "sl_long": sl_l,
        "tp1_short": tp1_s, "tp2_short": tp2_s, "tp3_short": tp3_s, "sl_short": sl_s,
        "price_change_24h": pc, "volume_24h": v24, "vol_change_24h": vol_change,
    }


# ============================================================
# MESAJ VE KAYIT
# ============================================================
def fmt_vol(v):
    if v >= 1e9: return f"${v / 1e9:.2f}B"
    if v >= 1e6: return f"${v / 1e6:.1f}M"
    if v >= 1e3: return f"${v / 1e3:.0f}K"
    return f"${v:.0f}"


def fmt_pct(val, ref):
    return f"{format_price(val)} ({(val - ref) / ref * 100:+.2f}%)"


def fmt_coin_msg(r, direction, rank, total):
    price = r["price"]; pc = r["price_change_24h"]; vc = r.get("vol_change_24h", 0); ind = r["indicators"]
    if direction == "long":
        arrow = "🚀 LONG"; tp1, tp2, tp3, sl = r["tp1_long"], r["tp2_long"], r["tp3_long"], r["sl_long"]; cnt = r["long_count"]; color = "🟢"
    else:
        arrow = "🔻 SHORT"; tp1, tp2, tp3, sl = r["tp1_short"], r["tp2_short"], r["tp3_short"], r["sl_short"]; cnt = r["short_count"]; color = "🔴"
    sl_pct = abs(sl - price) / price * 100
    rr3 = abs((tp3 - price) / price * 100 / sl_pct) if sl_pct != 0 else 0
    fire = "🔥" * min(cnt, 5)
    lines = [f"  {dot(d['signal'])} {n}: {d['value']}" for n, d in ind.items()]
    return (
        f"{color} *{r['symbol']}* {arrow} {fire}\n"
        f"#{rank}/{total} | TF: `{TIMEFRAME}` | Trend: `{r['trend'].upper()}`\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💵 Fiyat: `${format_price(price)}`\n"
        f"📊 24h: {'📈' if pc >= 0 else '📉'} {pc:+.2f}% | Vol: {fmt_vol(r['volume_24h'])} ({'📈' if vc >= 0 else '📉'} {vc:+.1f}%)\n"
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
    if direction == "long": return f"🚀━━ TOP {total} LONG ━━🚀\n🤖 MEXC | {ts} UTC | `{TIMEFRAME}`"
    return f"🔻━━ TOP {total} SHORT ━━🔻\n🤖 MEXC | {ts} UTC | `{TIMEFRAME}`"


def make_record(r, direction, now_str):
    sfx = "long" if direction == "long" else "short"
    return {
        "id": uuid.uuid4().hex[:10], "symbol": r["symbol"], "direction": direction, "timeframe": TIMEFRAME,
        "entry": r["price"], "tp1": r[f"tp1_{sfx}"], "tp2": r[f"tp2_{sfx}"], "tp3": r[f"tp3_{sfx}"], "sl": r[f"sl_{sfx}"],
        "time": now_str, "status": "open", "closed_at": None,
        "notified": {"tp1": False, "tp2": False, "tp3": False, "sl": False},
    }


# ============================================================
# ÇALIŞTIRICI
# ============================================================
async def run_scan():
    log.info(f"MEXC tarama basliyor... TF={TIMEFRAME}")
    chat_id = signal_chat(TIMEFRAME)
    if "YOUR_TOKEN" in TELEGRAM_TOKEN or not TELEGRAM_TOKEN: log.error("TELEGRAM_TOKEN ayarlanmamis!"); return
    if not chat_id: log.error(f"{TIMEFRAME} için sinyal grubu yok (TELEGRAM_CHAT_ID veya CHAT_ID_xx)!"); return

    symbols = get_symbols()
    if not symbols: log.error("Sembol listesi alinamadi"); return
    tickers = get_all_tickers()
    load_oi_cache()

    results = []; failed = 0
    for i, sym in enumerate(symbols):
        try:
            ticker = tickers.get(sym) or get_ticker(sym)
            if ticker is None: continue
            if float(ticker.get("amount24", 0)) < MIN_VOLUME_USDT: continue     # önce hacim, sonra mum çek
            df = get_klines(sym, TIMEFRAME, 200)
            result = analyze(sym, df, ticker)
            if result: results.append(result)
            time.sleep(1 if i % 50 == 0 and i > 0 else 0.05)
        except Exception as e:
            failed += 1
            if failed <= 3: log.error(f"{sym} HATA: {type(e).__name__}: {e}")
    save_oi_cache()
    log.info(f"Tamamlandi: {len(results)} gecerli, {failed} hata")
    if not results: log.warning("Sonuc bulunamadi!"); return

    # ===== AYNI SİNYALİ TEKRARLAMA: açık (TP/SL gelmemiş) sinyali olan coin/yön elenir =====
    signals = load_signals(); now = utcnow()
    fresh = [r for r in results if not is_blocked(signals, r["symbol"], r["direction"], TIMEFRAME, now)]
    log.info(f"Tekrar engeli: {len(results) - len(fresh)} sinyal elendi, {len(fresh)} yeni sinyal kaldı")
    if not fresh: log.info("Gönderilecek yeni sinyal yok."); return

    top_longs = sorted([r for r in fresh if r["direction"] == "long"], key=lambda x: x["weighted_score"], reverse=True)[:TOP_RESULTS]
    top_shorts = sorted([r for r in fresh if r["direction"] == "short"], key=lambda x: x["weighted_score"])[:TOP_RESULTS]

    bot = Bot(token=TELEGRAM_TOKEN)

    async def send(msg):
        """Başarılıysa True döner."""
        for attempt in range(3):
            for parse in (ParseMode.MARKDOWN, None):
                try:
                    text = msg if parse else msg.replace("*", "").replace("`", "").replace("_", "")
                    sent = await bot.send_message(chat_id=chat_id, text=text, parse_mode=parse)
                    log.info(f"Mesaj OK id={sent.message_id}"); await asyncio.sleep(2.5); return True
                except Exception as e:
                    if "Flood control" in str(e) or "Retry in" in str(e):
                        m = re.search(r"Retry in (\d+)", str(e)); wait = int(m.group(1)) + 2 if m else 40
                        log.warning(f"Flood control, {wait} sn bekleniyor..."); await asyncio.sleep(wait); break
                    log.warning(f"Gönderim hatası ({'markdown' if parse else 'plain'}): {e}")
        return False

    async def send_block(direction, items):
        if not items: return
        await send(build_header(direction, len(items)))
        delivered = []
        for i, r in enumerate(items):
            if await send(fmt_coin_msg(r, direction, i + 1, len(items))): delivered.append(r)
        # SADECE teslim edilen sinyaller kaydedilir -> tracker yalnızca gönderilmiş sinyalleri izler
        if delivered:
            n = append_signals([make_record(r, direction, ts_str()) for r in delivered])
            log.info(f"signals.json güncellendi ({len(delivered)} yeni, toplam {n})")

    await send_block("long", top_longs)
    if top_longs and top_shorts: await asyncio.sleep(5)
    await send_block("short", top_shorts)
    log.info("Tum mesajlar gonderildi [OK]")


if __name__ == "__main__":
    log.info("Scanner basliyor...")
    asyncio.run(run_scan())
