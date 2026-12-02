import os
import json
import logging
import requests
from datetime import datetime

from telegram import Bot
from telegram.constants import ParseMode
from telegram.error import TelegramError

# ===== AYARLAR =====
TELEGRAM_TOKEN       = os.getenv("TELEGRAM_TOKEN", "")
CHAT_ID_15M          = os.getenv("CHAT_ID_15M", "")
CHAT_ID_1H           = os.getenv("CHAT_ID_1H", "")
CHAT_ID_4H           = os.getenv("CHAT_ID_4H", "")
SIGNALS_FILE         = "signals.json"

MEXC_BASE = "https://contract.mexc.com"
HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger(__name__)

def get_current_price(symbol):
    try:
        url = f"{MEXC_BASE}/api/v1/contract/ticker?symbol={symbol}_USDT"
        r = requests.get(url, headers=HEADERS, timeout=10)
        if r.status_code != 200: return None
        data = r.json().get("data", {})
        price = data.get("lastPrice")
        return float(price) if price else None
    except: return None

def check_signal(signal, current_price):
    direction = signal["direction"]
    notified = signal["notified"]
    updates = []

    # Eğer TP'lerden herhangi biri vurulmuşsa, SL'yi iptal et (False yap ki bir daha bakmasın)
    # Ancak kullanıcı kademeli çıkış yapıyorsa diye TP'lerin hepsi vurulana kadar bekleyebiliriz.
    # En güvenlisi: Herhangi bir TP vurulduysa SL'yi iptal et.
    tp_hit = notified["tp1"] or notified["tp2"] or notified["tp3"]

    if direction == "long":
        if not notified["tp1"] and current_price >= signal["tp1"]: 
            updates.append(("tp1", signal["tp1"])); notified["tp1"] = True; tp_hit = True
        if not notified["tp2"] and current_price >= signal["tp2"]: 
            updates.append(("tp2", signal["tp2"])); notified["tp2"] = True; tp_hit = True
        if not notified["tp3"] and current_price >= signal["tp3"]: 
            updates.append(("tp3", signal["tp3"])); notified["tp3"] = True; tp_hit = True
        
        # Eğer TP vurulmadıysa SL kontrolü yap
        if not notified["sl"] and current_price <= signal["sl"] and not tp_hit: 
            updates.append(("sl", signal["sl"])); notified["sl"] = True
            
    else: # SHORT
        if not notified["tp1"] and current_price <= signal["tp1"]: 
            updates.append(("tp1", signal["tp1"])); notified["tp1"] = True; tp_hit = True
        if not notified["tp2"] and current_price <= signal["tp2"]: 
            updates.append(("tp2", signal["tp2"])); notified["tp2"] = True; tp_hit = True
        if not notified["tp3"] and current_price <= signal["tp3"]: 
            updates.append(("tp3", signal["tp3"])); notified["tp3"] = True; tp_hit = True
        
        # Eğer TP vurulmadıysa SL kontrolü yap
        if not notified["sl"] and current_price >= signal["sl"] and not tp_hit: 
            updates.append(("sl", signal["sl"])); notified["sl"] = True

    return updates

def format_message(signal, update_type, hit_price, current_price):
    symbol = signal["symbol"]
    direction = signal["direction"]
    tf = signal["timeframe"]
    entry = signal["entry"]

    if update_type == "sl":
        emoji = "🛑"; label = "SL (Stop-Loss)"; color = "🔴"
        # SL durumunda yüzde hesabı (Zarar)
        pct = ((entry - hit_price) / entry * 100) if direction == "long" else ((hit_price - entry) / entry * 100)
    else:
        emoji = "✅"; label = f"{update_type.upper()} (Take-Profit)"; color = "🟢"
        # TP durumunda yüzde hesabı (Kâr)
        pct = ((hit_price - entry) / entry * 100) if direction == "long" else ((entry - hit_price) / entry * 100)

    dir_arrow = "🚀 LONG" if direction == "long" else "🔻 SHORT"
    
    # Yüzde formatı (SL ise başına eksi koy)
    pct_str = f"-{abs(pct):.2f}%" if update_type == "sl" else f"+{abs(pct):.2f}%"

    return (
        f"{emoji} *{symbol}* sinyali {label} tetiklendi!\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{color} Yön: `{dir_arrow}` | TF: `{tf}`\n"
        f"📥 Giriş: `${entry:.6f}`\n"
        f"🎯 Hedef: `${hit_price:.6f}` ({pct_str})\n"
        f"💵 Şu anki fiyat: `${current_price:.6f}`\n"
        f"🕐 Sinyal zamanı: `{signal['time']}`"
    )

async def main():
    if not TELEGRAM_TOKEN:
        log.error("TELEGRAM_TOKEN eksik!"); return

    if not os.path.exists(SIGNALS_FILE):
        log.warning("signals.json bulunamadı."); return

    with open(SIGNALS_FILE, "r", encoding="utf-8") as f:
        signals = json.load(f)

    if not signals: return
    bot = Bot(token=TELEGRAM_TOKEN)
    changed = False

    for signal in signals:
        if all(signal["notified"].values()): continue

        current_price = get_current_price(signal["symbol"])
        if current_price is None: continue

        # ===== HANGİ GRUBA GİDECEĞİNİ BELİRLE =====
        tf = signal["timeframe"]
        target_chat_id = None
        if tf == "Min15": target_chat_id = CHAT_ID_15M
        elif tf == "Min60": target_chat_id = CHAT_ID_1H
        elif tf == "Hour4": target_chat_id = CHAT_ID_4H

        if not target_chat_id:
            continue

        updates = check_signal(signal, current_price)
        for update_type, hit_price in updates:
            msg = format_message(signal, update_type, hit_price, current_price)
            try:
                await bot.send_message(chat_id=target_chat_id, text=msg, parse_mode=ParseMode.MARKDOWN)
                log.info(f"✓ {signal['symbol']} {update_type} ({tf}) bildirildi")
            except TelegramError as e:
                log.error(f"Telegram hatası ({tf}): {e}")
            changed = True

    if changed:
        with open(SIGNALS_FILE, "w", encoding="utf-8") as f:
            json.dump(signals, f, ensure_ascii=False, indent=2)
        log.info("signals.json güncellendi")

if __name__ == "__main__":
    import asyncio
    asyncio.run(main())
