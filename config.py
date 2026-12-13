# -*- coding: utf-8 -*-
# ============================================================
# CONFIG.PY - Tüm ayarlar + signals.json ortak yardımcıları
# scanner.py ve tracker.py bu dosyayı kullanır.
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
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
TIMEFRAME       = os.getenv("TIMEFRAME", "Min60")
TOP_RESULTS     = int(os.getenv("TOP_RESULTS", "10"))
MIN_VOLUME_USDT = float(os.getenv("MIN_VOLUME_USDT", "1000000"))

# Sinyal grupları (zaman dilimine göre). Scanner'da TELEGRAM_CHAT_ID doluysa o öncelikli.
SIGNAL_CHATS = {
    "Min15": os.getenv("CHAT_ID_15M", ""),
    "Min60": os.getenv("CHAT_ID_1H", ""),
    "Hour4": os.getenv("CHAT_ID_4H", ""),
}
# SADECE TP/SL bildirimi gidecek ayrı gruplar
TPSL_CHATS = {
    "Min15": os.getenv("TPSL_CHAT_ID_15M", ""),
    "Min60": os.getenv("TPSL_CHAT_ID_1H", ""),
    "Hour4": os.getenv("TPSL_CHAT_ID_4H", ""),
}
# True  -> TP/SL hem ayrı TP/SL grubuna hem sinyal grubuna gider
# False -> TP/SL sadece ayrı TP/SL grubuna gider (o grup tanımlı değilse sinyal grubuna düşer)
TPSL_ALSO_TO_SIGNAL_GROUP = os.getenv("TPSL_ALSO_TO_SIGNAL_GROUP", "true").lower() in ("1", "true", "yes", "evet")


def signal_chat(tf=None):
    tf = tf or TIMEFRAME
    return os.getenv("TELEGRAM_CHAT_ID", "") or SIGNAL_CHATS.get(tf, "")


def tpsl_targets(tf):
    """TP/SL mesajının gideceği sohbetler (tekrarsız)."""
    hedef = []
    ayri, ana = TPSL_CHATS.get(tf, ""), SIGNAL_CHATS.get(tf, "")
    if ayri: hedef.append(ayri)
    if ana and (TPSL_ALSO_TO_SIGNAL_GROUP or not ayri): hedef.append(ana)
    return list(dict.fromkeys(hedef))


# ===== DOSYALAR =====
SIGNALS_FILE  = os.getenv("SIGNALS_FILE", "signals.json")
OI_CACHE_FILE = os.getenv("OI_CACHE_FILE", "oi_cache.json")
SIGNAL_KEEP_DAYS = 7          # signals.json'da bu kadar gün geçmiş tutulur

# ===== AYNI SİNYALİ TEKRARLAMAMA =====
# Aynı coin + yön + zaman diliminde bir sinyal "açık" olduğu sürece yenisi gönderilmez.
# Sinyal şu durumlarda kapanır: SL, TP3, ya da aşağıdaki süre dolunca (TP/SL gelmese bile).
SIGNAL_TTL_HOURS = {"Min15": 6, "Min60": 24, "Hour4": 72}
# SL/TP3 ile kapandıktan sonra aynı yönde yeniden sinyal için beklenecek süre (dk). 0 = bekleme yok.
COOLDOWN_AFTER_CLOSE_MIN = {"Min15": 15, "Min60": 60, "Hour4": 240}
# True yaparsan ilk TP vurulur vurulmaz aynı sinyal tekrar serbest kalır.
DEDUP_RELEASE_ON_FIRST_TP = False

# ===== GENEL TARAMA AYARLARI =====
CLOSED_CANDLES_ONLY = True   # Göstergeler sadece KAPANMIŞ mumlardan hesaplanır (repaint olmaz)
TREND_FILTER = {"enabled": True, "min_aligned": 2}

MIN_SCORE = 4.0
MIN_DIRECTION_SIGNALS = 5
# Zaman dilimine göre (en az net sinyal sayısı, en az ağırlıklı skor)
SCORE_RULES = {"Min15": (5, 4.0), "Min60": (5, 4.0), "Hour4": (3, 3.0)}

# ===== TP/SL =====
TP_SL = {"tp1_atr_mult": 1.5, "tp2_atr_mult": 3.0, "tp3_atr_mult": 5.0, "sl_atr_mult": 1.5}
# Zaman dilimine göre yüzde sınırları (Min60 senin eski değerlerinle aynı)
TP_SL_PCT = {
    "Min15": {"tp1_min": 0.5, "tp3_min": 1.5, "sl_max": 1.5},
    "Min60": {"tp1_min": 1.0, "tp3_min": 3.0, "sl_max": 3.0},
    "Hour4": {"tp1_min": 2.0, "tp3_min": 6.0, "sl_max": 5.0},
}

