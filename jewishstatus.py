import base64
import html
import os
import re
import smtplib
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse
import requests
from playwright.sync_api import sync_playwright

# ==========================================
# הגדרות
# ==========================================

CREATOR_URL = "https://jewishstatus.com/c/הסטטוס-של-וועלווא"

POST_URLS = [
    "https://jewishstatus.com/c/הסטטוס-של-וועלווא?post=0dc9211c-81c6-42d2-9485-ed74fc9dcd1f",
    "https://jewishstatus.com/c/הסטטוס-של-וועלווא?post=dd963c0b-4d7f-4ba2-ac7f-ea6f9d6e3a51",
    "https://jewishstatus.com/c/הסטטוס-של-וועלווא?post=380dcdd2-6333-43c0-8561-31ca62daf77f",
]

LATEST_COUNT = 20
MAX_MAIL_MB = 20
MAX_EMBED_MB = 12

OUTPUT_DIR = Path("downloads")
OUTPUT_DIR.mkdir(exist_ok=True)
HTML_FILE = OUTPUT_DIR / "latest_statuses.html"
HISTORY_FILE = Path("jewishstatus_history.txt")

USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 13) "
    "AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"
)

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
}

def log(msg: str) -> None:
    print(msg, flush=True)

def title(text: str) -> None:
    log("\n" + "=" * 65)
    log(text)
    log("=" * 65)

# --- חדש: היסטוריה ---
def load_history() -> set[str]:
    if not HISTORY_FILE.exists():
        return set()
    return {line.strip() for line in HISTORY_FILE.read_text(encoding="utf-8").splitlines() if line.strip()}

def save_history(new_ids: list[str]) -> None:
    if not new_ids:
        return
    old = load_history()
    all_ids = old | set(new_ids)
    HISTORY_FILE.write_text("\n".join(sorted(all_ids)) + "\n", encoding="utf-8")
    log(f"היסטוריה נשמרה: {len(new_ids)} חדשים, סה״כ {len(all_ids)}")

def extract_post_id(url: str) -> str:
    qs = parse_qs(urlparse(url).query)
    raw = qs.get("post", [""])[0]
    if raw:
        return raw.strip()
    return unquote(url).strip()

def extract_label(url: str, fallback: str) -> str:
    qs = parse_qs(urlparse(url).query)
    raw = qs.get("post", [""])[0]
    clean = re.sub(r"[^a-zA-Z0-9_-]", "", raw)
    return clean[:8] if clean else fallback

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
            log(f"דילוג (HTTP {resp.status_code}): {clean_url[:100]}")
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

        if ext in (".jpg", ".jpeg", ".png", ".webp", ".gif") and total < 5120:
            out_path.unlink(missing_ok=True)
            return None

        log(f"נשמר: {out_path.name} ({round(total / 1024 / 1024, 2)} MB)")
        return out_path

    except Exception as e:
        log(f"שגיאה בהורדת {clean_url[:100]}: {e}")
        return None

def discover_targets(page) -> list[tuple[str, str]]:
    targets: list[tuple[str, str]] = []
    seen_urls: set[str] = set()

    def add_target(url: str) -> None:
        clean_u = unquote(url).strip()
        if clean_u and clean_u not in seen_urls:
            seen_urls.add(clean_u)
            idx = len(targets) + 1
            targets.append((f"post_{idx}_{extract_label(clean_u, str(idx))}", clean_u))

    try:
        page.goto(CREATOR_URL, wait_until="domcontentloaded", timeout=20000)
        page.wait_for_timeout(3500)
        # גולל למטה כדי לטעון עוד סטטוסים
        for _ in range(3):
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            page.wait_for_timeout(1500)
        hrefs = page.eval_on_selector_all(
            "a[href]",
            "els => els.map(e => e.href).filter(Boolean)",
        )
        for h in hrefs:
            decoded = unquote(h)
            if "post=" in decoded and "jewishstatus.com" in decoded:
                add_target(decoded)
                if len(targets) >= LATEST_COUNT:
                    break
    except Exception as e:
        log(f"שגיאה בסריקת קישורים מעמוד היוצר: {e}")

    if not targets:
        for u in POST_URLS[:LATEST_COUNT]:
            add_target(u)
        if not targets:
            add_target(CREATOR_URL)

    return targets

def collect_media_from_page(page, name: str, url: str) -> list[str]:
    log(f"\n--- בודק {name} ---")
    media_urls: list[str] = []

    def on_response(response):
        u = response.url
        ct = response.headers.get("content-type", "").lower()
        low = u.lower()
        if (
            "video/" in ct
            or "image/" in ct
            or any(
                ext in low
                for ext in (".mp4", ".webm", ".mov", ".m4v", ".jpg", ".jpeg", ".png", ".webp", ".gif")
            )
            or "/storage/v1/object/" in low
        ):
            if u not in media_urls:
                media_urls.append(u)

    page.on("response", on_response)
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=20000)
        page.wait_for_timeout(3500)

        dom_media = page.eval_on_selector_all(
            "video, video source, img",
            """els => els.map(e => {
                if (e.tagName === 'IMG') return e.currentSrc || e.src || e.getAttribute('data-src') || '';
                return e.currentSrc || e.src || '';
            }).filter(Boolean)""",
        )
        for u in dom_media:
            if u.startswith("http") and u not in media_urls:
                media_urls.append(u)
    finally:
        page.remove_listener("response", on_response)

    log(f"נמצאו {len(media_urls)} כתובות מדיה.")
    return media_urls

