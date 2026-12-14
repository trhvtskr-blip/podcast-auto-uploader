import json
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

LATEST_COUNT = 5  # כמה סטטוסים אחרונים להוריד בכל ריצה
MAX_MAIL_MB = 20

OUTPUT_DIR = Path("downloads")
OUTPUT_DIR.mkdir(exist_ok=True)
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


def guess_extension(url: str, content_type: str) -> str:
    path = urlparse(url.split("?")[0]).path.lower()
    ct = content_type.lower()

    for ext in (".mp4", ".webm", ".mov", ".jpg", ".jpeg", ".png", ".webp"):
        if path.endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext

    if "video/mp4" in ct:
        return ".mp4"
    if "video/webm" in ct:
        return ".webm"
    if "image/jpeg" in ct:
        return ".jpg"
    if "image/png" in ct:
        return ".png"
    if "image/webp" in ct:
        return ".webp"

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

        if ext in (".jpg", ".png", ".webp") and is_junk_image(clean_url):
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

        if ext in (".jpg", ".png", ".webp") and total < 5120:
            out_path.unlink(missing_ok=True)
            return None

        log(f"נשמר: {out_path.name} ({round(total / 1024 / 1024, 2)} MB)")
        return out_path

    except Exception as e:
        log(f"שגיאה בהורדת {clean_url[:100]}: {e}")
        return None


