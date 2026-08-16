import logging
import random
import feedparser
import requests
import io
import textwrap
import time
import urllib.parse
import html
import re
import os
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from bs4 import BeautifulSoup

from PIL import Image, ImageDraw, ImageFont, ImageFilter
from duckduckgo_search import DDGS
import google.generativeai as genai

import telegram.error
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes
)

import nest_asyncio
nest_asyncio.apply()

# ==========================================
# 🌐 1. Render 웹서비스 헬스체크 서버
# ==========================================
class HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot is running successfully!")

    def log_message(self, format, *args):
        pass

def run_health_check_server():
    port = int(os.environ.get("PORT", 8080))
    server = HTTPServer(("0.0.0.0", port), HealthCheckHandler)
    print(f"🌐 웹서버 포트 {port} 가동 완료 (Render 헬스체크용)")
    server.serve_forever()

# ==========================================
# 🔤 2. 한글 폰트 자동 다운로드
# ==========================================
FONT_PATH = "NanumGothicBold.ttf"

def download_korean_font():
    if not os.path.exists(FONT_PATH):
        print("⏬ 한글 폰트(나눔고딕) 다운로드 중...")
        try:
            url = "https://github.com/google/fonts/raw/main/ofl/nanumgothic/NanumGothic-Bold.ttf"
            res = requests.get(url, timeout=15)
            with open(FONT_PATH, "wb") as f:
                f.write(res.content)
            print("✅ 폰트 다운로드 완료!")
        except Exception as e:
            print(f"⚠️ 폰트 다운로드 실패: {e}")

# ==========================================
# ⚙️ 3. API 및 계정 설정
# ==========================================
TELEGRAM_BOT_TOKEN = "8903741784:AAGAZMaWkOjJMdk10RRvD8eHyXuPkV6eU_0"
GEMINI_API_KEY = "AQ.Ab8RN6LLV_QSnm0Oec1gnhtCoZedp-yQpBJGkXhjhk5bjlEc4w"
MY_INSTAGRAM_ID = "_dear.news"

# ==========================================
# 🧠 Gemini 설정 (실시간 모델 감지)
# ==========================================
genai.configure(api_key=GEMINI_API_KEY)

def safe_generate_content(prompt, max_retries=3, wait_sec=3):
    last_error = None
    candidate_models = []
    
    try:
        for m in genai.list_models():
            if 'generateContent' in m.supported_generation_methods:
                candidate_models.append(m.name)
        candidate_models.sort(key=lambda name: 0 if 'flash' in name else 1)
    except Exception as e:
        candidate_models = ["models/gemini-2.5-flash", "models/gemini-2.0-flash", "models/gemini-1.5-flash-latest"]

    for model_name in candidate_models:
        try:
            model = genai.GenerativeModel(model_name)
            for attempt in range(max_retries):
                try:
                    response = model.generate_content(prompt)
                    if response and hasattr(response, 'text') and response.text:
                        clean_text = response.text.replace("**", "").replace("##", "")
                        return clean_text
                except Exception as e:
                    last_error = e
                    if "404" in str(e).lower() or "not found" in str(e).lower(): 
                        break
                    if "429" in str(e).lower() or "quota" in str(e).lower():
                        time.sleep(wait_sec)
                        continue
                    break
        except: 
            continue

    raise last_error if last_error else Exception("Gemini API 응답 생성 실패.")

# ==========================================
# 📰 뉴스 수집 및 링크 크롤링 (총 10개)
# ==========================================
NEWS_CACHE = {}

