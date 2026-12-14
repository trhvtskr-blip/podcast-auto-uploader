import base64
import html
import os
import re
import smtplib
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import urlparse
import requests
from playwright.sync_api import sync_playwright

# ==========================================
# הגדרות
# ==========================================

CREATOR_URL = "https://jewishstatus.com/c/הסטטוס-של-וועלווא"
SUPABASE_BASE = "https://raiodurvjneoehnphkrs.supabase.co"

LATEST_COUNT = 5
MAX_MAIL_MB = 20

OUTPUT_DIR = Path("downloads")
OUTPUT_DIR.mkdir(exist_ok=True)
HTML_FILE = OUTPUT_DIR / "latest_statuses.html"
TEXT_FILE = OUTPUT_DIR / "latest_statuses.txt"

USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 13) "
    "AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"
)

JUNK_TEXT_PATTERNS = [
    "ADVERTISE WITH US",
    "Ads now run between status posts",
    "Put your business in front of everyone watching statuses",
    "Click here to message us on WhatsApp",
    "Creator not found",
    "This page may be private or removed",
    "JewishStatus.com",
]

MEDIA_EXTS = (".mp4", ".webm", ".mov", ".m4v", ".jpg", ".jpeg", ".png", ".webp", ".gif")

MIME_BY_EXT = {
    ".mp4": ("video", "mp4"),
    ".m4v": ("video", "mp4"),
    ".webm": ("video", "webm"),
    ".mov": ("video", "quicktime"),
    ".jpg": ("image", "jpeg"),
    ".jpeg": ("image", "jpeg"),
    ".png": ("image", "png"),
    ".webp": ("image", "webp"),
    ".gif": ("image", "gif"),
    ".html": ("text", "html"),
    ".txt": ("text", "plain"),
}


def log(msg: str) -> None:
    print(msg, flush=True)


def title(text: str) -> None:
    log("\n" + "=" * 65)
    log(text)
    log("=" * 65)


def is_junk_text(text: str) -> bool:
    t = text.strip()
    if not t:
        return True
    low = t.lower()
    return any(pat.lower() in low for pat in JUNK_TEXT_PATTERNS)


def is_junk_image(url: str) -> bool:
    lower = url.lower()
    return any(
        bad in lower
        for bad in (
            "/avatars/",
            "avatar",
            "logo",
            "favicon",
            "icon",
            "sprite",
            "contentsquare",
        )
    )


def normalize_media_url(raw: str) -> str:
    s = (raw or "").strip().strip('"').strip("'")
    if not s:
        return ""
    if s.startswith("http://") or s.startswith("https://"):
        return s
    if s.startswith("/storage/"):
        return f"{SUPABASE_BASE}{s}"
    if s.startswith("storage/"):
        return f"{SUPABASE_BASE}/{s}"
    low = s.lower()
    if any(ext in low for ext in MEDIA_EXTS) and " " not in s:
        clean_rel = s.lstrip("/")
        if "/object/" in clean_rel:
            return f"{SUPABASE_BASE}/{clean_rel}"
        return f"{SUPABASE_BASE}/storage/v1/object/public/{clean_rel}"
    return ""


def guess_extension(url: str, content_type: str) -> str:
    path = urlparse(url.split("?")[0]).path.lower()
    ct = content_type.lower()

    for ext in (".mp4", ".webm", ".mov", ".m4v", ".jpg", ".jpeg", ".png", ".webp", ".gif"):
        if path.endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext

    if "video/mp4" in ct:
        return ".mp4"
    if "video/webm" in ct:
        return ".webm"
    if "video/quicktime" in ct:
        return ".mov"
    if "image/jpeg" in ct:
        return ".jpg"
    if "image/png" in ct:
        return ".png"
    if "image/webp" in ct:
        return ".webp"
    if "image/gif" in ct:
        return ".gif"

    return ""


