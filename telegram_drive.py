import html
import mimetypes
import os
import re
import tempfile
import time
import zipfile
from datetime import datetime
from urllib.parse import urlparse
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
import requests

CHANNELS = [
    {"name": "עמית סגל", "username": "amitsegal"},
    {"name": "ינון מגל", "username": "yinonews"},
    {"name": "יותם זמרי", "username": "Yotamzimritelegram"},
    {"name": "חדשות הפרגוד", "username": "Moshepargod"},
    {"name": "תמיר מורג", "username": "tamirmorag14"},
    {"name": "שלמה פילבר", "username": "filbers"},
    {"name": "הימין הלא מתנצל של הצל", "username": "TheBigBadShadow"},
    {"name": "אריאל כהנא", "username": "Ariel_Kahana"},
    {"name": "אלי ציפורי", "username": "Eli_tsipori"},
]

CHANNEL_ACCENTS = {
    "עמית סגל": "#2481cc",
    "ינון מגל": "#0088cc",
    "יותם זמרי": "#2e7d32",
    "חדשות הפרגוד": "#6a1b9a",
    "תמיר מורג": "#c25900",
    "שלמה פילבר": "#00695c",
    "הימין הלא מתנצל של הצל": "#8e24aa",
    "אריאל כהנא": "#1565c0",
    "אלי ציפורי": "#b71c1c",
}

CHANNEL_ANCHORS = {
    "עמית סגל": "sec-amitsegal",
    "ינון מגל": "sec-yinonews",
    "יותם זמרי": "sec-yotamzimri",
    "חדשות הפרגוד": "sec-moshepargod",
    "תמיר מורג": "sec-tamirmorag14",
    "שלמה פילבר": "sec-filbers",
    "הימין הלא מתנצל של הצל": "sec-thebigbadshadow",
    "אריאל כהנא": "sec-ariel-kahana",
    "אלי ציפורי": "sec-eli-tsipori",
}

BASE_DIR = "telegram_output"
HISTORY_FILE = "telegram_history.txt"
MAX_MESSAGES_PER_RUN = 150
MAX_PAGES_PER_CHANNEL = 6
ONLY_FROM_START_OF_DAY = False
MAX_VIDEO_BYTES_PER_FILE = 80 * 1024 * 1024
MAX_TOTAL_MEDIA_BYTES = 350 * 1024 * 1024
LOCAL_TZ = ZoneInfo("Asia/Jerusalem")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}

def log(msg):
    print(msg, flush=True)

def load_history(path=HISTORY_FILE):
    if not os.path.exists(path):
        return set()
    with open(path, "r", encoding="utf-8") as f:
        return {line.strip() for line in f if line.strip()}

def save_history(entry_ids, path=HISTORY_FILE):
    if not entry_ids:
        return
    with open(path, "a", encoding="utf-8") as f:
        for eid in entry_ids:
            f.write(f"{eid}\n")

def _clean_html_fragment(fragment):
    plain_copy = BeautifulSoup(str(fragment), "html.parser")
    for br in plain_copy.find_all("br"):
        br.replace_with("\n")
    for a in plain_copy.find_all("a", href=True):
        href = a["href"].strip()
        label = a.get_text(strip=True)
        if href and href != label and not href.startswith("tg://"):
            a.replace_with(f"{label} ({href})")
    plain_lines = [re.sub(r"[ \t]+", " ", line).strip() for line in plain_copy.get_text().splitlines()]
    plain_text = "\n".join(line for line in plain_lines if line).strip()
    html_copy = BeautifulSoup(str(fragment), "html.parser")
    for a in html_copy.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith("http://") or href.startswith("https://"):
            a["href"] = href
            a["target"] = "_blank"
            a["rel"] = "noopener noreferrer"
        elif href.startswith("tg://"):
            a.replace_with(html.escape(a.get_text()))
    for tag in html_copy.find_all(["script", "style"]):
        tag.decompose()
    inner_html = "".join(str(child) for child in html_copy.contents).strip()
    inner_html = re.sub(r"(?:<br\s*/?>\s*){3,}", "<br><br>", inner_html)
    return inner_html, plain_text

