from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationBuilder, MessageHandler, CommandHandler, ContextTypes, filters, CallbackQueryHandler
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from dotenv import load_dotenv
import requests
import re
import os

load_dotenv()

TOKEN = os.getenv("TELEGRAM_TOKEN")
PEXELS_KEY = os.getenv("PEXELS_KEY")
PAGE_SIZE = 5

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

# функция поиска в pexels
def search_pexels(query: str, limit: int = 5,page: int = 0): 
    url = "https://api.pexels.com/v1/search" 
    headers = {"Authorization": PEXELS_KEY} 
    params = {"query": query, "per_page": limit,"page": page + 1,}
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

# функция поиска в openverse
def search_openverse(query: str, limit: int = 5,page: int = 0):
    url = "https://api.openverse.org/v1/images/"
    params = {
        "q": query,
        "page_size": limit,
        "page": page + 1,
    }

    r = session.get(url, params=params, timeout=20)
    r.raise_for_status()
    data = r.json()

    out = []
    for item in data.get("results", [])[:limit]:

        image_url = item.get("url") or item.get("thumbnail") or item.get("detail_url")
        page_url = item.get("foreign_landing_url") or item.get("detail_url")
        author = item.get("creator") or "Unknown"
        license_name = item.get("license") or ""

        if not image_url or not page_url:
            continue

        out.append({
            "image_url": image_url,
            "page_url": page_url,
            "author": author,
            "source": "Openverse",
            "license": license_name,
        })

    return out

# подключение LLM
def make_search_query_local_llm(user_text: str) -> str:

    url = "http://localhost:11434/api/generate"

    prompt = (
        "Convert the user's request into ONE short English search query for stock photos. "
        "Be concrete and visual. Include the word 'photo'. "
        "Return ONLY the query, no explanations.\n"
        f"User: {user_text}"
    )

    payload = {
        "model": "qwen2.5:7b",
        "prompt": prompt,
        "stream": False,
    }

    try:
        r = session.post(url, json=payload, timeout=90)
        r.raise_for_status()
        data = r.json()
        return data.get("response", "").strip() or user_text
    except Exception as e:
        print("[llm] local LLM failed:", e)
        return user_text

# фильтр по уникальным авторам
def filter_unique_authors(results, seen_authors: set, limit: int):
    out = []
    for item in results:
        author = (item.get("author") or "").strip().lower()
        if not author:
            author = "unknown"

        if author in seen_authors:
            continue

        seen_authors.add(author)
        out.append(item)

        if len(out) >= limit:
            break

    return out

# функция аггрегатор источников
def search_image(query: str, limit: int=5): 
    engines = (search_openverse,search_pexels)
    all_results = []
    for engine in engines: 
        try: 
            results = engine(query,limit=limit) 
            if results: 
                all_results.extend(results) 
        except Exception as e:
            print(f"[engine] {engine.__name__} failed:", e)
            continue
    return all_results[:limit]

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Привет! Я помощник в подборе изображений. Скажи, какая картинка тебе нужна.")


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    print("INCOMING:", update.effective_user.id, update.message.text)
    user_text = (update.message.text or "").strip()
    if not user_text:
        await update.message.reply_text("Напиши запрос текстом 🙃")
        return

    context.user_data["last_query_raw"] = user_text
    context.user_data["seen_authors"] = set()
    context.user_data["page"] = 0
    context.user_data.pop("search_query", None)

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("Pexels", callback_data="src:pexels"),
            InlineKeyboardButton("Openverse", callback_data="src:openverse"),
        ],
        [
            InlineKeyboardButton("Все источники", callback_data="src:all"),
        ],
    ])

    await update.message.reply_text(
        f"Ок, что ищем: «{user_text}»\nВыбери источник:",
        reply_markup=keyboard
    )

# выбор источника и кнопка "ещё"
async def handle_source_choice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cq = update.callback_query
    await cq.answer()

    source = cq.data.split(":", 1)[1]
    raw_query = context.user_data.get("last_query_raw", "")

    context.user_data["source"] = source
    context.user_data["page"] = 0
    # context.user_data["seen_authors"] = set()

    if not raw_query:
        await cq.edit_message_text("Запрос потерялся 🙃 Напиши его ещё раз.")
        return

    search_query = make_search_query_local_llm(raw_query)
    print("[llm] search_query:", search_query)

    if source == "pexels":
        results = search_pexels(search_query, limit=5)
    elif source == "openverse":
        results = search_openverse(search_query, limit=5)
    else:
        results = search_image(search_query, limit=5)

    if not results:
        await cq.edit_message_text("Ничего не нашлось. Попробуй переформулировать запрос.")
        return

    await cq.edit_message_text(f"Нашлись варианты для вашего запроса: «{raw_query}»")

    seen = context.user_data.get("seen_authors", set())
    results = filter_unique_authors(results, seen, limit=5)
    context.user_data["seen_authors"] = seen

    for item in results:
        page_url = item.get("page_url")
        keyboard = None
        if page_url:
            keyboard = InlineKeyboardMarkup([
                [InlineKeyboardButton("Источник", url=page_url)]
            ])

        caption = f"Источник: {item.get('source','')}\nАвтор: {item.get('author','')}"
        await cq.message.reply_photo(
            photo=item["image_url"],
            caption=caption,
            reply_markup=keyboard
        )
    keyboard_more = InlineKeyboardMarkup([
    [InlineKeyboardButton("Ещё", callback_data="more")]
    ])

    await cq.message.reply_text(
    "Показать ещё варианты?",
    reply_markup=keyboard_more
    )

async def handle_more(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cq = update.callback_query
    await cq.answer()

    raw_query = context.user_data.get("last_query_raw")
    source = context.user_data.get("source")
    page = context.user_data.get("page", 0) + 1

    context.user_data["page"] = page

    if not raw_query or not source:
        await cq.edit_message_text("Контекст потерялся 😕 Напиши запрос заново.")
        return

    search_query = make_search_query_local_llm(raw_query)
    print(f"[llm] page {page}, query:", search_query)

    if source == "pexels":
        results = search_pexels(search_query, limit=5, page=page)
    elif source == "openverse":
        results = search_openverse(search_query, limit=5, page=page)
    else:
        results = search_image(search_query, limit=5)

    if not results:
        await cq.edit_message_text("Больше ничего не нашлось 🙃")
        return

    seen = context.user_data.get("seen_authors", set())
    results = filter_unique_authors(results, seen, limit=5)
    context.user_data["seen_authors"] = seen
    
    for item in results:
        page_url = item.get("page_url")
        keyboard = None
        if page_url:
            keyboard = InlineKeyboardMarkup([
                [InlineKeyboardButton("Источник", url=page_url)]
            ])

        caption = f"Источник: {item.get('source','')}\nАвтор: {item.get('author','')}"
        await cq.message.reply_photo(
            photo=item["image_url"],
            caption=caption,
            reply_markup=keyboard
        )

def main():
    app = ApplicationBuilder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_handler(CallbackQueryHandler(handle_source_choice, pattern="^src:"))
    app.add_handler(CallbackQueryHandler(handle_more,pattern="^more$"))
    print("Бот запущен. Ctrl+C чтобы остановить.")
    print("TOKEN starts with:", TOKEN[:10])
    app.run_polling()

if __name__ == "__main__":
    main()