def download_media_file(url: str, prefix: str, seq: int) -> Path | None:
    clean_url = url.split("?")[0]
    if ".m3u8" in urlparse(clean_url).path.lower():
        return None

    try:
        resp = requests.get(
            url,
            headers={
                "Referer": "https://jewishstatus.com/",
                "User-Agent": USER_AGENT,
            },
            stream=True,
            timeout=30,
        )
        if resp.status_code != 200:
            log(f"דילוג (HTTP {resp.status_code}): {clean_url[:110]}")
            return None

        ct = resp.headers.get("Content-Type", "").lower()
        if "mpegurl" in ct or "x-mpegurl" in ct:
            return None

        ext = guess_extension(url, ct)
        if not ext:
            return None

        if ext in (".jpg", ".jpeg", ".png", ".webp", ".gif") and is_junk_image(clean_url):
            return None

        out_path = OUTPUT_DIR / f"{prefix}_{seq}{ext}"
        total = 0
        with open(out_path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=1024 * 256):
                if chunk:
                    f.write(chunk)
                    total += len(chunk)

        if total == 0:
            out_path.unlink(missing_ok=True)
            return None

        if ext in (".jpg", ".jpeg", ".png", ".webp", ".gif") and total < 4096:
            out_path.unlink(missing_ok=True)
            return None

        log(f"נשמר: {out_path.name} ({round(total / 1024 / 1024, 2)} MB)")
        return out_path

    except Exception as e:
        log(f"שגיאה בהורדת {clean_url[:110]}: {e}")
        return None


def extract_media_from_any(obj, found: list[str]) -> None:
    if isinstance(obj, str):
        u = normalize_media_url(obj)
        if u and u not in found:
            low = u.lower()
            if any(ext in low for ext in MEDIA_EXTS) or "/storage/v1/object/" in low:
                found.append(u)
    elif isinstance(obj, list):
        for el in obj:
            extract_media_from_any(el, found)
    elif isinstance(obj, dict):
        for v in obj.values():
            extract_media_from_any(v, found)


def extract_posts_from_json(payload) -> list[dict]:
    found: list[dict] = []

    def walk(obj):
        if isinstance(obj, list):
            for el in obj:
                walk(el)
        elif isinstance(obj, dict):
            has_id = isinstance(obj.get("id"), str) and len(obj.get("id", "")) >= 8
            text_val = None
            for k in ("text", "content", "caption", "body", "title", "message", "description"):
                v = obj.get(k)
                if isinstance(v, str) and v.strip():
                    text_val = v.strip()
                    break

            media_urls: list[str] = []
            extract_media_from_any(obj, media_urls)

            created_at = str(
                obj.get("created_at")
                or obj.get("updated_at")
                or obj.get("published_at")
                or ""
            )

            if has_id and (text_val or media_urls):
                found.append(
                    {
                        "id": obj["id"],
                        "created_at": created_at,
                        "text": text_val or "",
                        "media": list(dict.fromkeys(media_urls)),
                    }
                )

            for v in obj.values():
                if isinstance(v, (dict, list)):
                    walk(v)

    walk(payload)
    return found