def extract_message_content(msg_div):
    text_el = msg_div.select_one(".tgme_widget_message_text")
    msg_html, plain_text = _clean_html_fragment(text_el) if text_el else ("", "")
    quote_author = ""
    quote_html = ""
    quote_plain = ""
    fwd_el = msg_div.select_one(".tgme_widget_message_forwarded_from")
    reply_el = msg_div.select_one(".tgme_widget_message_reply")
    if fwd_el:
        author_el = fwd_el.select_one(".tgme_widget_message_forwarded_from_name, a, span")
        if author_el:
            quote_author = author_el.get_text(" ", strip=True)
    elif reply_el:
        author_el = reply_el.select_one(".tgme_widget_message_reply_author")
        if author_el:
            quote_author = author_el.get_text(" ", strip=True)
        reply_text_el = reply_el.select_one(".tgme_widget_message_reply_text")
        if reply_text_el:
            q_h, q_p = _clean_html_fragment(reply_text_el)
            quote_html = q_h
            quote_plain = q_p
    if quote_plain and not plain_text:
        plain_text = f"[{quote_author or 'ציטוט'}]: {quote_plain}"
    return {"html_text": msg_html, "plain_text": plain_text, "quote_author": quote_author, "quote_html": quote_html, "quote_plain": quote_plain}

def extract_media_info(msg_div):
    photo_urls = []
    for photo_el in msg_div.select(".tgme_widget_message_photo_wrap"):
        url = ""
        style_attr = photo_el.get("style") or ""
        m = re.search(r"background-image\s*:\s*url\(['\"]?(.*?)['\"]?\)", style_attr)
        if m:
            url = html.unescape(m.group(1).strip())
        if not url:
            img_el = photo_el.select_one("img[src]")
            if img_el:
                url = img_el.get("src", "").strip()
        if url and url not in photo_urls:
            photo_urls.append(url)
    # סרטונים - מחפש בכל תגיות הוידאו בדף
    video_urls = []
    for video_el in msg_div.select("video"):
        src = (video_el.get("src") or "").strip()
        if src and src not in video_urls:
            video_urls.append(src)
        for source_el in video_el.select("source[src]"):
            s = (source_el.get("src") or "").strip()
            if s and s not in video_urls:
                video_urls.append(s)
    # לפעמים הסרטון נמצא בתוך קישור של נגן
    for a_el in msg_div.select("a.tgme_widget_message_video_player"):
        href = (a_el.get("href") or "").strip()
        if href.endswith(".mp4") and href not in video_urls:
            video_urls.append(href)
    has_video = bool(video_urls) or bool(msg_div.select_one(".tgme_widget_message_video_wrap, video"))
    has_doc = bool(msg_div.select_one(".tgme_widget_message_document_wrap"))
    has_voice = bool(msg_div.select_one(".tgme_widget_message_voice_wrap"))
    media_labels = []
    if photo_urls or msg_div.select_one(".tgme_widget_message_photo_wrap"):
        media_labels.append("תמונה")
    if has_video:
        media_labels.append("סרטון")
    if has_doc:
        media_labels.append("מסמך/קובץ")
    if has_voice:
        media_labels.append("הקלטה קולית")
    return {"photo_urls": photo_urls, "video_urls": video_urls, "label": " / ".join(media_labels)}

def parse_message_local_dt(msg_div):
    time_el = msg_div.select_one("time.time")
    if not time_el or not time_el.get("datetime"):
        return None
    try:
        dt = datetime.fromisoformat(time_el["datetime"])
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo("UTC"))
        return dt.astimezone(LOCAL_TZ)
    except ValueError:
        return None

