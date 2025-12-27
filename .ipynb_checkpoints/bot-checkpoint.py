from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationBuilder, MessageHandler, CommandHandler, ContextTypes, filters
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from dotenv import load_dotenv
import requests
import os

load_dotenv()

TOKEN = os.getenv("TELEGRAM_TOKEN")
PEXELS_KEY = os.getenv("PEXELS_KEY")

# print("Unsplash:", bool(UNSPLASH_KEY))
# print("Pexels:", bool(PEXELS_KEY))
# print("Pixabay:", bool(PIXABAY_KEY))
session = requests.Session()

retries = Retry(
    total=3,              
    backoff_factor=0.8,   
    status_forcelist=[429, 500, 502, 503, 504],
    allowed_methods=["GET", "POST"],
    raise_on_status=False
)

adapter = HTTPAdapter(max_retries=retries)
session.mount("https://", adapter)
session.mount("http://", adapter)


def search_pexels(query: str, limit: int = 5): 
    url = "https://api.pexels.com/v1/search" 
    headers = {"Authorization": PEXELS_KEY} 
    params = {"query": query, "per_page": limit}
    r = session.get(url, headers=headers, params=params, timeout=15)
    r.raise_for_status() 
    data = r.json() 
    
    out = []
    for img in data.get("photos", [])[:limit]:
        out.append({
            "image_url": img["src"]["large"],
            "page_url": img["url"],
            "author": img["photographer"],
            "source": "Pexels",
        })
    return out

def search_commons(query: str, limit: int = 5):

    print(f"[commons] start search, query='{query}', limit={limit}")
    url = "https://commons.wikimedia.org/w/api.php"
    headers = {
        "User-Agent": "TelegramImageBot/1.0 (contact: your_email@example.com)",
        "Accept": "application/json",
    }
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": query,
        "gsrlimit": limit,
        "prop": "info|imageinfo",
        "inprop": "url",
        "iiprop": "url|extmetadata",
        "iiurlwidth": 1280,
    }
    try:
        r = session.get(url, headers=headers, params=params, timeout=20)
        r.raise_for_status()
    except Exception as e:
        print(f"[commons] request failed: {e}")
        return []
    try:
        data = r.json()
    except Exception as e:
        print(f"[commons] JSON decode failed: {e}")
        return []

    pages = data.get("query", {}).get("pages", {})
    out = []
    for page in pages.values():
        imageinfo = page.get("imageinfo")
        if not imageinfo:
            continue
        info = imageinfo[0]
        meta = info.get("extmetadata", {})

        license_name = meta.get("LicenseShortName", {}).get("value", "")
        artist = meta.get("Artist", {}).get("value", "Unknown")
        if "CC" not in license_name and "Public" not in license_name:
            continue
        out.append({
            "image_url": info.get("thumburl") or info.get("url"),
            "page_url": page.get("canonicalurl"),
            "author": artist,
            "source": "Wikimedia Commons",
            "license": license_name,
        })

    return out


def search_image(query: str, limit: int=5): 
    engines = (search_commons,search_pexels)
    all_results = []
    for engine in engines: 
        try: 
            results = engine(query,limit=limit) 
            if results: 
                all_results.extend(results) 
        except Exception as e:
            print(f"[engine] {engine.__name__} failed:", e)
            continue
        # except requests.RequestException: 
        #     continue 
        # except Exception: 
        #     continue 
    return all_results[:limit]

# async def echo(update: Update, context: ContextTypes.DEFAULT_TYPE):
#     text = update.message.text
#     await update.message.reply_text(text)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Привет! Я помощник в подборе изображений. Скажи, какая картинка тебе нужна.")


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_text = (update.message.text or "").strip() 
    if not user_text:
        await update.message.reply_text("Напиши запрос текстом 🙂") 
        return 
    results = search_image(user_text,limit=5)
    if not results: 
        await update.message.reply_text("Ничего не нашлось. Попробуй переформулировать запрос.") 
        return 
    for item in results:
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("Источник", url=item["page_url"])]
        ])
        caption = f"Источник: {item['source']}\nАвтор: {item['author']}"
        await update.message.reply_photo(
            photo=item["image_url"],
            caption=caption,
            reply_markup=keyboard
    )

def main():
    app = ApplicationBuilder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    print("Бот запущен. Ctrl+C чтобы остановить.")
    app.run_polling()

if __name__ == "__main__":
    main()