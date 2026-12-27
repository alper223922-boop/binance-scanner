# -*- coding: utf-8 -*-
# ============================================================
# CONFIG.PY - Tüm ayarlar + signals.json ortak yardımcıları
# 15m sinyal taraması kaldırıldı; 15m grubu "piyasa uyarıları" için kullanılıyor.
# ============================================================
import os
import json
import time
from datetime import datetime, timezone, timedelta

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

# ===== TELEGRAM =====
TELEGRAM_TOKEN   = os.getenv("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
TIMEFRAME        = os.getenv("TIMEFRAME", "Min60")
TOP_RESULTS      = int(os.getenv("TOP_RESULTS", "10"))
MIN_VOLUME_USDT  = float(os.getenv("MIN_VOLUME_USDT", "1000000"))

# ===== DOSYALAR =====
SIGNALS_FILE     = os.getenv("SIGNALS_FILE", "signals.json")
OI_CACHE_FILE    = os.getenv("OI_CACHE_FILE", "oi_cache.json")
ALERT_STATE_FILE = os.getenv("ALERT_STATE_FILE", "alerts_state.json")
SIGNAL_KEEP_DAYS = 5

# ===== UYARI GRUBU (15m grubu artık uyarı grubu) =====
ALERT_CHAT_ID      = os.getenv("ALERT_CHAT_ID", "")
ALERT_COOLDOWN_MIN = int(os.getenv("ALERT_COOLDOWN_MIN", "120"))  # aynı coin+yön için tekrar uyarı bekleme (dk)
ALERT_MIN_VOLUME_USDT = float(os.getenv("ALERT_MIN_VOLUME_USDT", "2000000"))  # 2M$ altı coinleri uyarıda tarama
ALERT_MAX_SYMBOLS     = int(os.getenv("ALERT_MAX_SYMBOLS", "200"))            # En fazla kaç coin taranacak (hacme göre)
# ===== EXHAUSTION / DÖNÜŞ UYARILARI =====
EXHAUSTION = {
    "rsi_overbought": 78,
    "rsi_oversold": 22,
    "vol_spike_mult": 2.5,      # hacim / SMA20
    "wick_ratio": 0.60,         # fitil / toplam mum boyu
    "min_confirmations": 2,     # en az kaç koşul birlikte
}

# ===== DELTA / HACİM DENGESİ =====
DELTA = {
    "lookback": 3,
    "min_delta_pct": 0.15,
}

# ===== SİNYAL TEKRAR ENGELLEME =====
SIGNAL_TTL_HOURS = {"Min15": 1, "Min60": 2, "Hour4": 6}
# Tracker bir sinyali kaç saat takip eder (tekrar engelleme süresinden ayrı)
TRACK_HOURS = {"Min15": 12, "Min60": 48, "Hour4": 120}
COOLDOWN_AFTER_CLOSE_MIN = {"Min15": 0, "Min60": 0, "Hour4": 0}

# ===== GENEL TARAMA AYARLARI =====
CLOSED_CANDLES_ONLY = True
TREND_FILTER = {"enabled": True, "min_aligned": 2}
MIN_SCORE = 3.0
MIN_DIRECTION_SIGNALS = 4
SCORE_RULES = {"Min15": (4, 3.0), "Min60": (4, 3.0), "Hour4": (2, 2.0)}

# ===== TP/SL =====
TP_SL = {"tp1_atr_mult": 1.5, "tp2_atr_mult": 3.0, "tp3_atr_mult": 5.0, "sl_atr_mult": 1.5}
TP_SL_PCT = {
    "Min15": {"tp1_min": 0.5, "tp3_min": 1.5, "sl_max": 1.5},
    "Min60": {"tp1_min": 1.0, "tp3_min": 3.0, "sl_max": 3.0},
    "Hour4": {"tp1_min": 2.0, "tp3_min": 6.0, "sl_max": 5.0},
}

# ===== GÖSTERGE EŞİKLERİ =====
ADX_STRONG        = 20
FUNDING_EXTREME   = 0.0003
OI_MIN_CHANGE_PCT = 0.5
VWAP_NEUTRAL_PCT  = 0.1
VPVR_NEUTRAL_PCT  = 0.2

INDICATOR_WEIGHTS = {
    "Supertrend": 2.0, "Ichimoku": 2.0, "EMA": 2.0, "ADX": 1.5, "SMC": 1.5,
    "MACD": 1.5, "RSI": 1.5, "CMF": 1.5, "Funding": 1.0, "OI": 1.0,
    "WaveTrend": 1.0, "CCI": 1.0, "W%R": 1.0, "Donchian": 1.0, "VWAP": 1.0,
    "BB%": 0.5, "Fib": 0.5, "Squeeze": 0.5, "VPVR": 0.5, "ATR%": 0.0,
}

TF_SECONDS = {"Min15": 900, "Min60": 3600, "Hour4": 14400}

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

def get_tf_params():
    return TF_PARAMS.get(TIMEFRAME, TF_PARAMS["Min60"])

def format_price(price):
    if price >= 1000: return f"{price:,.2f}"
    if price >= 1: return f"{price:.4f}"
    if price >= 0.01: return f"{price:.5f}"
    if price >= 0.0001: return f"{price:.6f}"
    return f"{price:.8f}"

# ============================================================
# SİNYAL DEPOSU
# ============================================================
TS_FMT = "%Y-%m-%d %H:%M:%S"

def utcnow(): return datetime.now(timezone.utc)
def ts_str(dt=None): return (dt or utcnow()).strftime(TS_FMT)
def parse_ts(s): return datetime.strptime(s, TS_FMT).replace(tzinfo=timezone.utc)

class FileLock:
    def __init__(self, path, timeout=20):
        self.path, self.timeout, self.fd = path, timeout, None
    def __enter__(self):
        t0 = time.time()
        while True:
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                return self
            except FileExistsError:
                try:
                    if time.time() - os.path.getmtime(self.path) > 60:
                        os.remove(self.path); continue
                except OSError: pass
                if time.time() - t0 > self.timeout: return self
                time.sleep(0.2)
    def __exit__(self, *a):
        if self.fd is not None:
            try: os.close(self.fd); os.remove(self.path)
            except OSError: pass

def cleanup_signals(data, now=None):
    now = now or utcnow()
    cleaned = []
    for s in data:
        status = s.get("status", "open")
        try:
            t = parse_ts(s["time"])
        except Exception:
            continue
        age_days = (now - t).total_seconds() / 86400.0
        if status in ("sl", "tp3", "expired"):
            continue
        if age_days > SIGNAL_KEEP_DAYS:
            continue
        cleaned.append(s)
    return cleaned

def load_signals(clean=True):
    if not os.path.exists(SIGNALS_FILE): return []
    try:
        with open(SIGNALS_FILE, "r", encoding="utf-8") as f: data = json.load(f)
    except Exception: return []
    for s in data:
        s.setdefault("notified", {"tp1": False, "tp2": False, "tp3": False, "sl": False})
        s.setdefault("status", "open")
    if clean:
        cleaned = cleanup_signals(data)
        if len(cleaned) != len(data):
            write_signals(cleaned)
        data = cleaned
    return data

def write_signals(data):
    tmp = SIGNALS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SIGNALS_FILE)

