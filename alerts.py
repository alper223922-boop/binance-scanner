# -*- coding: utf-8 -*-
"""
Piyasa Uyarıları: Tüm USDT paritelerini tarar, ani hareket/dönüş ve delta uyuşmazlığı olanları
15m grubuna (ALERT_CHAT_ID) gönderir. Scanner mantığına dokunmaz.
"""
import asyncio
import json
import logging
import os
import time
import requests
import pandas as pd
import numpy as np
from telegram import Bot
from telegram.constants import ParseMode
from telegram.error import RetryAfter, TelegramError

from config import (
    TELEGRAM_TOKEN, ALERT_CHAT_ID, ALERT_STATE_FILE, ALERT_COOLDOWN_MIN,
    ALERT_MIN_VOLUME_USDT, ALERT_MAX_SYMBOLS,
    TIMEFRAME, get_tf_params, EXHAUSTION, DELTA, format_price,
)

MEXC_BASE = "https://contract.mexc.com"
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

# ===== DURUM (spam önleme) =====
def load_state():
    if not os.path.exists(ALERT_STATE_FILE): return {}
    try:
        with open(ALERT_STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def save_state(state):
    tmp = ALERT_STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, ALERT_STATE_FILE)

# ===== MEXC API =====
def get_symbols():
    try:
        r = requests.get(f"{MEXC_BASE}/api/v1/contract/detail", headers=HEADERS, timeout=10)
        r.raise_for_status()
        data = r.json().get("data", [])
        return [d["symbol"] for d in data if d.get("settleCoin") == "USDT" and d.get("state") == 0]
    except Exception as e:
        log.error(f"Sembol listesi hatası: {e}"); return []

def get_all_tickers():
    try:
        r = requests.get(f"{MEXC_BASE}/api/v1/contract/ticker", headers=HEADERS, timeout=15)
        r.raise_for_status()
        data = r.json().get("data", [])
        if isinstance(data, dict): data = [data]
        return {d["symbol"]: d for d in data if d.get("symbol")}
    except Exception as e:
        log.warning(f"Toplu ticker alınamadı: {e}"); return {}

def get_klines(symbol, interval="Min60", limit=120):
    url = f"{MEXC_BASE}/api/v1/contract/kline/{symbol}"
    try:
        r = requests.get(url, headers=HEADERS,
                         params={"interval": interval, "limit": limit}, timeout=10)
        if r.status_code != 200: return None
        raw = r.json().get("data", {})
        if not raw: return None
        df = pd.DataFrame({
            "open":  pd.to_numeric(raw.get("open", []),  errors="coerce"),
            "close": pd.to_numeric(raw.get("close", []), errors="coerce"),
            "high":  pd.to_numeric(raw.get("high", []), errors="coerce"),
            "low":   pd.to_numeric(raw.get("low", []),   errors="coerce"),
            "vol":   pd.to_numeric(raw.get("vol", []),   errors="coerce"),
        })
        tb = raw.get("takerBuyBase") or raw.get("taker_buy_base")
        if tb is not None:
            df["taker_buy"] = pd.to_numeric(tb, errors="coerce")
        return df.dropna().reset_index(drop=True)
    except Exception as e:
        log.debug(f"{symbol} kline hatası: {e}")
        return None

def calc_rsi(close, p=14):
    d = close.diff()
    g = d.clip(lower=0).rolling(p).mean()
    l = (-d.clip(upper=0)).rolling(p).mean()
    return 100 - (100 / (1 + g / (l + 1e-10)))

# ===== EXHAUSTION (Dönüş) TESPİTİ =====
def detect_exhaustion(df):
    if len(df) < 30: return None, []
    p = get_tf_params()
    close, high, low, vol = df["close"], df["high"], df["low"], df["vol"]

    rsi = calc_rsi(close, p["rsi_p"]).iloc[-1]
    vol_sma = vol.rolling(20).mean().iloc[-1]
    vol_now = vol.iloc[-1]
    vol_spike = vol_now > vol_sma * EXHAUSTION["vol_spike_mult"]

    total = high.iloc[-1] - low.iloc[-1] + 1e-10
    upper_wick = (high.iloc[-1] - max(close.iloc[-1], df["open"].iloc[-1])) / total
    lower_wick = (min(close.iloc[-1], df["open"].iloc[-1]) - low.iloc[-1]) / total

    reasons = []
    direction = None

    if rsi >= EXHAUSTION["rsi_overbought"]:
        reasons.append(f"RSI={rsi:.0f} aşırı alım")
    if vol_spike:
        reasons.append(f"Hacim {vol_now/vol_sma:.1f}x ortalama")
    if upper_wick >= EXHAUSTION["wick_ratio"]:
        reasons.append(f"Üst fitil %{upper_wick*100:.0f}")

    if (rsi >= EXHAUSTION["rsi_overbought"] or upper_wick >= EXHAUSTION["wick_ratio"]) and vol_spike:
        direction = "short"
    elif (rsi <= EXHAUSTION["rsi_oversold"] or lower_wick >= EXHAUSTION["wick_ratio"]) and vol_spike:
        direction = "long"
        reasons = []
        if rsi <= EXHAUSTION["rsi_oversold"]:
            reasons.append(f"RSI={rsi:.0f} aşırı satım")
        if vol_spike:
            reasons.append(f"Hacim {vol_now/vol_sma:.1f}x ortalama")
        if lower_wick >= EXHAUSTION["wick_ratio"]:
            reasons.append(f"Alt fitil %{lower_wick*100:.0f}")

    if direction and len(reasons) >= EXHAUSTION["min_confirmations"]:
        return direction, reasons
    return None, []

