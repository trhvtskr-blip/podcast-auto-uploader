import html
import mimetypes
import os
import re
import smtplib
import tempfile
import time
import zipfile
from datetime import datetime
from email.message import EmailMessage
from urllib.parse import urlparse
from zoneinfo import ZoneInfo
from bs4 import BeautifulSoup
import requests

# --- הגדרת ערוצי הטלגרם למעקב ---
CHANNELS = [
    {"name": "עמית סגל", "username": "amitsegal"},
    {"name": "ינון מגל", "username": "yinonmagal"},
    {"name": "יותם זמרי", "username": "Yotamzimritelegram"},
    {"name": "חדשות הפרגוד", "username": "Moshepargod"},
]

BASE_DIR = "podcasts"
HISTORY_FILE = os.path.join(BASE_DIR, "downloaded_telegram.txt")
MAX_MESSAGES_PER_RUN = 120
MAX_PAGES_PER_CHANNEL = 6  # גלילה של עד 6 עמודים אחורה
ONLY_FROM_START_OF_DAY = True
LOCAL_TZ = ZoneInfo("Asia/Jerusalem")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}


def log(msg: str) -> None:
    print(msg, flush=True)


def load_history(path: str = HISTORY_FILE) -> set[str]:
    os.makedirs(BASE_DIR, exist_ok=True)
    if not os.path.exists(path):
        return set()
    with open(path, "r", encoding="utf-8") as f:
        return {line.strip() for line in f if line.strip()}