def extract_posts_from_json(payload) -> list[dict]:
    found: list[dict] = []

    def walk(obj):
        if isinstance(obj, list):
            for el in obj:
                walk(el)
        elif isinstance(obj, dict):
            # בדיקה אם האובייקט נראה כמו סטטוס/פוסט
            has_id = isinstance(obj.get("id"), str) and len(obj.get("id", "")) >= 8
            text_val = None
            for k in ("text", "content", "caption", "body", "title", "message"):
                v = obj.get(k)
                if isinstance(v, str) and v.strip():
                    text_val = v.strip()
                    break

            media_urls: list[str] = []
            for k in ("media_url", "video_url", "image_url", "url", "file_url", "thumbnail_url"):
                v = obj.get(k)
                if isinstance(v, str) and v.startswith("http"):
                    media_urls.append(v)
            for k in ("media", "attachments", "images", "videos"):
                v = obj.get(k)
                if isinstance(v, list):
                    for item in v:
                        if isinstance(item, str) and item.startswith("http"):
                            media_urls.append(item)
                        elif isinstance(item, dict):
                            for sub_k in ("url", "media_url", "src", "file_url"):
                                sub_v = item.get(sub_k)
                                if isinstance(sub_v, str) and sub_v.startswith("http"):
                                    media_urls.append(sub_v)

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
    dom_text_snippets: list[str] = []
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
                or any(
                    ext in low
                    for ext in (".mp4", ".webm", ".mov", ".jpg", ".jpeg", ".png", ".webp")
                )
                or "/storage/v1/object/" in low
            ):
                if url not in network_media:
                    network_media.append(url)

        page.on("response", on_response)

        log(f"טוען את {CREATOR_URL}...")
        page.goto(CREATOR_URL, wait_until="domcontentloaded", timeout=20000)
        page.wait_for_timeout(4000)

        # גלילה קלה כדי לעורר טעינת פריטים אחרונים אם יש lazy load
        for _ in range(3):
            page.mouse.wheel(0, 900)
            page.wait_for_timeout(1000)

        dom_data = page.evaluate(
            """() => {
                const media = Array.from(document.querySelectorAll('video, video source, img'))
                    .map(el => el.currentSrc || el.src || el.getAttribute('data-src') || '')
                    .filter(u => u.startsWith('http'));

                // ניסיון לשלוף בלוקים של פוסטים/כרטיסים ולא את כל ה-body
                const cards = Array.from(document.querySelectorAll('article, [class*="post"], [class*="status"], [class*="card"], [data-testid*="post"]'));
                const texts = cards
                    .map(c => (c.innerText || '').trim())
                    .filter(Boolean);

                return { media: Array.from(new Set(media)), texts: Array.from(new Set(texts)) };
            }"""
        )

        dom_media_urls = dom_data.get("media", [])
        dom_text_snippets = dom_data.get("texts", [])

        page.remove_listener("response", on_response)
        browser.close()

    # אם הצלחנו לשלוף רשומות מובנות מה-API
    if api_posts_by_id:
        posts = list(api_posts_by_id.values())
        # מיון מהחדש לישן לפי created_at אם קיים
        posts.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        latest = posts[:LATEST_COUNT]
        log(f"נמצאו {len(posts)} פריטים ב-API; נבחרו {len(latest)} האחרונים.")
        return latest

    # fallback: בניית רשימת פריטים מתוך ה-DOM והרשת
    clean_snippets = [s for s in dom_text_snippets if not is_junk_text(s)]
    filtered_media = [
        m for m in (dom_media_urls + network_media)
        if not is_junk_image(m)
    ]

    items: list[dict] = []
    count = max(min(len(clean_snippets), LATEST_COUNT), 1 if filtered_media else 0)

    for idx in range(count):
        txt = clean_snippets[idx] if idx < len(clean_snippets) else ""
        # אם יש רק סרטונים/תמונות ואין טקסט, נחלק בצורה סבירה
        media_for_item = filtered_media if count == 1 else (
            [filtered_media[idx]] if idx < len(filtered_media) else []
        )
        items.append(
            {
                "id": f"recent_{idx + 1}",
                "created_at": "",
                "text": txt,
                "media": media_for_item,
            }
        )

    log(f"הוכנו {len(items)} פריטים אחרונים מהדף.")
    return items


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
    title("שלב 3: שליחה למייל")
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
            log(f"דילוג על {fp.name} ({round(size / 1024 / 1024, 2)} MB) — חורג ממגבלת Gmail.")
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
            else f"קובצי מדיה מהסטטוסים האחרונים{part_label}."
        )
        msg.set_content(body)

        for fp in batch:
            ext = fp.suffix.lower()
            maintype, subtype = "application", "octet-stream"
            if ext == ".mp4":
                maintype, subtype = "video", "mp4"
            elif ext == ".webm":
                maintype, subtype = "video", "webm"
            elif ext in (".jpg", ".jpeg"):
                maintype, subtype = "image", "jpeg"
            elif ext == ".png":
                maintype, subtype = "image", "png"
            elif ext == ".webp":
                maintype, subtype = "image", "webp"
            elif ext == ".txt":
                maintype, subtype = "text", "plain"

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
    title("הורדת הסטטוסים האחרונים מ-JewishStatus")

    latest_items = fetch_latest_statuses()

    title("שלב 2: הורדת תוכן הסטטוסים האחרונים")
    text_blocks: list[str] = []
    downloaded_files: list[Path] = []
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
        kind = "טקסט בלבד" if (clean_txt and not media_list) else "מדיה/סטטוס"
        log(f"\n--- סטטוס אחרון #{idx} ({short_id}) [{kind}] ---")

        if clean_txt:
            header = f"=== סטטוס #{idx} ({short_id}) ==="
            if item.get("created_at"):
                header += f" | {item['created_at']}"
            text_blocks.append(f"{header}\n{clean_txt}\n")
            log(f"טקסט נשמר ({len(clean_txt)} תווים).")

        for m_url in media_list:
            if m_url in seen_urls:
                continue
            seen_urls.add(m_url)
            seq += 1
            saved = download_media_file(m_url, f"latest_{idx}_{short_id}", seq)
            if saved:
                downloaded_files.append(saved)

    full_text = "\n".join(text_blocks).strip()
    if full_text:
        TEXT_FILE.write_text(full_text, encoding="utf-8")
        log(f"\nטקסט נקי נשמר לקובץ: {TEXT_FILE}")
    else:
        log("\nלא נמצא טקסט סטטוס נקי להצגה.")

    attachments = ([TEXT_FILE] if full_text else []) + downloaded_files
    if attachments:
        send_batches_by_email(full_text, attachments)
    else:
        log("\nאין קבצים או טקסט לשליחה — מדלג על שליחת מייל.")

    title("התהליך הסתיים")
    log(f"סטטוסים אחרונים שעובדו: {len(latest_items)} | קבצי מדיה שנשמרו: {len(downloaded_files)}")


if __name__ == "__main__":
    main()
