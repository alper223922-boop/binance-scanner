# -*- coding: utf-8 -*-
import os
from datetime import datetime, timezone

# ===== TELEGRAM =====
TELEGRAM_TOKEN   = os.getenv("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
TIMEFRAME        = os.getenv("TIMEFRAME", "Min60")
TOP_RESULTS      = int(os.getenv("TOP_RESULTS", "10"))
MIN_VOLUME_USDT  = float(os.getenv("MIN_VOLUME_USDT", "1000000"))

# ===== DOSYA =====
SIGNALS_FILE = "signals.json"

# ===== TEKRAR ENGELLEME =====
# Bir sinyal TP3 veya SL olana kadar (veya TTL süresi dolana kadar) aynı coin+yön+TF için yeni sinyal gönderilmez.
SIGNAL_TTL_HOURS = {"Min15": 6, "Min60": 24, "Hour4": 72}

# ===== GENEL AYARLAR =====
TREND_FILTER = {"enabled": True, "min_aligned": 2}
MIN_SCORE = 4.0
MIN_DIRECTION_SIGNALS = 5

# 4 saatlik için özel esnetilmiş eşikler (3 net sinyal, skor 3.0)
SCORE_RULES = {
    "Min15": (5, 4.0),
    "Min60": (5, 4.0),
    "Hour4": (3, 3.0),
}

# ===== TP/SL =====
TP_SL = {
    "tp1_atr_mult": 1.5, "tp2_atr_mult": 3.0, "tp3_atr_mult": 5.0, "sl_atr_mult": 1.5,
    "min_tp1_percent": 1.0, "min_tp3_percent": 3.0, "max_sl_percent": 3.0,
}

# ===== İNDİKATÖR AĞIRLIKLARI =====
INDICATOR_WEIGHTS = {
    "Supertrend": 2.0, "Ichimoku": 2.0, "EMA": 2.0, "ADX": 1.5, "SMC": 1.5,
    "MACD": 1.5, "RSI": 1.5, "CMF": 1.5, "Funding": 1.0, "OI": 1.0,
    "WaveTrend": 1.0, "CCI": 1.0, "W%R": 1.0, "Donchian": 1.0, "VWAP": 1.0,
    "BB%": 0.5, "Fib": 0.5, "Squeeze": 0.5, "VPVR": 0.5, "ATR%": 0.0,
}

# ===== ZAMAN DİLİMİ PARAMETRELERİ =====
TF_PARAMS = {
    "Min15": {
        "min_candles": 100, "rsi_p": 7, "macd_fast": 6, "macd_slow": 13, "macd_sig": 4,
        "bb_p": 10, "ema_fast": 10, "ema_slow": 25, "atr_p": 7, "cci_p": 10, "wr_p": 7, "fib_p": 20,
        "st_p": 7, "st_mult": 2.0, "sq_kc_mult": 1.0, "cmf_p": 10, "wt_n1": 6, "wt_n2": 14,
        "adx_p": 14, "vp_lookback": 50, "vp_bins": 20, "vwap_p": 96, "dc_p": 20,
    },
    "Min60": {
        "min_candles": 100, "rsi_p": 14, "macd_fast": 12, "macd_slow": 26, "macd_sig": 9,
        "bb_p": 20, "ema_fast": 20, "ema_slow": 50, "atr_p": 14, "cci_p": 20, "wr_p": 14, "fib_p": 50,
        "st_p": 10, "st_mult": 3.0, "sq_kc_mult": 1.5, "cmf_p": 20, "wt_n1": 10, "wt_n2": 21,
        "adx_p": 14, "vp_lookback": 100, "vp_bins": 20, "vwap_p": 24, "dc_p": 20,
    },
    "Hour4": {
        "min_candles": 100, "rsi_p": 14, "macd_fast": 12, "macd_slow": 26, "macd_sig": 9,
        "bb_p": 20, "ema_fast": 20, "ema_slow": 50, "atr_p": 14, "cci_p": 20, "wr_p": 14, "fib_p": 100,
        "st_p": 10, "st_mult": 3.5, "sq_kc_mult": 2.0, "cmf_p": 20, "wt_n1": 10, "wt_n2": 21,
        "adx_p": 14, "vp_lookback": 100, "vp_bins": 20, "vwap_p": 30, "dc_p": 20,
    },
}

def get_tf_params(): return TF_PARAMS.get(TIMEFRAME, TF_PARAMS["Min60"])

def format_price(price):
    if price >= 1000: return f"{price:,.2f}"
    if price >= 1: return f"{price:.4f}"
    if price >= 0.01: return f"{price:.5f}"
    if price >= 0.0001: return f"{price:.6f}"
    return f"{price:.8f}"

def utcnow(): return datetime.now(timezone.utc)
def ts_str(dt=None): return (dt or utcnow()).strftime("%Y-%m-%d %H:%M:%S")
