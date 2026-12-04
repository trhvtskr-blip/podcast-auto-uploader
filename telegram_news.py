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
    {"name": "ינון מגל", "username": "yinonews"},
    {"name": "יותם זמרי", "username": "Yotamzimritelegram"},
    {"name": "חדשות הפרגוד", "username": "Moshepargod"},
    {"name": "תמיר מורג", "username": "tamirmorag14"},
    {"name": "שלמה פילבר", "username": "filbers"},
]

CHANNEL_ACCENTS = {
    "עמית סגל": "#2481cc",
    "ינון מגל": "#0088cc",
    "יותם זמרי": "#2e7d32",
    "חדשות הפרגוד": "#6a1b9a",
    "תמיר מורג": "#c25900",
    "שלמה פילבר": "#00695c",
}

CHANNEL_ANCHORS = {
    "עמית סגל": "sec-amitsegal",
    "ינון מגל": "sec-yinonews",
    "יותם זמרי": "sec-yotamzimri",
    "חדשות הפרגוד": "sec-moshepargod",
    "תמיר מורג": "sec-tamirmorag14",
    "שלמה פילבר": "sec-filbers",
}

BASE_DIR = "podcasts"
HISTORY_FILE = os.path.join(BASE_DIR, "downloaded_telegram.txt")
MAX_MESSAGES_PER_RUN = 150
MAX_PAGES_PER_CHANNEL = 6
ONLY_FROM_START_OF_DAY = False
DOWNLOAD_VIDEOS = True
MAX_VIDEO_BYTES = 12 * 1024 * 1024  # מגבלת 12MB לסרטון בודד
MAX_ZIP_BYTES = 18 * 1024 * 1024    # שמירה מתחת למגבלת הגודל של Gmail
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


def _clean_html_fragment(fragment) -> tuple[str, str]:
  plain_copy = BeautifulSoup(str(fragment), "html.parser")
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


def extract_message_content(msg_div) -> dict:
  text_el = msg_div.select_one(".tgme_widget_message_text")
  msg_html, plain_text = _clean_html_fragment(text_el) if text_el else ("", "")

  quote_author = ""
  quote_html = ""
  quote_plain = ""

  fwd_el = msg_div.select_one(".tgme_widget_message_forwarded_from")
  reply_el = msg_div.select_one(".tgme_widget_message_reply")

  if fwd_el:
    author_el = fwd_el.select_one(
        ".tgme_widget_message_forwarded_from_name, a, span"
    )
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

  return {
      "html_text": msg_html,
      "plain_text": plain_text,
      "quote_author": quote_author,
      "quote_html": quote_html,
      "quote_plain": quote_plain,
  }


def extract_media_info(msg_div) -> dict:
  photo_urls: list[str] = []
  video_urls: list[str] = []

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

  for vid_el in msg_div.select("video"):
    src = (vid_el.get("src") or "").strip()
    if src and src not in video_urls:
      video_urls.append(src)
    for src_tag in vid_el.select("source[src]"):
      s_url = (src_tag.get("src") or "").strip()
      if s_url and s_url not in video_urls:
        video_urls.append(s_url)

  has_video = bool(
      video_urls or msg_div.select_one(".tgme_widget_message_video_wrap, video")
  )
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
      "video_urls": video_urls,
      "has_video": has_video,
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


def guess_ext(url: str, content_type: str, default_ext: str) -> str:
  ct = (content_type or "").split(";")[0].strip().lower()
  ext_map = {
      "image/jpeg": ".jpg",
      "image/jpg": ".jpg",
      "image/png": ".png",
      "image/webp": ".webp",
      "image/gif": ".gif",
      "video/mp4": ".mp4",
      "video/webm": ".webm",
      "video/quicktime": ".mov",
  }
  if ct in ext_map:
    return ext_map[ct]

  guessed = mimetypes.guess_extension(ct) if ct else ""
  if guessed and guessed != ".jpe":
    return guessed

  path_ext = os.path.splitext(urlparse(url).path)[1].lower()
  if path_ext in {
      ".jpg",
      ".jpeg",
      ".png",
      ".webp",
      ".gif",
      ".mp4",
      ".webm",
      ".mov",
  }:
    return ".jpg" if path_ext == ".jpeg" else path_ext

  return default_ext