# ===== DELTA / HACİM DENGESİ =====
def detect_delta_divergence(df):
    if "taker_buy" not in df.columns or len(df) < 10:
        return None
    close = df["close"]; tb = df["taker_buy"]; vol = df["vol"]
    delta = tb - (vol - tb)
    delta_pct = delta / (vol + 1e-10)
    look = DELTA["lookback"]

    if close.iloc[-1] > close.iloc[-1 - look] and delta_pct.iloc[-look:].mean() < -DELTA["min_delta_pct"]:
        return "short", f"Fiyat yükseliyor ama delta negatif ({delta_pct.iloc[-look:].mean():.2f})"
    if close.iloc[-1] < close.iloc[-1 - look] and delta_pct.iloc[-look:].mean() > DELTA["min_delta_pct"]:
        return "long", f"Fiyat düşüyor ama delta pozitif ({delta_pct.iloc[-look:].mean():.2f})"
    return None

# ===== MESAJ =====
def fmt_alert(symbol, direction, reasons, price, tf):
    emoji = "⚠️" if direction == "short" else "🔔"
    yon = "DÖNÜŞ AŞAĞI (SHORT)" if direction == "short" else "DÖNÜŞ YUKARI (LONG)"
    return (
        f"{emoji} *{symbol.replace('_USDT','')}* — {yon}\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⏱ TF: `{tf}` | Fiyat: `${format_price(price)}`\n"
        f"📋 Sebep: {', '.join(reasons)}\n"
        f"🔔 Bu bir *uyarıdır*, sinyal değildir. Kendi analizini yap."
    )

async def send_one(bot, chat_id, text):
    for _ in range(3):
        try:
            await bot.send_message(chat_id=chat_id, text=text, parse_mode=ParseMode.MARKDOWN)
            return True
        except RetryAfter as e:
            ra = e.retry_after
            ra = ra.total_seconds() if hasattr(ra, "total_seconds") else ra
            log.warning(f"Flood control, {ra} sn bekleniyor")
            await asyncio.sleep(ra + 1)
        except TelegramError as e:
            log.error(f"Telegram hatası ({chat_id}): {e}")
            return False
    return False

async def main():
    if not TELEGRAM_TOKEN or not ALERT_CHAT_ID:
        log.error("TELEGRAM_TOKEN veya ALERT_CHAT_ID eksik!"); return

    symbols = get_symbols()
    if not symbols:
        log.error("Sembol listesi alınamadı"); return
    tickers = get_all_tickers()

    # Likiditeye göre filtrele ve en yüksek hacimlileri al
    liquid = []
    for sym in symbols:
        t = tickers.get(sym)
        if not t: continue
        vol = float(t.get("amount24", 0) or 0)
        if vol >= ALERT_MIN_VOLUME_USDT:
            liquid.append((sym, vol))
    liquid.sort(key=lambda x: x[1], reverse=True)
    liquid = liquid[:ALERT_MAX_SYMBOLS]
    log.info(f"Uyarı için {len(liquid)} coin taranacak (min hacim {ALERT_MIN_VOLUME_USDT/1e6:.1f}M$)")

    bot = Bot(token=TELEGRAM_TOKEN)
    state = load_state()
    now_ts = time.time()
    changed = False
    sent = 0

    for sym, _ in liquid:
        df = get_klines(sym, TIMEFRAME, 120)
        if df is None or len(df) < 31: continue
        price = float(df["close"].iloc[-1])
        df = df.iloc[:-1]  # oluşmakta olan mumu analiz dışı bırak

        direction, reasons = detect_exhaustion(df)
        if not direction:
            res = detect_delta_divergence(df)
            if res:
                direction, reason = res
                reasons = [reason]

        if not direction: continue

        key = f"{sym}|{direction}"
        if now_ts - state.get(key, 0) < ALERT_COOLDOWN_MIN * 60:
            continue

        msg = fmt_alert(sym, direction, reasons, price, TIMEFRAME)
        if await send_one(bot, ALERT_CHAT_ID, msg):
            state[key] = now_ts
            changed = True
            sent += 1
            log.info(f"Uyarı gönderildi: {sym} {direction}")
        await asyncio.sleep(1.2)

        # Flood'a takılmamak için en fazla 15 uyarı gönder
        if sent >= 15:
            log.info("Uyarı limiti 15'e ulaşıldı, bu taramada daha fazla gönderilmeyecek.")
            break

    if changed:
        save_state(state)

if __name__ == "__main__":
    asyncio.run(main())