def fetch_latest_statuses() -> list[dict]:
    title(f"שלב 1: שליפת {LATEST_COUNT} הסטטוסים האחרונים")
    api_posts_by_id: dict[str, dict] = {}
    network_media: list[str] = []
    dom_media_urls: list[str] = []

    with sync_playwright() as p:
        log("מפעיל דפדפן Chromium...")
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-dev-shm-usage", "--no-sandbox"],
        )
        context = browser.new_context(user_agent=USER_AGENT)
        page = context.new_page()
        page.set_default_timeout(20000)

        def on_response(response):
            url = response.url
            ct = response.headers.get("content-type", "").lower()
            low = url.lower()

            if "supabase.co/rest/v1/" in low and response.status == 200 and "json" in ct:
                try:
                    data = response.json()
                    for item in extract_posts_from_json(data):
                        pid = item["id"]
                        if pid not in api_posts_by_id:
                            api_posts_by_id[pid] = item
                        else:
                            if not api_posts_by_id[pid]["text"] and item["text"]:
                                api_posts_by_id[pid]["text"] = item["text"]
                            for m in item["media"]:
                                if m not in api_posts_by_id[pid]["media"]:
                                    api_posts_by_id[pid]["media"].append(m)
                except Exception:
                    pass

            if (
                "video/" in ct
                or "image/" in ct
                or any(ext in low for ext in MEDIA_EXTS)
                or "/storage/v1/object/" in low
            ):
                norm = normalize_media_url(url)
                if norm and norm not in network_media:
                    network_media.append(norm)

        page.on("response", on_response)

        log(f"טוען את {CREATOR_URL}...")
        page.goto(CREATOR_URL, wait_until="domcontentloaded", timeout=20000)
        page.wait_for_timeout(4500)

        for _ in range(3):
            page.mouse.wheel(0, 900)
            page.wait_for_timeout(1000)

        dom_media = page.evaluate(
            """() => {
                const out = [];
                for (const el of document.querySelectorAll('video, video source, img')) {
                    for (const cand of [el.currentSrc, el.src, el.getAttribute('data-src'), el.getAttribute('poster')]) {
                        if (cand && typeof cand === 'string') out.push(cand);
                    }
                }
                return Array.from(new Set(out));
            }"""
        )

        for m in dom_media:
            norm = normalize_media_url(m)
            if norm and norm not in dom_media_urls:
                dom_media_urls.append(norm)

        page.remove_listener("response", on_response)
        browser.close()

    all_seen_media = [
        m for m in list(dict.fromkeys(dom_media_urls + network_media))
        if not is_junk_image(m)
    ]
    log(f"כתובות מדיה שזוהו בדף/רשת: {len(all_seen_media)}")

    if api_posts_by_id:
        posts = list(api_posts_by_id.values())
        posts.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        latest = posts[:LATEST_COUNT]

        posts_without_media = [pt for pt in latest if not pt["media"]]
        if all_seen_media and posts_without_media:
            assigned = {m for pt in latest for m in pt["media"]}
            remaining = [m for m in all_seen_media if m not in assigned]
            if remaining:
                posts_without_media[0]["media"].extend(remaining[:10])

        log(f"נמצאו {len(posts)} פריטים ב-API; נבחרו {len(latest)} האחרונים.")
        return latest

    return [
        {
            "id": "latest_1",
            "created_at": "",
            "text": "",
            "media": all_seen_media,
        }
    ]