def is_closed(s):
    if s.get("status") in ("tp3", "sl", "expired"): return True
    n = s.get("notified", {})
    return bool(n.get("sl") or n.get("tp3"))

def blocks_new_signal(s, now=None):
    now = now or utcnow()
    tf = s.get("timeframe")
    if s.get("status") == "expired": return False
    if is_closed(s):
        bekle = timedelta(minutes=COOLDOWN_AFTER_CLOSE_MIN.get(tf, 0))
        kapanis = parse_ts(s.get("closed_at") or s["time"])
        return now - kapanis < bekle
    return now - parse_ts(s["time"]) < timedelta(hours=TRACK_HOURS.get(tf, 48))

def is_blocked(signals, symbol, direction, tf, now=None):
    return any(
        s.get("symbol") == symbol and s.get("direction") == direction
        and s.get("timeframe") == tf and blocks_new_signal(s, now)
        for s in signals
    )

def append_signals(new_records):
    with FileLock(SIGNALS_FILE + ".lock"):
        data = load_signals(clean=False) + new_records
        data = cleanup_signals(data)
        write_signals(data)
    return len(data)

def apply_changes(changes):
    if not changes: return
    with FileLock(SIGNALS_FILE + ".lock"):
        data = load_signals(clean=False)
        for s in data:
            if s["id"] in changes: s.update(changes[s["id"]])
        data = cleanup_signals(data)
        write_signals(data)