def fetch_top_news():
    main_urls = [
        "https://news.google.com/rss/search?q=%EC%84%B1%EA%B0%88%EB%93%B1+OR+%EC%A0%A0%EB%8D%94+OR+%EB%85%BC%EB%9E%80+OR+%EC%82%AC%EA%B3%A0+OR+%EC%9E%AC%ED%8C%90+OR+%EC%B6%A9%EA%B2%A9&hl=ko&gl=KR&ceid=KR:ko",
        "https://news.google.com/rss/headlines/section/topic/NATION?hl=ko&gl=KR&ceid=KR:ko"
    ]
    
    fun_urls = [
        "https://news.google.com/rss/search?q=%EC%9B%83%EA%B8%B4+OR+%ED%99%A9%EB%8B%B9+OR+%ED%95%B4%EC%99%B8%ED%86%A0%ED%94%BD+OR+%EC%9D%B4%EC%83%89+OR+%ED%99%94%EC%A0%9C&hl=ko&gl=KR&ceid=KR:ko"
    ]

    def parse_rss(urls):
        items = []
        for url in urls:
            try:
                feed = feedparser.parse(url)
                for entry in feed.entries:
                    raw_title = entry.title
                    source_name = "실시간 뉴스"
                    if " - " in raw_title:
                        parts = raw_title.rsplit(" - ", 1)
                        raw_title = parts[0]
                        source_name = parts[1]
                    items.append({"title": raw_title, "link": entry.link, "source": source_name, "body": ""})
            except:
                continue
        random.shuffle(items)
        return items

    main_items = parse_rss(main_urls)[:5]
    fun_items = parse_rss(fun_urls)[:5]

    return main_items + fun_items

def scrape_custom_link(url):
    try:
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        res = requests.get(url, headers=headers, timeout=10)
        soup = BeautifulSoup(res.text, 'html.parser')
        
        title = soup.title.string.strip() if soup.title else "제목 없음"
        paragraphs = soup.find_all('p')
        body = " ".join([p.text.strip() for p in paragraphs[:5]])
        
        return {"title": title, "link": url, "source": "커스텀 링크", "body": body[:1000]}
    except Exception as e:
        print(f"링크 크롤링 실패: {e}")
        return None

# ==========================================
# 🧠 AI 기획 프롬프트
# ==========================================
def process_news_with_ai(news_item):
    news_title = news_item["title"]
    news_source = news_item["source"]
    news_body = news_item.get("body", "")

    prompt = f"""
너는 인스타그램 100만 팔로워를 가진 어그로 및 후킹의 신, 천재 뉴스 에디터다.
뉴스 제목: {news_title}
참고 내용: {news_body}
출처: {news_source}

[작업 지시사항]
1. 톤앤매너: 절대 없는 사실을 지어내지 마라. 하지만 팩트 기반 안에서 사람들이 갑론을박을 펼치고 댓글을 달 수밖에 없도록 자극적이고 도파민 터지는 문구를 사용해라.
2. 텍스트 포맷 (매우 중요): 
   - 이모티콘(이모지)은 전체 글에서 딱 1~2개만 제한적으로 사용해라.
   - 글씨를 굵게 만드는 ** 기호나, 글씨를 키우는 # 기호 등 마크다운(Markdown) 기호는 절대 쓰지 마라.
   - 해시태그는 맨 마지막에 정확히 5개만 작성해라. (#뉴스 포함)
3. 사진 기획 (매우 중요!!):
   - 실제 뉴스 보도에 쓰인 사진을 찾기 위한 '검색 키워드'를 작성해라. (예: 메시, 폴리스라인 등)

아래 형식에 맞춰 정확히 작성해라:

검색키워드: [실제 사진 검색용 키워드]
카테고리: [이슈집중 / 화제집중 / 논란의중심 중 1]
제목: [카드뉴스 표지용 - 어그로 끌리는 자극적 제목 15~25자]
[인스타본문]
🚨 {news_title}

(팩트 기반 자극적 썰풀이, 흥미 유발, 논쟁 유도 질문 등 최소 8줄 이상 작성)

출처: {news_source}
@{MY_INSTAGRAM_ID}

#뉴스 #[해시태그2] #[해시태그3] #[해시태그4] #[해시태그5]
"""
    response_text = safe_generate_content(prompt)
    data = {}

    split_match = re.search(r'\[?\s*인스타\s*본문\s*\]?:?', response_text, re.IGNORECASE)
    if split_match:
        data["인스타본문"] = response_text[split_match.end():].strip()
        meta_part = response_text[:split_match.start()]
    else:
        data["인스타본문"] = f"🚨 {news_title}\n\n자세한 내용은 카드뉴스를 확인하세요!\n@{MY_INSTAGRAM_ID}\n\n#뉴스"
        meta_part = response_text

    for line in meta_part.strip().split("\n"):
        if ":" in line:
            key, value = line.split(":", 1)
            data[re.sub(r'[*#_`]', '', key).strip()] = value.strip()

    return data