def save_history(entry_ids: list[str], path: str = HISTORY_FILE) -> None:
    if not entry_ids:
        return
    os.makedirs(BASE_DIR, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for eid in entry_ids:
            f.write(f"{eid}\n")


def extract_message_html_and_text(msg_div) -> tuple[str, str]:
    text_el = msg_div.select_one(".tgme_widget_message_text")
    if not text_el:
        return "", ""

    plain_copy = BeautifulSoup(str(text_el), "html.parser")
    for br in plain_copy.find_all("br"):
        br.replace_with("\n")
    for a in plain_copy.find_all("a", href=True):
        href = a["href"].strip()
        label = a.get_text(strip=True)
        if href and href != label and not href.startswith("tg://"):
            a.replace_with(f"{label} ({href})")
    plain_lines = [
        re.sub(r"[ \t]+", " ", line).strip()
        for line in plain_copy.get_text().splitlines()
    ]
    plain_text = "\n".join(line for line in plain_lines if line).strip()

    html_copy = BeautifulSoup(str(text_el), "html.parser")
    for a in html_copy.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith("http://") or href.startswith("https://"):
            a["href"] = href
            a["target"] = "_blank"
            a["rel"] = "noopener noreferrer"
            a["style"] = "color: #1a73e8; text-decoration: underline;"
        elif href.startswith("tg://"):
            a.replace_with(html.escape(a.get_text()))

    for tag in html_copy.find_all(["script", "style"]):
        tag.decompose()

    inner_html = "".join(str(child) for child in html_copy.contents).strip()
    inner_html = re.sub(r"(?:<br\s*/?>\s*){3,}", "<br><br>", inner_html)
    return inner_html, plain_text


def extract_media_info(msg_div) -> dict:
    photo_urls: list[str] = []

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

    has_video = bool(msg_div.select_one(".tgme_widget_message_video_wrap, video"))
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

    return {
        "photo_urls": photo_urls,
        "label": " / ".join(media_labels),
    }


def parse_message_local_dt(msg_div) -> datetime | None:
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


def guess_image_ext(url: str, content_type: str) -> str:
    ct = (content_type or "").split(";")[0].strip().lower()
    ext_map = {
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/gif": ".gif",
    }
    if ct in ext_map:
        return ext_map[ct]

    guessed = mimetypes.guess_extension(ct) if ct else ""
    if guessed:
        return ".jpg" if guessed == ".jpe" else guessed

    path_ext = os.path.splitext(urlparse(url).path)[1].lower()
    if path_ext in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
        return ".jpg" if path_ext == ".jpeg" else path_ext

    return ".jpg"


def download_images_for_zip(updates: list[dict]) -> dict[str, bytes]:
    zip_images: dict[str, bytes] = {}
    img_counter = 0

    for item in updates:
        item["local_images"] = []
        for raw_url in item.get("photo_urls") or []:
            if not (raw_url.startswith("https://") or raw_url.startswith("http://")):
                continue
            try:
                resp = requests.get(raw_url, headers=HEADERS, timeout=25)
                resp.raise_for_status()
                data = resp.content
                if not data or len(data) < 200:
                    continue
                content_type = resp.headers.get("Content-Type", "")
                if content_type and not content_type.lower().startswith("image/"):
                    continue

                img_counter += 1
                ext = guess_image_ext(raw_url, content_type)
                safe_post_id = re.sub(r"[^A-Za-z0-9_-]+", "_", item["id"])
                zip_member_path = f"images/{img_counter:02d}_{safe_post_id}{ext}"
                zip_images[zip_member_path] = data
                item["local_images"].append(zip_member_path)
            except Exception as e:
                log(f"Failed downloading image ({raw_url}): {e}")

    log(f"Downloaded {len(zip_images)} images for ZIP archive.")
    return zip_images


def fetch_channel_updates(channel: dict, history: set[str], start_of_today_local: datetime) -> tuple[list[dict], list[str]]:
    name = channel["name"]
    username = channel["username"].lstrip("@").strip()
    url = f"https://t.me/s/{username}"

    log(f"--- Fetching Telegram channel: {name} ({url}) ---")
    
    message_boxes = []
    before_id = None

    for page_num in range(MAX_PAGES_PER_CHANNEL):
        page_url = f"{url}?before={before_id}" if before_id else url
        log(f"Fetching page {page_num + 1} for {name}: {page_url}")
        try:
            resp = requests.get(page_url, headers=HEADERS, timeout=30)
            resp.raise_for_status()
        except Exception as e:
            log(f"Failed fetching {name} ({page_url}): {e}")
            break

        soup = BeautifulSoup(resp.text, "html.parser")
        boxes = soup.select(".tgme_widget_message")
        if not boxes:
            log(f"No more message boxes found for {name} on page {page_num + 1}.")
            break

        message_boxes = boxes + message_boxes

        first_dt = parse_message_local_dt(boxes[0])
        if ONLY_FROM_START_OF_DAY and first_dt is not None and first_dt < start_of_today_local:
            log(f"First message on page {page_num + 1} is older than start of today. Stopping pagination.")
            break

        first_post = (boxes[0].get("data-post") or "").strip()
        if "/" not in first_post:
            break
        next_before = first_post.split("/", 1)[1]
        if not next_before.isdigit() or next_before == before_id:
            log("No further pagination ID progression. Stopping.")
            break
        before_id = next_before
        time.sleep(0.8)

    if not message_boxes:
        log(f"No valid public messages found for {name}.")
        return [], []

    recent_boxes = message_boxes[-MAX_MESSAGES_PER_RUN:]
    new_updates = []
    new_ids = []
    skipped_old = 0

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
                skipped_old += 1
                continue

        msg_html, plain_text = extract_message_html_and_text(box)
        media = extract_media_info(box)

        if not plain_text and not media["label"]:
            continue

        if not plain_text and media["label"]:
            plain_text = f"[פוסט {media['label']} ללא טקסט]"
            msg_html = f"<span style='color:#5f6368;font-style:italic;'>[{html.escape(media['label'])} ללא טקסט]</span>"

        timestamp_str = msg_local_dt.strftime("%d/%m %H:%M") if msg_local_dt else ""
        post_link = f"https://t.me/{data_post}"
        new_updates.append({
            "id": entry_id,
            "channel": name,
            "time": timestamp_str,
            "html_text": msg_html,
            "plain_text": plain_text,
            "media_label": media["label"],
            "photo_urls": media["photo_urls"],
            "local_images": [],
            "link": post_link
        })
        new_ids.append(entry_id)

    log(f"Found {len(new_updates)} new messages for {name} (skipped {skipped_old} before start of today).")
    return new_updates, new_ids


def build_html_email(updates: list[dict], now_str: str) -> str:
    grouped: dict[str, list[dict]] = {}
    for item in updates:
        grouped.setdefault(item["channel"], []).append(item)

    sections_html = []
    for channel_name, items in grouped.items():
        cards_html = []
        for item in items:
            time_badge = f"<span style='color:#666;font-size:12px;margin-left:8px;'>{html.escape(item['time'])}</span>" if item["time"] else ""
            media_tag = f"<div style='margin-top:8px;font-size:12px;color:#0b57d0;'>מדיה בפוסט: {html.escape(item['media_label'])}</div>" if item["media_label"] else ""
            
            images_to_render = item.get("local_images") or item.get("photo_urls") or []
            photo_blocks = []
            for src_url in images_to_render:
                if src_url.startswith("images/") or src_url.startswith("https://") or src_url.startswith("http://"):
                    safe_src = html.escape(src_url)
                    photo_blocks.append(f"<div style='margin-top:10px;'><a href='{html.escape(item['link'])}' target='_blank' rel='noopener noreferrer'><img src='{safe_src}' alt='תמונה מהפוסט' style='max-width:100%;height:auto;border-radius:8px;border:1px solid #e0e0e0;'></a></div>")

            card = f"""
            <div style="background:#ffffff;border:1px solid #e5e7eb;border-radius:10px;padding:14px 16px;margin-bottom:12px;">
              <div style="margin-bottom:8px;">{time_badge}</div>
              <div style="font-size:15px;line-height:1.65;color:#111827;word-wrap:break-word;">
                {item['html_text']}
              </div>
              {media_tag}
              {''.join(photo_blocks)}
              <div style="margin-top:10px;font-size:13px;">
                <a href="{html.escape(item['link'])}" target="_blank" rel="noopener noreferrer" style="color:#1a73e8;text-decoration:none;font-weight:600;">
                  לצפייה בפוסט בטלגרם ←
                </a>
              </div>
            </div>
            """
            cards_html.append(card)

        section = f"""
        <div style="margin-bottom:26px;">
          <h2 style="margin:0 0 12px 0;padding:8px 12px;background:#eef2ff;border-right:4px solid #3b82f6;border-radius:6px;font-size:18px;color:#1e3a8a;">
            {html.escape(channel_name)} ({len(items)})
          </h2>
          {''.join(cards_html)}
        </div>
        """
        sections_html.append(section)

    return f"""<!DOCTYPE html>
<html dir="rtl" lang="he">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body dir="rtl" style="margin:0;padding:0;background:#f3f4f6;font-family:Arial,Helvetica,'Noto Sans Hebrew',sans-serif;direction:rtl;text-align:right;">
  <div style="max-width:680px;margin:0 auto;padding:20px;">
    <div style="background:#111827;color:#ffffff;padding:16px 20px;border-radius:12px;margin-bottom:20px;">
      <h1 style="margin:0 0 4px 0;font-size:20px;">עדכוני חדשות מטלגרם ({len(updates)} הודעות)</h1>
      <div style="font-size:13px;color:#d1d5db;">הופק בתאריך {html.escape(now_str)}</div>
    </div>
    {''.join(sections_html)}
  </div>
</body>
</html>"""


def send_digest_email(updates: list[dict], now_local: datetime) -> bool:
    sender = os.environ.get("EMAIL_USER") or os.environ.get("FROM_EMAIL") or os.environ.get("EMAIL_ADDRESS")
    password = os.environ.get("EMAIL_PASS") or os.environ.get("EMAIL_PASSWORD")
    receiver = os.environ.get("TO_EMAIL") or os.environ.get("EMAIL_TO") or sender

    if not sender or not password or not receiver:
        log("Missing email credentials/recipient in environment variables.")
        return False

    zip_images = download_images_for_zip(updates)

    now_str = now_local.strftime("%d/%m/%Y %H:%M")
    file_stamp = now_local.strftime("%Y-%m-%d_%H-%M")

    plain_lines = [f"סיכום עדכוני טלגרם חדשים ({now_str}):", "=" * 45, ""]
    for item in updates:
        t = f"[{item['time']}] " if item["time"] else ""
        plain_lines.append(f"{item['channel']} - {t}{item['plain_text']}")
        if item.get("local_images"):
            plain_lines.append(f"תמונות בזיפ: {', '.join(item['local_images'])}")
        plain_lines.append(f"קישור: {item['link']}\n")
    plain_body = "\n".join(plain_lines)

    html_body = build_html_email(updates, now_str)

    zip_filename = f"telegram_news_{file_stamp}.zip"
    zip_path = os.path.join(tempfile.gettempdir(), zip_filename)

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"telegram_news_{file_stamp}.html", html_body.encode("utf-8"))
        zf.writestr(f"telegram_news_{file_stamp}.txt", plain_body.encode("utf-8"))
        for img_member_path, img_bytes in zip_images.items():
            zf.writestr(img_member_path, img_bytes)

    msg = EmailMessage()
    msg["Subject"] = f"עדכוני חדשות מטלגרם ({len(updates)} הודעות) - {now_str}"
    msg["From"] = sender
    msg["To"] = receiver
    msg.set_content(
        f"מצורף קובץ ZIP עם {len(updates)} עדכוני חדשות חדשים מטלגרם ({now_str}) ו-{len(zip_images)} תמונות.\n"
        "בתוך הקובץ תמצא גרסת HTML מעוצבת, גרסת טקסט (TXT) ותיקיית images/."
    )

    with open(zip_path, "rb") as f:
        msg.add_attachment(f.read(), maintype="application", subtype="zip", filename=zip_filename)

    smtp_server = os.environ.get("SMTP_SERVER") or "smtp.gmail.com"
    smtp_port = int(os.environ.get("SMTP_PORT") or "587")

    try:
        with smtplib.SMTP(smtp_server, smtp_port, timeout=120) as server:
            server.starttls()
            server.login(sender, password)
            server.send_message(msg)
        log(f"Successfully sent Telegram ZIP ({zip_filename}) with {len(updates)} updates and {len(zip_images)} images.")
        return True
    except Exception as e:
        log(f"Failed sending Telegram ZIP email: {e}")
        return False
    finally:
        if os.path.exists(zip_path):
            try:
                os.remove(zip_path)
            except OSError:
                pass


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
        log("No new Telegram updates across all channels.")
    else:
        if send_digest_email(all_updates, now_local):
            save_history(all_new_ids)
