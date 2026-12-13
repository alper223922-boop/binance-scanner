# -*- coding: utf-8 -*-
"""
TP/SL Tracker - signals.json'daki açık sinyalleri izler, TP/SL vurulunca Telegram'a bildirir.
- TP/SL mesajı ayrı "sadece TP/SL" grubuna (ve istenirse sinyal grubuna) gider.
- SL veya TP3 ile (ya da süre dolunca) sinyal kapanır; scanner bu sinyali bir daha tekrarlamaz/serbest bırakır.
Tüm ayarlar config.py içindedir.
"""
import asyncio
import logging
from datetime import timedelta

import requests
from telegram import Bot
from telegram.constants import ParseMode
from telegram.error import RetryAfter, TelegramError

from config import (
    TELEGRAM_TOKEN, SIGNAL_TTL_HOURS, tpsl_targets, load_signals, apply_changes,
    is_closed, utcnow, ts_str, parse_ts, format_price,
)

MEXC_BASE = "https://contract.mexc.com"
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)


# ===== FİYATLAR =====
def get_all_prices():
    """Tek istekte tüm son fiyatlar: {'BTC': 65000.0, ...}"""
    try:
        r = requests.get(f"{MEXC_BASE}/api/v1/contract/ticker", headers=HEADERS, timeout=15)
        r.raise_for_status()
        data = r.json().get("data", [])
        if isinstance(data, dict): data = [data]
        return {d["symbol"].replace("_USDT", ""): float(d["lastPrice"]) for d in data if d.get("symbol") and d.get("lastPrice")}
    except Exception as e:
        log.warning(f"Toplu fiyat alınamadı: {e}"); return {}


def get_current_price(symbol):
    try:
        r = requests.get(f"{MEXC_BASE}/api/v1/contract/ticker?symbol={symbol}_USDT", headers=HEADERS, timeout=10)
        if r.status_code != 200: return None
        price = r.json().get("data", {}).get("lastPrice")
        return float(price) if price else None
    except Exception: return None


# ===== TP / SL KONTROLÜ =====
def check_signal(signal, price):
    """Vurulan seviyeleri döndürür (kaydı DEĞİŞTİRMEZ; işaretleme gönderim başarılı olunca yapılır).
    Herhangi bir TP vurulduysa SL artık geçerli sayılmaz."""
    n = signal["notified"]; d = signal["direction"]; ups = []
    reached = (lambda lvl: price >= lvl) if d == "long" else (lambda lvl: price <= lvl)
    for k in ("tp1", "tp2", "tp3"):
        if not n.get(k) and reached(signal[k]): ups.append((k, signal[k]))
    tp_hit = bool(ups) or any(n.get(k) for k in ("tp1", "tp2", "tp3"))
    sl_hit = price <= signal["sl"] if d == "long" else price >= signal["sl"]
    if not n.get("sl") and sl_hit and not tp_hit: ups.append(("sl", signal["sl"]))
    return ups