# ==========================================
# 🖼️ 이미지 처리 (1순위 기사 원본 사진 추출 + 2순위 검색)
# ==========================================
def get_article_original_image(article_url):
    """기사 링크에 직접 들어가서 언론사가 쓴 실제 원본 사진(og:image)을 훔쳐옵니다."""
    if not article_url:
        return None
    try:
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}
        res = requests.get(article_url, headers=headers, timeout=8, allow_redirects=True)
        if res.status_code == 200:
            soup = BeautifulSoup(res.text, 'html.parser')
            # 오픈그래프(og:image) 태그 찾기 (언론사 기사 대표 이미지)
            meta = soup.find("meta", property="og:image") or soup.find("meta", attrs={"name": "og:image"})
            if meta and meta.get("content"):
                img_url = meta["content"]
                if img_url.startswith("http"):
                    img_res = requests.get(img_url, headers=headers, timeout=7)
                    if img_res.status_code == 200:
                        return Image.open(io.BytesIO(img_res.content)).convert("RGB")
    except Exception as e:
        print(f"기사 원본 사진 추출 실패: {e}")
    return None

def get_real_image(keyword):
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    
    keywords_to_try = [
        f"{keyword} 뉴스 보도",
        keyword,
        "한국 뉴스 현장"
    ]
    
    for kw in keywords_to_try:
        try:
            bing_url = f"https://www.bing.com/images/search?q={urllib.parse.quote(kw)}"
            bing_res = requests.get(bing_url, headers=headers, timeout=8)
            img_urls = re.findall(r'"murl":"(.*?)"', bing_res.text)
            
            for img_url in img_urls[:5]:
                try:
                    resp = requests.get(img_url, headers=headers, timeout=5)
                    if resp.status_code == 200:
                        return Image.open(io.BytesIO(resp.content)).convert("RGB")
                except: continue
        except: pass
        
        try:
            results = DDGS().images(kw, max_results=3)
            for res in results:
                img_url = res.get('image')
                if img_url:
                    try:
                        resp = requests.get(img_url, headers=headers, timeout=5)
                        if resp.status_code == 200:
                            return Image.open(io.BytesIO(resp.content)).convert("RGB")
                    except: continue
        except: pass
            
    # 최후의 보루: 회색 화면 대신 깔끔한 뉴스 스튜디오 배경 이미지 사용
    try:
        fallback_url = "https://images.unsplash.com/photo-1585829365295-ab7cd400c167?q=80&w=1080&auto=format&fit=crop"
        res = requests.get(fallback_url, headers=headers, timeout=5)
        if res.status_code == 200:
            return Image.open(io.BytesIO(res.content)).convert("RGB")
    except:
        pass
        
    return Image.new("RGB", (1080, 1350), (30, 30, 30))

# ==========================================
# 🎨 카드뉴스 디자인 (IMG_9445.jpg 스타일 하단 그라데이션)
# ==========================================
def wrap_korean_text(text, max_chars_per_line):
    lines, current_line = [], ""
    for word in text.split(' '):
        if len(current_line) + len(word) + 1 <= max_chars_per_line:
            current_line += f" {word}" if current_line else word
        else:
            if current_line: lines.append(current_line)
            current_line = word
    if current_line: lines.append(current_line)
    return "\n".join(lines)

def generate_single_card(ai_data):
    article_link = ai_data.get("link")
    
    # 1순위: 기사 링크에 직접 들어가서 언론사 원본 사진 가져오기 (가장 정확함!)
    img = get_article_original_image(article_link)
    
    # 2순위: 원본 사진이 없으면 키워드로 검색해서 가져오기
    if img is None:
        keyword = ai_data.get("검색키워드", "뉴스 보도")
        img = get_real_image(keyword)

    bg = img.resize((1080, 1350))
    gradient = Image.new('RGBA', (1080, 1350), (0,0,0,0))
    draw_grad = ImageDraw.Draw(gradient)
    
    # ⭐️ [IMG_9445.jpg] 스타일 하단 그라데이션
    for i in range(750, 1350):
        ratio = (i - 750) / 600
        alpha = int(255 * (ratio ** 1.5))
        draw_grad.line([(0, i), (1080, i)], fill=(0, 0, 0, alpha))
    bg.paste(gradient, mask=gradient)

    try:
        font_title = ImageFont.truetype(FONT_PATH, 90)
        font_cat = ImageFont.truetype(FONT_PATH, 45)
    except:
        font_title = font_cat = ImageFont.load_default()

    d = ImageDraw.Draw(bg)
    category = ai_data.get("카테고리", "이슈집중")
    title_text = ai_data.get("제목", "충격적인 소식")
    wrapped_title = wrap_korean_text(title_text, max_chars_per_line=11)

    d.text((70, 780), f"@{MY_INSTAGRAM_ID}", fill=(200, 200, 200), font=font_cat)
    d.rectangle([65, 840, 65 + len(category)*45 + 30, 910], fill=(220, 38, 38))
    d.text((80, 850), category, fill=(255,255,255), font=font_cat)
    d.text((70, 940), wrapped_title, fill=(255,255,255), font=font_title, spacing=25)

    file_path = "card_final.png"
    bg.save(file_path)
    return file_path