def download_media_for_zip(updates: list[dict]) -> dict[str, bytes]:
  zip_media: dict[str, bytes] = {}
  total_bytes_so_far = 0
  img_counter = 0
  vid_counter = 0

  for item in updates:
    item["local_images"] = []
    item["local_videos"] = []
    safe_post_id = re.sub(r"[^A-Za-z0-9_-]+", "_", item["id"])

    for raw_url in item.get("photo_urls") or []:
      if total_bytes_so_far >= MAX_ZIP_BYTES:
        break
      if not (
          raw_url.startswith("https://") or raw_url.startswith("http://")
      ):
        continue
      try:
        resp = requests.get(raw_url, headers=HEADERS, timeout=25)
        resp.raise_for_status()
        data = resp.content
        if not data or len(data) < 200:
          continue
        if total_bytes_so_far + len(data) > MAX_ZIP_BYTES:
          continue
        content_type = resp.headers.get("Content-Type", "")
        if content_type and not content_type.lower().startswith("image/"):
          continue

        img_counter += 1
        ext = guess_ext(raw_url, content_type, ".jpg")
        zip_member_path = f"images/{img_counter:02d}_{safe_post_id}{ext}"
        zip_media[zip_member_path] = data
        total_bytes_so_far += len(data)
        item["local_images"].append(zip_member_path)
      except Exception as e:
        log(f"Failed downloading image ({raw_url}): {e}")

    if DOWNLOAD_VIDEOS:
      for raw_url in item.get("video_urls") or []:
        if total_bytes_so_far >= MAX_ZIP_BYTES:
          log("Reached MAX_ZIP_BYTES budget; skipping remaining videos.")
          break
        if not (
            raw_url.startswith("https://") or raw_url.startswith("http://")
        ):
          continue
        try:
          with requests.get(
              raw_url, headers=HEADERS, stream=True, timeout=45
          ) as resp:
            resp.raise_for_status()
            content_type = resp.headers.get("Content-Type", "")
            if content_type and not content_type.lower().startswith("video/"):
              continue

            chunks = []
            vid_bytes = 0
            skipped = False
            for chunk in resp.iter_content(chunk_size=65536):
              if not chunk:
                continue
              vid_bytes += len(chunk)
              if (
                  vid_bytes > MAX_VIDEO_BYTES
                  or (total_bytes_so_far + vid_bytes) > MAX_ZIP_BYTES
              ):
                log(f"Skipping video ({raw_url}): size budget limit.")
                skipped = True
                break
              chunks.append(chunk)

            if skipped or vid_bytes < 1000:
              continue

            vid_counter += 1
            ext = guess_ext(raw_url, content_type, ".mp4")
            zip_member_path = f"videos/{vid_counter:02d}_{safe_post_id}{ext}"
            blob = b"".join(chunks)
            zip_media[zip_member_path] = blob
            total_bytes_so_far += len(blob)
            item["local_videos"].append(zip_member_path)
        except Exception as e:
          log(f"Failed downloading video ({raw_url}): {e}")

  log(
      f"Downloaded {img_counter} images and {vid_counter} videos "
      f"({total_bytes_so_far / (1024 * 1024):.1f} MB) for ZIP archive."
  )
  return zip_media