def fmt_duration(td):
    m = int(td.total_seconds() // 60)
    if m < 60: return f"{m} dk"
    h, m = divmod(m, 60)
    if h < 24: return f"{h} sa {m} dk"
    d, h = divmod(h, 24)
    return f"{d} gün {h} sa"


def format_message(signal, update_type, hit_price, current_price, notified_after):
    symbol, direction, tf, entry = signal["symbol"], signal["direction"], signal["timeframe"], signal["entry"]
    if update_type == "sl":
        emoji, label, color = "🛑", "SL (Stop-Loss)", "🔴"
        pct = ((entry - hit_price) / entry * 100) if direction == "long" else ((hit_price - entry) / entry * 100)
        pct_str = f"-{abs(pct):.2f}%"
        durum = "❌ Sinyal kapandı (SL)"
    else:
        emoji, label, color = "✅", f"{update_type.upper()} (Take-Profit)", "🟢"
        pct = ((hit_price - entry) / entry * 100) if direction == "long" else ((entry - hit_price) / entry * 100)
        pct_str = f"+{abs(pct):.2f}%"
        prog = " ".join(f"{k.upper()} {'✅' if notified_after.get(k) else '⬜'}" for k in ("tp1", "tp2", "tp3"))
        durum = "🏁 Sinyal tamamlandı (TP3)" if update_type == "tp3" else f"📊 {prog}"
    dir_arrow = "🚀 LONG" if direction == "long" else "🔻 SHORT"
    gecen = fmt_duration(utcnow() - parse_ts(signal["time"]))
    return (
        f"{emoji} *{symbol}* sinyali {label} tetiklendi!\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{color} Yön: `{dir_arrow}` | TF: `{tf}`\n"
        f"📥 Giriş: `${format_price(entry)}`\n"
        f"🎯 Hedef: `${format_price(hit_price)}` ({pct_str})\n"
        f"💵 Şu anki fiyat: `${format_price(current_price)}`\n"
        f"⏱ Geçen süre: `{gecen}`\n"
        f"{durum}\n"
        f"🕐 Sinyal zamanı: `{signal['time']} UTC`"
    )


async def send_one(bot, chat_id, text):
    for _ in range(3):
        try:
            await bot.send_message(chat_id=chat_id, text=text, parse_mode=ParseMode.MARKDOWN); return True
        except RetryAfter as e:
            ra = e.retry_after; ra = ra.total_seconds() if hasattr(ra, "total_seconds") else ra
            log.warning(f"Flood control, {ra} sn bekleniyor"); await asyncio.sleep(ra + 1)
        except TelegramError as e:
            log.error(f"Telegram hatası ({chat_id}): {e}"); return False
    return False


async def send_all(bot, targets, text):
    """Hedeflerin EN AZ BİRİNE gittiyse True."""
    ok = False
    for t in targets:
        if await send_one(bot, t, text): ok = True
        await asyncio.sleep(1)
    return ok


async def main():
    if not TELEGRAM_TOKEN:
        log.error("TELEGRAM_TOKEN eksik!"); return

    signals = [s for s in load_signals() if not is_closed(s)]
    if not signals:
        log.info("Takip edilecek açık sinyal yok."); return

    prices = get_all_prices()
    bot = Bot(token=TELEGRAM_TOKEN)
    now = utcnow()
    changes = {}

    for s in signals:
        tf = s["timeframe"]

        # Süresi dolan sinyal sessizce kapatılır (scanner artık yenisini gönderebilir)
        if now - parse_ts(s["time"]) > timedelta(hours=SIGNAL_TTL_HOURS.get(tf, 24)):
            changes[s["id"]] = {"status": "expired", "closed_at": ts_str(now)}
            log.info(f"⌛ {s['symbol']} {tf} süresi doldu, kapatıldı"); continue

        targets = tpsl_targets(tf)
        if not targets: continue

        price = prices.get(s["symbol"]) or get_current_price(s["symbol"])
        if price is None: continue

        updates = check_signal(s, price)
        if not updates: continue

        n = dict(s["notified"]); status = s.get("status", "open"); closed_at = None
        for typ, hit in updates:
            after = {**n, typ: True}
            if not await send_all(bot, targets, format_message(s, typ, hit, price, after)):
                break                       # gönderilemedi -> işaretleme, bir sonraki çalışmada tekrar denenir
            n[typ] = True
            log.info(f"✓ {s['symbol']} {typ} ({tf}) bildirildi")
            if typ in ("sl", "tp3"): status, closed_at = typ, ts_str(now)
            else: status = typ
        if n != s["notified"]:
            changes[s["id"]] = {"notified": n, "status": status, **({"closed_at": closed_at} if closed_at else {})}

    if changes:
        apply_changes(changes)
        log.info(f"signals.json güncellendi ({len(changes)} sinyal)")


if __name__ == "__main__":
    asyncio.run(main())