def build_html_feed(cards: list[dict]) -> tuple[Path, list[Path]]:
    max_embed_bytes = MAX_EMBED_MB * 1024 * 1024
    external_large_files: list[Path] = []
    cards_html: list[str] = []

    for c in cards:
        num = c["num"]
        label = html.escape(c["label"])
        media_blocks: list[str] = []

        for fp in c.get("files") or []:
            if not fp.exists():
                continue
            ext = fp.suffix.lower()
            maintype, subtype = MIME_BY_EXT.get(ext, ("application", "octet-stream"))
            mime = f"{maintype}/{subtype}"
            size = fp.stat().st_size

            if size <= max_embed_bytes:
                b64 = base64.b64encode(fp.read_bytes()).decode("ascii")
                data_uri = f"data:{mime};base64,{b64}"
                if maintype == "video":
                    media_blocks.append(
                        f'<div class="media-box"><video controls playsinline preload="metadata" src="{data_uri}"></video></div>'
                    )
                elif maintype == "image":
                    media_blocks.append(
                        f'<div class="media-box"><img src="{data_uri}" alt="{label}" /></div>'
                    )
            else:
                external_large_files.append(fp)
                mb = round(size / 1024 / 1024, 2)
                media_blocks.append(
                    f'<div class="media-note">קובץ גדול ({mb} MB) מצורף למייל: <strong>{html.escape(fp.name)}</strong></div>'
                )

        if not media_blocks:
            continue

        cards_html.append(
            f"""
            <article class="status-card">
              <div class="status-header">
                <span class="status-badge">סטטוס #{num}</span>
                <span class="status-label">{label}</span>
              </div>
              {"".join(media_blocks)}
            </article>
            """
        )

    page_html = f"""<!DOCTYPE html>
<html lang="he" dir="rtl">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>סטטוסים — JewishStatus</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 20px 14px 48px;
      background: #0f1714;
      color: #f3f6f4;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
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
    .status-label {{
      opacity: 0.85;
      font-family: monospace;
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
    <div class="feed-title">סטטוסים — JewishStatus</div>
    {"".join(cards_html)}
  </main>
</body>
</html>
"""
    HTML_FILE.write_text(page_html, encoding="utf-8")
    log(f"נוצר קובץ HTML: {HTML_FILE} ({round(HTML_FILE.stat().st_size / 1024 / 1024, 2)} MB)")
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

def send_batches_by_email(files: list[Path]) -> None:
    title("שליחה למייל (Gmail)")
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
        msg["Subject"] = f"סטטוסים — JewishStatus{part_label}"
        msg["From"] = user
        msg["To"] = recipient
        msg.set_content(f"מצורף קובץ הסטטוסים ב-HTML{part_label}.")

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
    title("הורדת מדיה מ-JewishStatus והטמעה ב-HTML")

    history = load_history()
    log(f"היסטוריה קיימת: {len(history)} סטטוסים כבר הורדו")

    cards_data: list[dict] = []
    downloaded_files: list[Path] = []
    seen_media_urls: set[str] = set()
    seq_counter = 0
    new_post_ids: list[str] = []

    with sync_playwright() as p:
        log("מפעיל דפדפן Chromium...")
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-dev-shm-usage", "--no-sandbox"],
        )
        context = browser.new_context(user_agent=USER_AGENT)
        page = context.new_page()
        page.set_default_timeout(20000)

        all_targets = discover_targets(page)
        log(f"נמצאו {len(all_targets)} סטטוסים אחרונים באתר")

        # סינון לפי היסטוריה - רק חדשים
        targets = []
        skipped = 0
        for label, url in all_targets:
            pid = extract_post_id(url)
            if pid and pid in history:
                skipped += 1
                continue
            targets.append((label, url))
        log(f"מדלג על {skipped} ישנים, נשארו {len(targets)} חדשים להורדה")

        if not targets:
            log("אין סטטוסים חדשים - לא מוריד ולא שולח כלום")
            browser.close()
            return

        for idx, (label, target_url) in enumerate(targets, start=1):
            try:
                urls = collect_media_from_page(page, f"{idx}. {label}", target_url)
                item_files: list[Path] = []

                for u in urls:
                    if u in seen_media_urls:
                        continue
                    seen_media_urls.add(u)
                    seq_counter += 1
                    saved = download_media_file(u, f"{label}", seq_counter)
                    if saved:
                        item_files.append(saved)
                        downloaded_files.append(saved)

                if item_files:
                    cards_data.append(
                        {
                            "num": idx,
                            "label": label,
                            "files": item_files,
                        }
                    )
                    pid = extract_post_id(target_url)
                    if pid:
                        new_post_ids.append(pid)
            except Exception as e:
                log(f"שגיאה ב-{label}: {e}")

        browser.close()

    if downloaded_files:
        html_path, large_files = build_html_feed(cards_data)
        send_batches_by_email([html_path] + large_files)
        # שומר היסטוריה רק אחרי הצלחה
        save_history(new_post_ids)
    else:
        log("\nלא נשמרו קובצי מדיה חדשים לשליחה.")

    title("התהליך הסתיים")
    log(f"סה״כ קבצי מדיה שנשמרו: {len(downloaded_files)}")

if __name__ == "__main__":
    main()