def fetch_channel_updates(
    channel: dict, history: set[str], start_of_today_local: datetime
) -> tuple[list[dict], list[str]]:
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

    if ONLY_FROM_START_OF_DAY:
      first_dt = parse_message_local_dt(boxes[0])
      if first_dt is not None and first_dt < start_of_today_local:
        log(
            f"First message on page {page_num + 1} is older than start of"
            " today. Stopping pagination."
        )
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

    content = extract_message_content(box)
    msg_html = content["html_text"]
    plain_text = content["plain_text"]
    media = extract_media_info(box)

    if not plain_text and not media["label"]:
      continue

    if not plain_text and media["label"]:
      plain_text = f"[פוסט {media['label']} ללא טקסט]"
      msg_html = (
          f"<span style='color:#6b7280;font-style:italic;'>"
          f"[{html.escape(media['label'])} ללא טקסט]</span>"
      )

    timestamp_str = (
        msg_local_dt.strftime("%d/%m %H:%M") if msg_local_dt else ""
    )
    post_link = f"https://t.me/{data_post}"
    new_updates.append({
        "id": entry_id,
        "channel": name,
        "time": timestamp_str,
        "html_text": msg_html,
        "plain_text": plain_text,
        "quote_author": content["quote_author"],
        "quote_html": content["quote_html"],
        "media_label": media["label"],
        "photo_urls": media["photo_urls"],
        "video_urls": media["video_urls"],
        "has_video": media["has_video"],
        "local_images": [],
        "local_videos": [],
        "link": post_link,
    })
    new_ids.append(entry_id)

  log(
      f"Found {len(new_updates)} new messages for {name}"
      f" (skipped {skipped_old} before start of today)."
  )
  return new_updates, new_ids