def guess_image_ext(url, content_type):
    ct = (content_type or "").split(";")[0].strip().lower()
    ext_map = {"image/jpeg": ".jpg", "image/jpg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}
    if ct in ext_map:
        return ext_map[ct]
    guessed = mimetypes.guess_extension(ct) if ct else ""
    if guessed and guessed != ".jpe":
        return guessed
    path_ext = os.path.splitext(urlparse(url).path)[1].lower()
    if path_ext in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
        return ".jpg" if path_ext == ".jpeg" else path_ext
    return ".jpg"

def download_media_for_drive(updates, base_dir):
    images_dir = os.path.join(base_dir, "images")
    videos_dir = os.path.join(base_dir, "videos")
    os.makedirs(images_dir, exist_ok=True)
    os.makedirs(videos_dir, exist_ok=True)
    total_bytes = 0
    img_counter = 0
    vid_counter = 0
    all_files = []  # רשימת קבצים להעלאה לדרייב

    for item in updates:
        item["local_images"] = []
        item["local_videos"] = []
        safe_post_id = re.sub(r"[^A-Za-z0-9_-]+", "_", item["id"])

        # תמונות
        for raw_url in item.get("photo_urls") or []:
            if total_bytes >= MAX_TOTAL_MEDIA_BYTES:
                break
            if not (raw_url.startswith("https://") or raw_url.startswith("http://")):
                continue
            try:
                resp = requests.get(raw_url, headers=HEADERS, timeout=25)
                resp.raise_for_status()
                data = resp.content
                if not data or len(data) < 200:
                    continue
                if total_bytes + len(data) > MAX_TOTAL_MEDIA_BYTES:
                    continue
                content_type = resp.headers.get("Content-Type", "")
                if content_type and not content_type.lower().startswith("image/"):
                    continue
                img_counter += 1
                ext = guess_image_ext(raw_url, content_type)
                fname = f"{img_counter:02d}_{safe_post_id}{ext}"
                fpath = os.path.join(images_dir, fname)
                with open(fpath, "wb") as f:
                    f.write(data)
                rel = f"images/{fname}"
                item["local_images"].append(rel)
                all_files.append((fname, fpath))
                total_bytes += len(data)
            except Exception as e:
                log(f"תמונה נכשלה ({raw_url}): {e}")

        # סרטונים - חדש
        for raw_url in item.get("video_urls") or []:
            if total_bytes >= MAX_TOTAL_MEDIA_BYTES:
                break
            if not (raw_url.startswith("https://") or raw_url.startswith("http://")):
                continue
            try:
                log(f"מוריד סרטון: {raw_url[:80]}...")
                resp = requests.get(raw_url, headers=HEADERS, timeout=120, stream=True)
                resp.raise_for_status()
                content_type = resp.headers.get("Content-Type", "")
                # אם זה לא וידאו, מדלג
                if content_type and "video" not in content_type.lower() and "octet" not in content_type.lower():
                    # לפעמים טלגרם מחזיר בלי סוג נכון, ממשיך בכל זאת אם הסיומת mp4
                    if not raw_url.lower().split("?")[0].endswith(".mp4"):
                        continue
                vid_counter += 1
                # סיומת
                path_ext = os.path.splitext(urlparse(raw_url).path)[1].lower()
                ext = path_ext if path_ext in {".mp4", ".mov", ".webm"} else ".mp4"
                fname = f"{vid_counter:02d}_{safe_post_id}{ext}"
                fpath = os.path.join(videos_dir, fname)
                size = 0
                with open(fpath, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=8192):
                        if chunk:
                            size += len(chunk)
                            if size > MAX_VIDEO_BYTES_PER_FILE:
                                log(f"סרטון גדול מדי, מדלג: {fname}")
                                break
                            if total_bytes + size > MAX_TOTAL_MEDIA_BYTES:
                                break
                            f.write(chunk)
                if size < 1000:
                    try:
                        os.remove(fpath)
                    except:
                        pass
                    continue
                if size > MAX_VIDEO_BYTES_PER_FILE:
                    try:
                        os.remove(fpath)
                    except:
                        pass
                    continue
                rel = f"videos/{fname}"
                item["local_videos"].append(rel)
                all_files.append((fname, fpath))
                total_bytes += size
                log(f"סרטון ירד: {fname} ({size/1024/1024:.1f} MB)")
            except Exception as e:
                log(f"סרטון נכשל ({raw_url[:80]}): {e}")

    log(f"סה״כ הורדו {img_counter} תמונות ו-{vid_counter} סרטונים ({total_bytes/1024/1024:.1f} MB)")
    return all_files

def fetch_channel_updates(channel, history, start_of_today_local):
    name = channel["name"]
    username = channel["username"].lstrip("@").strip()
    url = f"https://t.me/s/{username}"
    log(f"--- בודק ערוץ: {name} ({url}) ---")
    message_boxes = []
    before_id = None
    for page_num in range(MAX_PAGES_PER_CHANNEL):
        page_url = f"{url}?before={before_id}" if before_id else url
        try:
            resp = requests.get(page_url, headers=HEADERS, timeout=30)
            resp.raise_for_status()
        except Exception as e:
            log(f"נכשל להביא {name}: {e}")
            break
        soup = BeautifulSoup(resp.text, "html.parser")
        boxes = soup.select(".tgme_widget_message")
        if not boxes:
            break
        message_boxes = boxes + message_boxes
        if ONLY_FROM_START_OF_DAY:
            first_dt = parse_message_local_dt(boxes[0])
            if first_dt is not None and first_dt < start_of_today_local:
                break
        first_post = (boxes[0].get("data-post") or "").strip()
        if "/" not in first_post:
            break
        next_before = first_post.split("/", 1)[1]
        if not next_before.isdigit() or next_before == before_id:
            break
        before_id = next_before
        time.sleep(0.8)
    if not message_boxes:
        log(f"אין הודעות חדשות ל-{name}")
        return [], []
    recent_boxes = message_boxes[-MAX_MESSAGES_PER_RUN:]
    new_updates = []
    new_ids = []
    for box in recent_boxes:
        data_post = (box.get("data-post") or "").strip()
        if not data_post:
            continue
        entry_id = f"tg:{data_post}"
        if entry_id in history:
            continue
        msg_local_dt = parse_message_local_dt(box)
        if ONLY_FROM_START_OF_DAY and msg_local_dt is not None:
            if msg_local_dt < start_of_today_local:
                continue
        content = extract_message_content(box)
        msg_html = content["html_text"]
        plain_text = content["plain_text"]
        media = extract_media_info(box)
        if not plain_text and not media["label"]:
            continue
        if not plain_text and media["label"]:
            plain_text = f"[פוסט {media['label']} ללא טקסט]"
            msg_html = f"<span style='color:#6b7280;font-style:italic;'>[{html.escape(media['label'])} ללא טקסט]</span>"
        timestamp_str = msg_local_dt.strftime("%d/%m %H:%M") if msg_local_dt else ""
        post_link = f"https://t.me/{data_post}"
        new_updates.append({
            "id": entry_id, "channel": name, "time": timestamp_str,
            "html_text": msg_html, "plain_text": plain_text,
            "quote_author": content["quote_author"], "quote_html": content["quote_html"],
            "media_label": media["label"], "photo_urls": media["photo_urls"],
            "video_urls": media["video_urls"], "local_images": [], "local_videos": [], "link": post_link,
        })
        new_ids.append(entry_id)
    log(f"נמצאו {len(new_updates)} הודעות חדשות ל-{name}")
    return new_updates, new_ids

def build_html_email(updates, now_str):
    grouped = {}
    for item in updates:
        grouped.setdefault(item["channel"], []).append(item)
    nav_links = []
    feed_items = []
    for idx, (channel_name, items) in enumerate(grouped.items()):
        accent = CHANNEL_ACCENTS.get(channel_name, "#2481cc")
        anchor = CHANNEL_ANCHORS.get(channel_name) or f"sec-channel-{idx}"
        nav_links.append(f'<a href="#{html.escape(anchor)}">{html.escape(channel_name)} ({len(items)})</a>')
        feed_items.append(f'<div id="{html.escape(anchor)}" class="channel-divider" style="border-right-color:{accent};color:{accent};">{html.escape(channel_name)} • {len(items)} הודעות</div>')
        for item in items:
            time_text = html.escape(item["time"]) if item["time"] else ""
            photo_blocks = []
            for src_url in item.get("local_images") or item.get("photo_urls") or []:
                if src_url.startswith("images/") or src_url.startswith("https://") or src_url.startswith("http://"):
                    photo_blocks.append(f"<a class='photo-link' href='{html.escape(item['link'])}' target='_blank' rel='noopener noreferrer'><img class='msg-photo' src='{html.escape(src_url)}' alt='תמונה מהפוסט'></a>")
            video_blocks = []
            for src_url in item.get("local_videos") or []:
                video_blocks.append(f"<video class='msg-video' controls preload='metadata' playsinline><source src='{html.escape(src_url)}' type='video/mp4'>הדפדפן שלך לא תומך בסרטונים</video>")
            # אם לא הצלחנו להוריד את הסרטון, מראה קישור לטלגרם
            if not video_blocks and item.get("video_urls"):
                video_blocks.append(f"<a class='video-fallback' href='{html.escape(item['link'])}' target='_blank' rel='noopener noreferrer'>▶ צפה בסרטון בטלגרם</a>")
            quote_block = ""
            if item.get("quote_author") or item.get("quote_html"):
                q_author = f"<div class='tg-quote-author' style='color:{accent};'>{html.escape(item['quote_author'])}</div>" if item.get("quote_author") else ""
                q_body = f"<div class='tg-quote-text'>{item['quote_html']}</div>" if item.get("quote_html") else ""
                quote_block = f"<div class='tg-quote' style='border-right-color:{accent};'>{q_author}{q_body}</div>"
            media_badge = f"<span class='media-tag'>{html.escape(item['media_label'])}</span>" if item.get("media_label") and not photo_blocks and not video_blocks else ""
            body_block = f"<div class='tg-text'>{item['html_text']}</div>" if item.get("html_text") else ""
            bubble = f"""
      <article class="tg-bubble">
        {''.join(photo_blocks)}
        {''.join(video_blocks)}
        {quote_block}
        {body_block}
        {media_badge}
        <div class="tg-meta-row">
          <a class="tg-open-link" href="{html.escape(item['link'])}" target="_blank" rel="noopener noreferrer">לטלגרם</a>
          <span class="tg-time">{time_text}</span>
        </div>
      </article>
      """
            feed_items.append(bubble)
    return f"""<!DOCTYPE html>
<html dir="rtl" lang="he">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>עדכוני טלגרם</title>
<style>
    * {{ box-sizing: border-box; }}
  body {{ margin: 0; padding: 0; background-color: #8fb3c9; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Noto Sans Hebrew", Arial, sans-serif; color: #0f1419; direction: rtl; text-align: right; }}
  .tg-page {{ max-width: 720px; margin: 0 auto; min-height: 100vh; background-color: #8fb3c9; padding-bottom: 36px; }}
  .tg-topbar {{ position: sticky; top: 0; z-index: 20; background: #ffffff; box-shadow: 0 1px 4px rgba(15,20,25,0.14); border-bottom: 1px solid #e6ecf0; }}
  .tg-topbar-main {{ padding: 10px 16px; display: flex; justify-content: space-between; align-items: center; gap: 12px; }}
  .tg-title {{ font-size: 16px; font-weight: 700; }}
  .tg-sub {{ font-size: 12px; color: #657786; }}
  .tg-pill {{ background: #eef6fc; color: #2481cc; font-size: 12px; font-weight: 600; padding: 5px 10px; border-radius: 999px; white-space: nowrap; }}
  .tg-nav {{ display: flex; gap: 8px; padding: 0 14px 10px; overflow-x: auto; }}
  .tg-nav a {{ text-decoration: none; font-size: 12.5px; font-weight: 600; color: #2481cc; background: #f2f7fb; padding: 5px 11px; border-radius: 999px; white-space: nowrap; border: 1px solid #dce9f2; }}
  .tg-feed {{ padding: 14px 12px; display: flex; flex-direction: column; gap: 10px; }}
  .channel-divider {{ align-self: center; margin: 8px 0 2px; background: rgba(255,255,255,0.94); font-size: 13px; font-weight: 700; padding: 4px 14px; border-radius: 999px; box-shadow: 0 1px 2px rgba(15,20,25,0.12); border-right: 3px solid #2481cc; }}
  .tg-bubble {{ background: #ffffff; border-radius: 14px 4px 14px 14px; padding: 8px 12px 8px; width: fit-content; min-width: 145px; max-width: 86%; box-shadow: 0 1px 2px rgba(15,20,25,0.14); }}
  .photo-link {{ display: block; margin: 2px 0 8px; }}
  .msg-photo {{ display: block; max-width: 100%; max-height: 460px; width: auto; height: auto; border-radius: 10px; }}
  .msg-video {{ display: block; width: 100%; max-width: 100%; max-height: 480px; border-radius: 10px; margin: 2px 0 8px; background: #000; }}
  .video-fallback {{ display: inline-block; margin: 6px 0; background: #2481cc; color: #fff; padding: 7px 12px; border-radius: 8px; text-decoration: none; font-weight: 700; font-size: 13px; }}
  .tg-quote {{ border-right: 3px solid #2481cc; background: #f2f7fb; border-radius: 6px; padding: 6px 10px; margin: 2px 0 8px; font-size: 13.5px; line-height: 1.45; color: #22303c; }}
  .tg-quote-author {{ font-size: 12px; font-weight: 700; margin-bottom: 2px; }}
  .tg-text {{ font-size: 15px; line-height: 1.52; word-wrap: break-word; overflow-wrap: anywhere; }}
  .tg-text a {{ color: #168acd; text-decoration: none; }}
  .media-tag {{ display: inline-block; margin-top: 6px; font-size: 11.5px; color: #2481cc; background: #edf6fc; padding: 2px 8px; border-radius: 6px; }}
  .tg-meta-row {{ margin-top: 4px; display: flex; justify-content: space-between; align-items: center; gap: 14px; }}
  .tg-open-link {{ font-size: 11.5px; color: #2481cc; text-decoration: none; font-weight: 600; }}
  .tg-time {{ font-size: 11px; color: #7c8b99; margin-right: auto; }}
</style>
</head>
<body>
  <div class="tg-page">
    <header class="tg-topbar">
      <div class="tg-topbar-main">
        <div><div class="tg-title">עדכוני טלגרם</div><div class="tg-sub">{html.escape(now_str)}</div></div>
        <div class="tg-pill">{len(updates)} הודעות</div>
      </div>
      <nav class="tg-nav">{''.join(nav_links)}</nav>
    </header>
    <main class="tg-feed">{''.join(feed_items)}</main>
  </div>
</body>
</html>"""

# --- דרייב ---
def get_drive_service():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds = Credentials(
        token=None,
        refresh_token=os.environ.get("GOOGLE_OAUTH_REFRESH_TOKEN"),
        client_id=os.environ.get("GOOGLE_OAUTH_CLIENT_ID"),
        client_secret=os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET"),
        token_uri="https://oauth2.googleapis.com/token",
        scopes=["https://www.googleapis.com/auth/drive"],
    )
    return build("drive", "v3", credentials=creds)

def get_hebrew_date_str():
    try:
        from convertdate import hebrew
        today = datetime.now()
        hy, hm, hd = hebrew.from_gregorian(today.year, today.month, today.day)
        months = {1: "ניסן", 2: "אייר", 3: "סיון", 4: "תמוז", 5: "אב", 6: "אלול", 7: "תשרי", 8: "חשוון", 9: "כסלו", 10: "טבת", 11: "שבט", 12: "אדר", 13: "אדר ב'"}
        letters = ["", "א'", "ב'", "ג'", "ד'", "ה'", "ו'", "ז'", "ח'", "ט'", "י'", "י\"א", "י\"ב", "י\"ג", "י\"ד", "ט\"ו", "ט\"ז", "י\"ז", "י\"ח", "י\"ט", "כ'", "כ\"א", "כ\"ב", "כ\"ג", "כ\"ד", "כ\"ה", "כ\"ו", "כ\"ז", "כ\"ח", "כ\"ט", "ל'"]
        day_str = letters[hd] if hd < len(letters) else str(hd)
        hebrew_date = f"{day_str} {months.get(hm, '')} תשפ\"ז"
        greg = today.strftime("%d.%m.%Y")
        return hebrew_date, greg
    except Exception as e:
        print(f"Hebrew date failed: {e}")
        return datetime.now().strftime("%d.%m.%Y"), datetime.now().strftime("%d.%m.%Y")

def get_or_create_folder(service, parent_id, name):
    res = service.files().list(q=f"'{parent_id}' in parents and name='{name}' and mimeType='application/vnd.google-apps.folder' and trashed=false", fields="files(id,name)").execute()
    files = res.get("files", [])
    if files:
        return files[0]["id"]
    folder = service.files().create(body={"name": name, "mimeType": "application/vnd.google-apps.folder", "parents": [parent_id]}, fields="id").execute()
    return folder.get("id")

def upload_to_drive(updates, now_local, base_dir, all_media_files):
    from googleapiclient.http import MediaFileUpload
    service = get_drive_service()
    root_id = os.environ.get("TELEGRAM_DRIVE_FOLDER_ID") or os.environ.get("DRIVE_FOLDER_ID")
    if not root_id:
        log("אין תיקיית דרייב - צריך DRIVE_FOLDER_ID")
        return False
    # אם אין תיקייה מיוחדת לטלגרם, יוצר תיקיית 'טלגרם' בתוך התיקייה הראשית
    if not os.environ.get("TELEGRAM_DRIVE_FOLDER_ID"):
        root_id = get_or_create_folder(service, root_id, "טלגרם")
    try:
        res = service.files().list(q=f"'{root_id}' in parents and mimeType='application/vnd.google-apps.folder'", fields="files(name)").execute()
        count = len([f for f in res.get("files", []) if f["name"].startswith("העלאה")])
    except Exception:
        count = 0
    hebrew_date, greg = get_hebrew_date_str()
    folder_name = f"העלאה {count+1} - {hebrew_date} - {greg} - טלגרם"
    log(f"יוצר תיקייה חדשה בדרייב: {folder_name}")
    folder = service.files().create(body={"name": folder_name, "mimeType": "application/vnd.google-apps.folder", "parents": [root_id]}, fields="id").execute()
    folder_id = folder.get("id")

    now_str = now_local.strftime("%d/%m/%Y %H:%M")
    file_stamp = now_local.strftime("%Y-%m-%d_%H-%M")
    html_body = build_html_email(updates, now_str)
    html_filename = f"telegram_news_{file_stamp}.html"
    html_path = os.path.join(base_dir, html_filename)
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html_body)

    # קובץ טקסט
    plain_lines = [f"סיכום עדכוני טלגרם חדשים ({now_str}):", "=" * 45, ""]
    for item in updates:
        t = f"[{item['time']}] " if item["time"] else ""
        plain_lines.append(f"{item['channel']} - {t}{item['plain_text']}")
        plain_lines.append(f"קישור: {item['link']}\n")
    txt_path = os.path.join(base_dir, f"telegram_news_{file_stamp}.txt")
    with open(txt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(plain_lines))

    # זיפ עם הכל - HTML + תמונות + סרטונים
    zip_filename = f"telegram_news_{file_stamp}.zip"
    zip_path = os.path.join(tempfile.gettempdir(), zip_filename)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(html_filename, html_body.encode("utf-8"))
        zf.writestr(f"telegram_news_{file_stamp}.txt", "\n".join(plain_lines).encode("utf-8"))
        for fname, fpath in all_media_files:
            # שומר בתוך הזיפ לפי תיקייה
            if "/images/" in fpath or "\\images\\" in fpath:
                arc = f"images/{fname}"
            elif "/videos/" in fpath or "\\videos\\" in fpath:
                arc = f"videos/{fname}"
            else:
                arc = fname
            zf.write(fpath, arc)

    # מעלה לדרייב: HTML + TXT + ZIP + כל מדיה בנפרד
    def upload_file(path, name, mime):
        media = MediaFileUpload(path, mimetype=mime, resumable=True)
        service.files().create(body={"name": name, "parents": [folder_id]}, media_body=media, fields="id").execute()
        log(f"הועלה לדרייב: {name}")

    upload_file(html_path, html_filename, "text/html")
    upload_file(txt_path, f"telegram_news_{file_stamp}.txt", "text/plain")
    upload_file(zip_path, zip_filename, "application/zip")
    for fname, fpath in all_media_files:
        mime = "video/mp4" if fpath.lower().endswith((".mp4", ".mov", ".webm")) else "image/jpeg"
        if fpath.lower().endswith(".png"):
            mime = "image/png"
        if fpath.lower().endswith(".webp"):
            mime = "image/webp"
        upload_file(fpath, fname, mime)

    log(f"סיום: {len(updates)} הודעות הועלו ל-{folder_name}")
    return True

if __name__ == "__main__":
    os.makedirs(BASE_DIR, exist_ok=True)
    history = load_history()
    now_local = datetime.now(LOCAL_TZ)
    start_of_today_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    all_updates = []
    all_new_ids = []
    for ch in CHANNELS:
        updates, new_ids = fetch_channel_updates(ch, history, start_of_today_local)
        all_updates.extend(updates)
        all_new_ids.extend(new_ids)
        time.sleep(1.5)
    if not all_updates:
        log("אין עדכוני טלגרם חדשים.")
    else:
        all_media = download_media_for_drive(all_updates, BASE_DIR)
        if upload_to_drive(all_updates, now_local, BASE_DIR, all_media):
            save_history(all_new_ids)
            log("ההיסטוריה נשמרה - לא ירד שוב גם אם תמחק בדרייב")
        else:
            log("העלאה לדרייב נכשלה - ההיסטוריה לא נשמרה, ינסה שוב בפעם הבאה")