def build_html_feed(cards: list[dict], max_embed_bytes: int = 12 * 1024 * 1024) -> tuple[Path, list[Path]]:
    """
    בונה קובץ HTML מעוצב שנראה כמו סטטוסים.
    מדיה עד max_embed_bytes מוטמעת ישירות כ-base64 בתוך ה-HTML.
    קובצי וידאו כבדים יותר מוחזרים ברשימה נפרדת כדי לצרף למייל.
    """
    external_large_files: list[Path] = []
    cards_html_parts: list[str] = []

    for c in cards:
        num = c["num"]
        short_id = html.escape(c["short_id"])
        created_at = html.escape(c.get("created_at") or "")
        text_lines = [html.escape(line) for line in (c.get("text") or "").splitlines() if line.strip()]
        text_block = (
            f'<div class="status-text">{"<br>".join(text_lines)}</div>'
            if text_lines
            else ""
        )

        media_html_parts: list[str] = []
        for fp in c.get("files") or []:
            if not fp.exists():
                continue
            ext = fp.suffix.lower()
            maintype, subtype = MIME_BY_EXT.get(ext, ("application", "octet-stream"))
            mime = f"{maintype}/{subtype}"
            size = fp.stat().st_size

            if size <= max_embed_bytes:
                b64_data = base64.b64encode(fp.read_bytes()).decode("ascii")
                data_uri = f"data:{mime};base64,{b64_data}"
                if maintype == "video":
                    media_html_parts.append(
                        f'<div class="media-box"><video controls playsinline preload="metadata" src="{data_uri}"></video></div>'
                    )
                elif maintype == "image":
                    media_html_parts.append(
                        f'<div class="media-box"><img src="{data_uri}" alt="סטטוס {num}" /></div>'
                    )
            else:
                external_large_files.append(fp)
                mb = round(size / 1024 / 1024, 2)
                media_html_parts.append(
                    f'<div class="media-note">קובץ מדיה גדול ({mb} MB) מצורף בנפרד למייל: <strong>{html.escape(fp.name)}</strong></div>'
                )

        meta_time = f'<span class="status-time">{created_at}</span>' if created_at else ""
        card_html = f"""
        <article class="status-card">
          <div class="status-header">
            <span class="status-badge">סטטוס #{num}</span>
            <span class="status-id">#{short_id}</span>
            {meta_time}
          </div>
          {text_block}
          {"".join(media_html_parts)}
        </article>
        """
        cards_html_parts.append(card_html)

    page_html = f"""<!DOCTYPE html>
<html lang="he" dir="rtl">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>סטטוסים אחרונים — JewishStatus</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 20px 14px 48px;
      background: #0f1714;
      color: #f3f6f4;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      line-height: 1.55;
    }}
    .feed-wrap {{
      max-width: 540px;
      margin: 0 auto;
      display: flex;
      flex-direction: column;
      gap: 18px;
    }}
    .feed-title {{
      text-align: center;
      font-size: 1.25rem;
      font-weight: 700;
      color: #86efac;
      margin-bottom: 4px;
    }}
    .status-card {{
      background: linear-gradient(160deg, #163828 0%, #12261d 100%);
      border: 1px solid rgba(134, 239, 172, 0.22);
      border-radius: 18px;
      padding: 16px;
      box-shadow: 0 10px 28px rgba(0, 0, 0, 0.35);
    }}
    .status-header {{
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
      margin-bottom: 12px;
      font-size: 0.85rem;
      color: #bbf7d0;
    }}
    .status-badge {{
      background: #16a34a;
      color: #ffffff;
      font-weight: 700;
      padding: 3px 10px;
      border-radius: 999px;
    }}
    .status-id {{
      opacity: 0.8;
      font-family: monospace;
    }}
    .status-time {{
      margin-right: auto;
      opacity: 0.75;
      font-size: 0.78rem;
      direction: ltr;
    }}
    .status-text {{
      font-size: 1.08rem;
      font-weight: 500;
      color: #ffffff;
      background: rgba(0, 0, 0, 0.22);
      padding: 14px;
      border-radius: 12px;
      margin-bottom: 12px;
      word-break: break-word;
    }}
    .media-box {{
      margin-top: 10px;
      border-radius: 12px;
      overflow: hidden;
      background: #000000;
    }}
    .media-box img,
    .media-box video {{
      display: block;
      width: 100%;
      max-height: 75vh;
      object-fit: contain;
    }}
    .media-note {{
      margin-top: 10px;
      padding: 10px 12px;
      border-radius: 10px;
      background: rgba(255, 255, 255, 0.08);
      font-size: 0.88rem;
      color: #fde68a;
    }}
  </style>
</head>
<body>
  <main class="feed-wrap">
    <div class="feed-title">סטטוסים אחרונים — JewishStatus</div>
    {"".join(cards_html_parts)}
  </main>
</body>
</html>
"""
    HTML_FILE.write_text(page_html, encoding="utf-8")
    log(f"נוצר קובץ HTML מעוצב: {HTML_FILE} ({round(HTML_FILE.stat().st_size / 1024 / 1024, 2)} MB)")
    return HTML_FILE, external_large_files


def get_smtp_config() -> tuple[str, int, str, str, str]:
    host = (
        os.getenv("SMTP_SERVER")
        or os.getenv("SMTP_HOST")
        or "smtp.gmail.com"
    ).strip()
    port = int((os.getenv("SMTP_PORT") or "587").strip())
    user = (
        os.getenv("EMAIL_USER")
        or os.getenv("SMTP_USER")
        or os.getenv("GMAIL_USER")
        or ""
    ).strip()
    password = (
        os.getenv("EMAIL_PASS")
        or os.getenv("SMTP_PASS")
        or os.getenv("GMAIL_APP_PASSWORD")
        or ""
    ).strip()
    recipient = (
        os.getenv("TO_EMAIL")
        or os.getenv("EMAIL_TO")
        or os.getenv("MAIL_TO")
        or user
    ).strip()
    return host, port, user, password, recipient