# ===== YENİ / DÜZELTİLEN GÖSTERGE EŞİKLERİ =====
ADX_STRONG         = 25      # ADX bunun üstündeyse trend güçlü sayılır (+DI/-DI yönü belirler)
FUNDING_EXTREME    = 0.0003  # %0.03: bunun üstü/altı kalabalık pozisyon (MEXC'de normal seviye ~0.0001)
OI_MIN_CHANGE_PCT  = 1.0     # OI önceki taramaya göre en az %1 artmalı (fiyat yönüyle birlikte okunur)
VWAP_NEUTRAL_PCT   = 0.1     # Fiyat VWAP'a %0.1'den yakınsa nötr
VPVR_NEUTRAL_PCT   = 0.2     # Fiyat POC'a %0.2'den yakınsa nötr

INDICATOR_WEIGHTS = {
    "Supertrend": 2.0, "Ichimoku": 2.0, "EMA": 2.0, "ADX": 1.5, "SMC": 1.5,
    "MACD": 1.5, "RSI": 1.5, "CMF": 1.5, "Funding": 1.0, "OI": 1.0,
    "WaveTrend": 1.0, "CCI": 1.0, "W%R": 1.0, "Donchian": 1.0, "VWAP": 1.0,
    "BB%": 0.5, "Fib": 0.5, "Squeeze": 0.5, "VPVR": 0.5, "ATR%": 0.0,
}

TF_SECONDS = {"Min15": 900, "Min60": 3600, "Hour4": 14400}

# min_candles 100: Ichimoku (52+26 mum) güvenle hesaplanabilsin diye artırıldı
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
    """Küçük coinler için dinamik format"""
    if price >= 1000: return f"{price:,.2f}"
    if price >= 1: return f"{price:.4f}"
    if price >= 0.01: return f"{price:.5f}"
    if price >= 0.0001: return f"{price:.6f}"
    return f"{price:.8f}"


# ============================================================
# SİNYAL DEPOSU (signals.json) - scanner ve tracker ortak kullanır
# ============================================================
TS_FMT = "%Y-%m-%d %H:%M:%S"


def utcnow():
    return datetime.now(timezone.utc)


def ts_str(dt=None):
    return (dt or utcnow()).strftime(TS_FMT)


def parse_ts(s):
    return datetime.strptime(s, TS_FMT).replace(tzinfo=timezone.utc)


class FileLock:
    """Scanner ve tracker aynı anda signals.json yazmasın diye basit kilit."""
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
                    if time.time() - os.path.getmtime(self.path) > 60:   # takılı kalmış kilit
                        os.remove(self.path); continue
                except OSError:
                    pass
                if time.time() - t0 > self.timeout:
                    return self                                             # kilitsiz devam et
                time.sleep(0.2)

    def __exit__(self, *a):
        if self.fd is not None:
            try: os.close(self.fd); os.remove(self.path)
            except OSError: pass


def load_signals():
    if not os.path.exists(SIGNALS_FILE): return []
    try:
        with open(SIGNALS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return []
    for s in data:   # eski kayıtlara id ver
        s.setdefault("id", f"{s.get('symbol')}|{s.get('direction')}|{s.get('timeframe')}|{s.get('time')}")
        s.setdefault("notified", {"tp1": False, "tp2": False, "tp3": False, "sl": False})
    return data


def write_signals(data):
    tmp = SIGNALS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SIGNALS_FILE)       # yarım yazılmış dosya kalmasın


def is_closed(s):
    """Tracker için: bu sinyal artık takip edilmesin mi?"""
    if s.get("status") in ("tp3", "sl", "expired"): return True
    n = s.get("notified", {})
    return bool(n.get("sl") or n.get("tp3"))


def blocks_new_signal(s, now=None):
    """Bu kayıt, aynı coin/yön/TF için yeni sinyal göndermeyi engelliyor mu?"""
    now = now or utcnow()
    tf = s.get("timeframe")
    n = s.get("notified", {})
    if s.get("status") == "expired":
        return False
    if is_closed(s):
        bekle = timedelta(minutes=COOLDOWN_AFTER_CLOSE_MIN.get(tf, 0))
        kapanis = parse_ts(s.get("closed_at") or s["time"])
        return now - kapanis < bekle
    if DEDUP_RELEASE_ON_FIRST_TP and (n.get("tp1") or n.get("tp2")):
        return False
    return now - parse_ts(s["time"]) < timedelta(hours=SIGNAL_TTL_HOURS.get(tf, 24))


def is_blocked(signals, symbol, direction, tf, now=None):
    return any(s.get("symbol") == symbol and s.get("direction") == direction and s.get("timeframe") == tf
               and blocks_new_signal(s, now) for s in signals)


def append_signals(new_records):
    """Scanner: yeni sinyalleri ekler (kilit altında, eskileri temizler)."""
    with FileLock(SIGNALS_FILE + ".lock"):
        data = load_signals() + new_records
        cutoff = ts_str(utcnow() - timedelta(days=SIGNAL_KEEP_DAYS))
        data = [s for s in data if s.get("time", "") >= cutoff]
        write_signals(data)
    return len(data)


def apply_changes(changes):
    """Tracker: {id: {alan: değer}} değişikliklerini güncel dosyaya işler."""
    if not changes: return
    with FileLock(SIGNALS_FILE + ".lock"):
        data = load_signals()
        for s in data:
            if s["id"] in changes: s.update(changes[s["id"]])
        write_signals(data)
