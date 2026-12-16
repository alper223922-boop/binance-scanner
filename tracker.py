# -*- coding: utf-8 -*-
import asyncio
import json
import logging
import requests
from datetime import datetime, timezone
from telegram import Bot
from telegram.constants import ParseMode
from config import TELEGRAM_TOKEN, TELEGRAM_CHAT_ID, SIGNALS_FILE, SIGNAL_TTL_HOURS, format_price, utcnow

MEXC_BASE = "https://contract.mexc.com"
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

def get_price(symbol):
    try:
        r = requests.get(f"{MEXC_BASE}/api/v1/contract/ticker?symbol={symbol}_USDT", headers=HEADERS, timeout=10)
        return float(r.json()["data"]["lastPrice"])
    except: return None

def load_signals():
    with open(SIGNALS_FILE, "r", encoding="utf-8") as f: return json.load(f)

def save_signals(data):
    with open(SIGNALS_FILE, "w", encoding="utf-8") as f: json.dump(data, f, ensure_ascii=False, indent=2)

async def main():
    signals = load_signals()
    bot = Bot(token=TELEGRAM_TOKEN)
    changed = False

    for s in signals:
        if s.get("status") in ("sl", "tp3"): continue
        # TTL dolmuş mu?
        t = datetime.strptime(s["time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        if (utcnow() - t).total_seconds() > SIGNAL_TTL_HOURS.get(s["timeframe"], 24) * 3600:
            s["status"] = "expired"; changed = True; continue

        price = get_price(s["symbol"])
        if price is None: continue

        d = s["direction"]; n = s["notified"]
        # TP kontrol
        for tp_key in ["tp1", "tp2", "tp3"]:
            if not n[tp_key]:
                hit = price >= s[tp_key] if d=="long" else price <= s[tp_key]
                if hit:
                    n[tp_key] = True
                    msg = f"✅ *{s['symbol']}* {tp_key.upper()} tetiklendi! ({d.upper()})\nHedef: ${format_price(s[tp_key])}\nŞu an: ${format_price(price)}"
                    await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=msg, parse_mode=ParseMode.MARKDOWN)
                    changed = True
                    if tp_key == "tp3": s["status"] = "tp3"
        # SL kontrol (TP'lerden biri vurulmadıysa)
        if not n["sl"] and not any(n[k] for k in ["tp1","tp2","tp3"]):
            hit = price <= s["sl"] if d=="long" else price >= s["sl"]
            if hit:
                n["sl"] = True; s["status"] = "sl"
                msg = f"🛑 *{s['symbol']}* SL tetiklendi! ({d.upper()})\nSL: ${format_price(s['sl'])}\nŞu an: ${format_price(price)}"
                await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=msg, parse_mode=ParseMode.MARKDOWN)
                changed = True

    if changed: save_signals(signals)

if __name__ == "__main__":
    asyncio.run(main())