def build_html_email(updates: list[dict], now_str: str) -> str:
  grouped: dict[str, list[dict]] = {}
  for item in updates:
    grouped.setdefault(item["channel"], []).append(item)

  nav_links = []
  feed_items = []

  for idx, (channel_name, items) in enumerate(grouped.items()):
    accent = CHANNEL_ACCENTS.get(channel_name, "#2481cc")
    anchor = CHANNEL_ANCHORS.get(channel_name) or f"sec-channel-{idx}"
    nav_links.append(
        f'<a href="#{html.escape(anchor)}">{html.escape(channel_name)}'
        f" ({len(items)})</a>"
    )

    feed_items.append(
        f'<div id="{html.escape(anchor)}" class="channel-divider" '
        f'style="border-right-color:{accent};color:{accent};">'
        f"{html.escape(channel_name)} • {len(items)} הודעות</div>"
    )

    for item in items:
      time_text = html.escape(item["time"]) if item["time"] else ""
      images_to_render = item.get("local_images") or item.get("photo_urls") or []
      photo_blocks = []
      for src_url in images_to_render:
        if (
            src_url.startswith("images/")
            or src_url.startswith("https://")
            or src_url.startswith("http://")
        ):
          safe_src = html.escape(src_url)
          photo_blocks.append(
              f"<a class='photo-link' href='{html.escape(item['link'])}' "
              f"target='_blank' rel='noopener noreferrer'>"
              f"<img class='msg-photo' src='{safe_src}' alt='תמונה מהפוסט'>"
              f"</a>"
          )

      video_blocks = []
      for vid_path in item.get("local_videos") or []:
        safe_vid = html.escape(vid_path)
        video_blocks.append(
            f"<div class='video-wrap'><video class='msg-video' controls"
            f" preload='metadata' src='{safe_vid}'></video></div>"
        )

      quote_block = ""
      if item.get("quote_author") or item.get("quote_html"):
        q_author = (
            f"<div class='tg-quote-author'"
            f" style='color:{accent};'>{html.escape(item['quote_author'])}</div>"
            if item.get("quote_author")
            else ""
        )
        q_body = (
            f"<div class='tg-quote-text'>{item['quote_html']}</div>"
            if item.get("quote_html")
            else ""
        )
        quote_block = (
            f"<div class='tg-quote' style='border-right-color:{accent};'>"
            f"{q_author}{q_body}</div>"
        )

      show_badge = bool(item.get("media_label")) and (
          not photo_blocks and not video_blocks
      )
      media_badge = (
          f"<span class='media-tag'>{html.escape(item['media_label'])}</span>"
          if show_badge
          else ""
      )

      body_block = (
          f"<div class='tg-text'>{item['html_text']}</div>"
          if item.get("html_text")
          else ""
      )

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
  body {{
    margin: 0;
    padding: 0;
    background-color: #8fb3c9;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Noto Sans Hebrew", Arial, sans-serif;
    color: #0f1419;
    direction: rtl;
    text-align: right;
  }}
  .tg-page {{
    max-width: 720px;
    margin: 0 auto;
    min-height: 100vh;
    background-color: #8fb3c9;
    background-image:
      radial-gradient(rgba(255, 255, 255, 0.14) 1.2px, transparent 1.2px),
      radial-gradient(rgba(30, 68, 92, 0.12) 1.2px, transparent 1.2px);
    background-size: 28px 28px;
    background-position: 0 0, 14px 14px;
    padding-bottom: 36px;
  }}
  .tg-topbar {{
    position: sticky;
    top: 0;
    z-index: 20;
    background: #ffffff;
    box-shadow: 0 1px 4px rgba(15, 20, 25, 0.14);
    border-bottom: 1px solid #e6ecf0;
  }}
  .tg-topbar-main {{
    padding: 10px 16px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
  }}
  .tg-title {{
    font-size: 16px;
    font-weight: 700;
    color: #0f1419;
  }}
  .tg-sub {{
    font-size: 12px;
    color: #657786;
  }}
  .tg-pill {{
    background: #eef6fc;
    color: #2481cc;
    font-size: 12px;
    font-weight: 600;
    padding: 5px 10px;
    border-radius: 999px;
    white-space: nowrap;
  }}
  .tg-nav {{
    display: flex;
    gap: 8px;
    padding: 0 14px 10px;
    overflow-x: auto;
  }}
  .tg-nav a {{
    text-decoration: none;
    font-size: 12.5px;
    font-weight: 600;
    color: #2481cc;
    background: #f2f7fb;
    padding: 5px 11px;
    border-radius: 999px;
    white-space: nowrap;
    border: 1px solid #dce9f2;
  }}
  .tg-nav a:hover {{
    background: #e3f0fa;
  }}
  .tg-feed {{
    padding: 14px 12px;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }}
  .channel-divider {{
    align-self: center;
    margin: 8px 0 2px;
    background: rgba(255, 255, 255, 0.94);
    font-size: 13px;
    font-weight: 700;
    padding: 4px 14px;
    border-radius: 999px;
    box-shadow: 0 1px 2px rgba(15, 20, 25, 0.12);
    border-right: 3px solid #2481cc;
  }}
  .tg-bubble {{
    background: #ffffff;
    border-radius: 14px 4px 14px 14px;
    padding: 8px 12px 8px;
    width: fit-content;
    min-width: 145px;
    max-width: 86%;
    box-shadow: 0 1px 2px rgba(15, 20, 25, 0.14);
  }}
  .photo-link, .video-wrap {{
    display: block;
    margin: 2px 0 8px;
  }}
  .msg-photo, .msg-video {{
    display: block;
    max-width: 100%;
    max-height: 460px;
    width: auto;
    height: auto;
    border-radius: 10px;
  }}
  .tg-quote {{
    border-right: 3px solid #2481cc;
    background: #f2f7fb;
    border-radius: 6px;
    padding: 6px 10px;
    margin: 2px 0 8px;
    font-size: 13.5px;
    line-height: 1.45;
    color: #22303c;
  }}
  .tg-quote-author {{
    font-size: 12px;
    font-weight: 700;
    margin-bottom: 2px;
  }}
  .tg-text {{
    font-size: 15px;
    line-height: 1.52;
    color: #0f1419;
    word-wrap: break-word;
    overflow-wrap: anywhere;
  }}
  .tg-text a, .tg-quote-text a {{
    color: #168acd;
    text-decoration: none;
  }}
  .tg-text a:hover, .tg-quote-text a:hover {{
    text-decoration: underline;
  }}
  .media-tag {{
    display: inline-block;
    margin-top: 6px;
    font-size: 11.5px;
    color: #2481cc;
    background: #edf6fc;
    padding: 2px 8px;
    border-radius: 6px;
  }}
  .tg-meta-row {{
    margin-top: 4px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 14px;
  }}
  .tg-open-link {{
    font-size: 11.5px;
    color: #2481cc;
    text-decoration: none;
    font-weight: 600;
  }}
  .tg-time {{
    font-size: 11px;
    color: #7c8b99;
    margin-right: auto;
  }}