def send_batches_by_email(text_summary: str, files: list[Path]) -> None:
    title("שליחה למייל")
    host, port, user, password, recipient = get_smtp_config()

    if not user or not password:
        log("לא נמצאו משתני משתמש/סיסמה ב-Secrets — מדלג על שליחת מייל.")
        return

    max_bytes = MAX_MAIL_MB * 1024 * 1024
    batches: list[list[Path]] = [[]]
    current_size = 0

    for fp in files:
        if not fp.exists():
            continue
        size = fp.stat().st_size
        if size > max_bytes:
            log(f"דילוג על {fp.name} ({round(size / 1024 / 1024, 2)} MB) — חורג ממגבלת המייל.")
            continue
        if current_size + size > max_bytes and batches[-1]:
            batches.append([])
            current_size = 0
        batches[-1].append(fp)
        current_size += size

    total_batches = len(batches)
    for part_num, batch in enumerate(batches, start=1):
        msg = EmailMessage()
        part_label = f" (חלק {part_num}/{total_batches})" if total_batches > 1 else ""
        msg["Subject"] = f"סטטוסים אחרונים — JewishStatus{part_label}"
        msg["From"] = user
        msg["To"] = recipient

        body = (
            text_summary[:15000]
            if part_num == 1 and text_summary
            else f"קובץ סטטוסים HTML וקבצי מדיה{part_label}."
        )
        msg.set_content(body)

        for fp in batch:
            ext = fp.suffix.lower()
            maintype, subtype = MIME_BY_EXT.get(ext, ("application", "octet-stream"))
            with open(fp, "rb") as f:
                msg.add_attachment(
                    f.read(),
                    maintype=maintype,
                    subtype=subtype,
                    filename=fp.name,
                )

        log(f"שולח מייל {part_num}/{total_batches} אל {recipient} ({len(batch)} קבצים)...")
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=30) as server:
                server.login(user, password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=30) as server:
                server.starttls()
                server.login(user, password)
                server.send_message(msg)

    log("השליחה למייל הסתיימה בהצלחה!")


def main() -> None:
    title("הורדת סטטוסים אחרונים לתוך קובץ HTML מעוצב")

    latest_items = fetch_latest_statuses()

    title("שלב 2: הורדת טקסט ומדיה")
    text_blocks: list[str] = []
    cards_data: list[dict] = []
    seen_urls: set[str] = set()
    seq = 0

    for idx, item in enumerate(latest_items, start=1):
        short_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(item.get("id", idx)))[:8] or str(idx)
        raw_txt = (item.get("text") or "").strip()
        clean_lines = [
            line.strip()
            for line in raw_txt.splitlines()
            if line.strip() and not is_junk_text(line)
        ]
        clean_txt = "\n".join(clean_lines)
        media_list = item.get("media") or []

        item_files: list[Path] = []
        for m_url in media_list:
            if m_url in seen_urls:
                continue
            seen_urls.add(m_url)
            seq += 1
            saved = download_media_file(m_url, f"latest_{idx}_{short_id}", seq)
            if saved:
                item_files.append(saved)

        if clean_txt:
            header = f"=== סטטוס #{idx} ({short_id}) ==="
            if item.get("created_at"):
                header += f" | {item['created_at']}"
            text_blocks.append(f"{header}\n{clean_txt}\n")

        if clean_txt or item_files:
            cards_data.append(
                {
                    "num": idx,
                    "short_id": short_id,
                    "created_at": item.get("created_at") or "",
                    "text": clean_txt,
                    "files": item_files,
                }
            )

    full_text = "\n".join(text_blocks).strip()
    if full_text:
        TEXT_FILE.write_text(full_text, encoding="utf-8")

    if cards_data:
        html_path, large_files = build_html_feed(cards_data)
        attachments = [html_path] + large_files
        send_batches_by_email(full_text, attachments)
    else:
        log("\nלא נמצאו סטטוסים או מדיה לשליחה.")

    title("התהליך הסתיים")


if __name__ == "__main__":
    main()
