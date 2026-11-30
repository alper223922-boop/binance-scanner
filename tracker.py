"""
TP/SL Takipçisi - Sadece sinyalleri izler, ASLA tarama yapmaz.
Her çalıştığında signals.json'ı okur, MEXC'ten anlık fiyat çeker,
TP veya SL'ye ulaşanları Telegram'a bildirir.
"""

import os
import json
import logging
import requests
from datetime import datetime

from telegram import Bot
from telegram.constants import ParseMode
from telegram.error import TelegramError

TELEGRAM_TOKEN   = os.getenv("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
SIGNALS_FILE     = "signals.json"

MEXC_BASE = "https://contract.mexc.com"
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger(__name__)


def get_current_price(symbol):
    """MEXC'ten anlık fiyat çeker. API anahtarı gerekmez."""
    try:
        url = f"{MEXC_BASE}/api/v1/contract/ticker?symbol={symbol}_USDT"
        r = requests.get(url, headers=HEADERS, timeout=10)
        if r.status_code != 200:
            return None
        data = r.json().get("data", {})
        price = data.get("lastPrice")
        return float(price) if price else None
    except Exception as e:
        log.error(f"{symbol} fiyat hatası: {e}")
        return None


def check_signal(signal, current_price):
    """Bir sinyalin TP/SL durumunu kontrol eder. Yeni tetiklenenleri döner."""
    direction = signal["direction"]
    notified = signal["notified"]
    updates = []

    if direction == "long":
        if not notified["tp1"] and current_price >= signal["tp1"]:
            updates.append(("tp1", signal["tp1"]))
            notified["tp1"] = True
        if not notified["tp2"] and current_price >= signal["tp2"]:
            updates.append(("tp2", signal["tp2"]))
            notified["tp2"] = True
        if not notified["tp3"] and current_price >= signal["tp3"]:
            updates.append(("tp3", signal["tp3"]))
            notified["tp3"] = True
        if not notified["sl"] and current_price <= signal["sl"]:
            updates.append(("sl", signal["sl"]))
            notified["sl"] = True
    else:  # short
        if not notified["tp1"] and current_price <= signal["tp1"]:
            updates.append(("tp1", signal["tp1"]))
            notified["tp1"] = True
        if not notified["tp2"] and current_price <= signal["tp2"]:
            updates.append(("tp2", signal["tp2"]))
            notified["tp2"] = True
        if not notified["tp3"] and current_price <= signal["tp3"]:
            updates.append(("tp3", signal["tp3"]))
            notified["tp3"] = True
        if not notified["sl"] and current_price >= signal["sl"]:
            updates.append(("sl", signal["sl"]))
            notified["sl"] = True

    return updates


def format_message(signal, update_type, hit_price, current_price):
    symbol = signal["symbol"]
    direction = signal["direction"]
    tf = signal["timeframe"]
    entry = signal["entry"]

    if update_type == "sl":
        emoji = "🛑"
        label = "SL (Stop-Loss)"
        color = "🔴"
    else:
        emoji = "✅"
        label = f"{update_type.upper()} (Take-Profit)"
        color = "🟢"

    dir_arrow = "🚀 LONG" if direction == "long" else "🔻 SHORT"

    if direction == "long":
        pct = (hit_price - entry) / entry * 100
    else:
        pct = (entry - hit_price) / entry * 100

    return (
        f"{emoji} *{symbol}* sinyali {label} tetiklendi!\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{color} Yön: `{dir_arrow}` | TF: `{tf}`\n"
        f"📥 Giriş: `${entry:.6f}`\n"
        f"🎯 Hedef: `${hit_price:.6f}` ({pct:+.2f}%)\n"
        f"💵 Şu anki fiyat: `${current_price:.6f}`\n"
        f"🕐 Sinyal zamanı: `{signal['time']}`"
    )


async def main():
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        log.error("TELEGRAM_TOKEN veya TELEGRAM_CHAT_ID eksik!")
        return

    if not os.path.exists(SIGNALS_FILE):
        log.warning(f"{SIGNALS_FILE} bulunamadı, çıkılıyor.")
        return

    with open(SIGNALS_FILE, "r", encoding="utf-8") as f:
        signals = json.load(f)

    if not signals:
        log.info("İzlenecek sinyal yok.")
        return

    log.info(f"{len(signals)} sinyal kontrol edilecek")

    bot = Bot(token=TELEGRAM_TOKEN)
    changed = False

    for signal in signals:
        if all(signal["notified"].values()):
            continue

        current_price = get_current_price(signal["symbol"])
        if current_price is None:
            continue

        updates = check_signal(signal, current_price)
        for update_type, hit_price in updates:
            msg = format_message(signal, update_type, hit_price, current_price)
            try:
                await bot.send_message(
                    chat_id=TELEGRAM_CHAT_ID,
                    text=msg,
                    parse_mode=ParseMode.MARKDOWN
                )
                log.info(f"✓ {signal['symbol']} {update_type} bildirildi")
            except TelegramError as e:
                log.error(f"Telegram hatası: {e}")
                try:
                    plain = msg.replace("*", "").replace("`", "")
                    await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=plain)
                except Exception as e2:
                    log.error(f"Plain de başarısız: {e2}")
            changed = True

    if changed:
        with open(SIGNALS_FILE, "w", encoding="utf-8") as f:
            json.dump(signals, f, ensure_ascii=False, indent=2)
        log.info("signals.json güncellendi")
    else:
        log.info("Değişiklik yok")


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