</style>
</head>
<body>
  <div class="tg-page">
    <header class="tg-topbar">
      <div class="tg-topbar-main">
        <div>
          <div class="tg-title">עדכוני טלגרם</div>
          <div class="tg-sub">{html.escape(now_str)}</div>
        </div>
        <div class="tg-pill">{len(updates)} הודעות</div>
      </div>
      <nav class="tg-nav">
        {''.join(nav_links)}
      </nav>
    </header>
    <main class="tg-feed">
      {''.join(feed_items)}
    </main>
  </div>
</body>
</html>"""


def send_digest_email(updates: list[dict], now_local: datetime) -> bool:
  sender = (
      os.environ.get("EMAIL_USER")
      or os.environ.get("FROM_EMAIL")
      or os.environ.get("EMAIL_ADDRESS")
  )
  password = os.environ.get("EMAIL_PASS") or os.environ.get("EMAIL_PASSWORD")
  receiver = os.environ.get("TO_EMAIL") or os.environ.get("EMAIL_TO") or sender

  if not sender or not password or not receiver:
    log("Missing email credentials/recipient in environment variables.")
    return False

  zip_media = download_media_for_zip(updates)
  img_count = sum(1 for k in zip_media if k.startswith("images/"))
  vid_count = sum(1 for k in zip_media if k.startswith("videos/"))

  now_str = now_local.strftime("%d/%m/%Y %H:%M")
  file_stamp = now_local.strftime("%Y-%m-%d_%H-%M")

  plain_lines = [f"סיכום עדכוני טלגרם חדשים ({now_str}):", "=" * 45, ""]
  for item in updates:
    t = f"[{item['time']}] " if item["time"] else ""
    plain_lines.append(f"{item['channel']} - {t}{item['plain_text']}")
    if item.get("local_images"):
      plain_lines.append(f"תמונות בזיפ: {', '.join(item['local_images'])}")
    if item.get("local_videos"):
      plain_lines.append(f"סרטונים בזיפ: {', '.join(item['local_videos'])}")
    plain_lines.append(f"קישור: {item['link']}\n")
  plain_body = "\n".join(plain_lines)

  html_body = build_html_email(updates, now_str)

  zip_filename = f"telegram_news_{file_stamp}.zip"
  zip_path = os.path.join(tempfile.gettempdir(), zip_filename)

  with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
    zf.writestr(f"telegram_news_{file_stamp}.html", html_body.encode("utf-8"))
    zf.writestr(f"telegram_news_{file_stamp}.txt", plain_body.encode("utf-8"))
    for member_path, media_bytes in zip_media.items():
      zf.writestr(member_path, media_bytes)

  msg = EmailMessage()
  msg["Subject"] = f"עדכוני חדשות מטלגרם ({len(updates)} הודעות) - {now_str}"
  msg["From"] = sender
  msg["To"] = receiver
  msg.set_content(
      f"מצורף קובץ ZIP עם {len(updates)} עדכוני חדשות חדשים מטלגרם ({now_str})"
      f", {img_count} תמונות ו-{vid_count} סרטונים.\n"
      "בתוך הקובץ תמצא גרסת HTML מעוצבת בסגנון טלגרם, גרסת טקסט (TXT)"
      " ותיקיות images/ ו-videos/."
  )

  with open(zip_path, "rb") as f:
    msg.add_attachment(
        f.read(),
        maintype="application",
        subtype="zip",
        filename=zip_filename,
    )

  smtp_server = os.environ.get("SMTP_SERVER") or "smtp.gmail.com"
  smtp_port = int(os.environ.get("SMTP_PORT") or "587")

  try:
    with smtplib.SMTP(smtp_server, smtp_port, timeout=120) as server:
      server.starttls()
      server.login(sender, password)
      server.send_message(msg)
    log(
        f"Successfully sent Telegram ZIP ({zip_filename}) with {len(updates)}"
        f" updates, {img_count} images, and {vid_count} videos."
    )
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
  start_of_today_local = now_local.replace(
      hour=0, minute=0, second=0, microsecond=0
  )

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