# ==========================================
# 🤖 텔레그램 명령어 핸들러
# ==========================================
async def news_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    news_list = fetch_top_news()
    if not news_list:
        await update.message.reply_text("뉴스를 가져오는 데 실패했습니다.")
        return

    msg = "🔥 <b>오늘의 이슈 & 재밌는 소식 TOP 10:</b>\n\n"
    msg += "<b>[🔥 메인 핫이슈]</b>\n"
    
    keyboard = []
    for i, item in enumerate(news_list):
        NEWS_CACHE[str(i)] = item
        
        if i == 5:
            msg += "\n<b>[😂 웃기고 재밌는 소식 / 정보]</b>\n"
            
        msg += f"<b>{i+1}.</b> [{html.escape(item['source'])}] {html.escape(item['title'])}\n"
        keyboard.append([InlineKeyboardButton(f"{i+1}번 뉴스로 만들기 🚀", callback_data=str(i))])

    await update.message.reply_text(msg, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(keyboard))

async def newslink_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("사용법: /newslink [뉴스기사 URL]")
        return
    
    url = context.args[0]
    await update.message.reply_text(f"🔗 링크 분석 중...\n{url}")
    
    scraped_news = scrape_custom_link(url)
    if not scraped_news:
        await update.message.reply_text("기사 내용을 불러오지 못했습니다.")
        return
        
    await process_and_send(update, scraped_news)

async def button_click(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    selected_news = NEWS_CACHE.get(query.data)
    await process_and_send(query, selected_news)

async def process_and_send(update_or_query, selected_news):
    message_target = update_or_query.message if hasattr(update_or_query, 'message') else update_or_query
    
    await message_target.reply_text("⏳ AI가 도파민 터지는 카드뉴스와 본문을 제작 중입니다...")

    try:
        ai_data = process_news_with_ai(selected_news)
        ai_data["link"] = selected_news.get("link") # 기사 원본 링크 전달
        
        file_path = generate_single_card(ai_data)

        await message_target.reply_photo(photo=open(file_path, "rb"))
        
        safe_insta_text = html.escape(ai_data.get("인스타본문", ""))
        await message_target.reply_text(
            f"📝 <b>인스타 복사용 본문:</b>\n\n<code>{safe_insta_text}</code>", 
            parse_mode="HTML"
        )
    except Exception as e:
        await message_target.reply_text(f"에러가 발생했습니다: {e}")

# ==========================================
# 🚀 봇 실행
# ==========================================
async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    if isinstance(context.error, telegram.error.Conflict):
        print("⚠️ [충돌 감지] 다른 인스턴스에서 봇이 실행 중입니다. 대기합니다...")
    else:
        print(f"⚠️ [내부 에러 발생]: {context.error}")

def main():
    threading.Thread(target=run_health_check_server, daemon=True).start()
    download_korean_font()

    while True:
        try:
            print("🤖 봇 연결을 시도합니다...")
            app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()
            
            app.add_handler(CommandHandler("news", news_command))
            app.add_handler(CommandHandler("newslink", newslink_command))
            app.add_handler(CallbackQueryHandler(button_click))
            app.add_error_handler(error_handler)

            print("✅ 봇이 정상적으로 시작되었습니다.")
            app.run_polling(drop_pending_updates=True, close_loop=False, poll_interval=1.0)
            break
            
        except telegram.error.Conflict:
            print("⚠️ [충돌 감지(Main 루프)] 이전 서버 연결 해제 대기 중...")
            time.sleep(10)
            
        except Exception as e:
            print(f"⚠️ [에러 발생(Main 루프)] {e}")
            time.sleep(10)

if __name__ == "__main__":
    main()
