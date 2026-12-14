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

PROFILE_URL = (
    "https://jewishstatus.com/profile/"
    "%D7%94%D7%A1%D7%98%D7%98%D7%95%D7%A1-%D7%A9%D7%9C-%D7%95%D7%95%D7%9C%D7%95%D7%95%D7%90"
)
CREATOR_BASE_URL = "https://jewishstatus.com/c/הסטטוס-של-וועלווא"

MAX_ITEMS = 5
MAX_MAIL_MB = 20

OUTPUT_DIR = Path("downloads")
OUTPUT_DIR.mkdir(exist_ok=True)
TEXT_FILE = OUTPUT_DIR / "statuses_text.txt"

USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 13) "
    "AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"
)


def log(msg: str) -> None:
    print(msg, flush=True)


def title(text: str) -> None:
    log("\n" + "=" * 65)
    log(text)
    log("=" * 65)


def extract_post_id(url: str) -> str:
    qs = parse_qs(urlparse(url).query)
    raw = qs.get("post", [""])[0]
    clean = re.sub(r"[^a-zA-Z0-9_-]", "", raw)
    return clean[:8] if clean else "item"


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

        # סינון אייקונים ותמונות ממשק זעירות
        if ext in (".jpg", ".png", ".webp") and total < 5120:
            out_path.unlink(missing_ok=True)
            return None

        log(f"נשמר: {out_path.name} ({round(total / 1024 / 1024, 2)} MB)")
        return out_path

    except Exception as e:
        log(f"שגיאה בהורדת {clean_url[:100]}: {e}")
        return None


def discover_recent_posts(page) -> list[str]:
    title("שלב 1: איתור הסטטוסים האחרונים מעמוד הפרופיל")
    api_post_ids: list[str] = []

    def on_profile_response(response):
        url = response.url
        if "supabase.co/rest/v1/" in url and response.status == 200:
            try:
                data = response.json()
                items = data if isinstance(data, list) else [data]
                for item in items:
                    if isinstance(item, dict):
                        pid = item.get("id")
                        # מוודאים שמדובר במזהה UUID תקין של פוסט ולא פרופיל
                        if (
                            isinstance(pid, str)
                            and re.fullmatch(r"[0-9a-fA-F-]{36}", pid)
                            and ("media_url" in item or "content" in item or "text" in item or "type" in item)
                        ):
                            if pid not in api_post_ids:
                                api_post_ids.append(pid)
            except Exception:
                pass

    page.on("response", on_profile_response)
    try:
        log("טוען עמוד פרופיל...")
        page.goto(PROFILE_URL, wait_until="domcontentloaded", timeout=20000)
        page.wait_for_timeout(4000)

        # איסוף קישורים מה-DOM אם קיימים
        hrefs = page.eval_on_selector_all(
            "a[href]",
            "els => els.map(e => e.href).filter(Boolean)",
        )
    finally:
        page.remove_listener("response", on_profile_response)

    discovered_urls: list[str] = []

    for h in hrefs:
        decoded = unquote(h)
        if "post=" in decoded and "jewishstatus.com" in decoded:
            if decoded not in discovered_urls:
                discovered_urls.append(decoded)

    for pid in api_post_ids:
        candidate = f"{CREATOR_BASE_URL}?post={pid}"
        if candidate not in discovered_urls:
            discovered_urls.append(candidate)

    # אם לא נמצאו קישורי post נפרדים, נסרוק את הפרופיל עצמו
    if not discovered_urls:
        log("לא זוהו קישורי post נפרדים — ייסרק עמוד הפרופיל ישירות.")
        return [PROFILE_URL]

    recent = discovered_urls[:MAX_ITEMS]
    log(f"אותרו {len(recent)} סטטוסים אחרונים לסריקה:")
    for idx, u in enumerate(recent, start=1):
        log(f"  {idx}. {u}")
    return recent


def collect_from_page(page, idx: int, target_url: str) -> tuple[str, list[str]]:
    post_id = extract_post_id(target_url)
    log(f"\n--- בודק סטטוס {idx} ({post_id}) ---")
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
                for ext in (".mp4", ".webm", ".mov", ".jpg", ".jpeg", ".png", ".webp")
            )
            or "/storage/v1/object/" in low
        ):
            if u not in media_urls:
                media_urls.append(u)

    page.on("response", on_response)
    try:
        page.goto(target_url, wait_until="domcontentloaded", timeout=20000)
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

        raw_text = page.inner_text("body") or ""
        lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
        clean_text = "\n".join(lines)
    finally:
        page.remove_listener("response", on_response)

    log(f"נמצאו {len(media_urls)} כתובות מדיה ו-{len(clean_text)} תווי טקסט.")
    return clean_text, media_urls


def get_smtp_config() -> tuple[str, int, str, str, str]:
    host = (os.getenv("SMTP_HOST") or "smtp.gmail.com").strip()
    port = int((os.getenv("SMTP_PORT") or "587").strip())
    user = (
        os.getenv("SMTP_USER")
        or os.getenv("GMAIL_USER")
        or os.getenv("EMAIL_USER")
        or ""
    ).strip()
    password = (
        os.getenv("SMTP_PASS")
        or os.getenv("GMAIL_APP_PASSWORD")
        or os.getenv("GMAIL_PASS")
        or os.getenv("EMAIL_PASS")
        or ""
    ).strip()
    recipient = (
        os.getenv("MAIL_TO")
        or os.getenv("EMAIL_TO")
        or user
    ).strip()
    return host, port, user, password, recipient


def send_batches_by_email(text_summary: str, files: list[Path]) -> None:
    title("שלב 3: שליחה למייל")
    host, port, user, password, recipient = get_smtp_config()

    if not user or not password:
        log("לא נמצאו משתני SMTP_USER / SMTP_PASS ב-Secrets — מדלג על שליחת מייל.")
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
            else f"מצורפים קובצי המדיה מהסטטוסים האחרונים{part_label}."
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

    log("כל המיילים נשלחו בהצלחה!")


def main() -> None:
    title("מתחילים איסוף סטטוסים אחרונים מ-JewishStatus")

    text_blocks: list[str] = []
    downloaded_files: list[Path] = []
    seen_media_urls: set[str] = set()
    seq_counter = 0

    with sync_playwright() as p:
        log("מפעיל דפדפן Chromium...")
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-dev-shm-usage", "--no-sandbox"],
        )
        context = browser.new_context(user_agent=USER_AGENT)
        page = context.new_page()
        page.set_default_timeout(20000)

        targets = discover_recent_posts(page)

        title("שלב 2: הורדת וידאו, תמונות וטקסט")
        for idx, target_url in enumerate(targets, start=1):
            try:
                post_id = extract_post_id(target_url)
                txt, urls = collect_from_page(page, idx, target_url)

                if txt:
                    text_blocks.append(f"=== סטטוס {idx} ({post_id}) ===\n{txt}\n")

                for u in urls:
                    if u in seen_media_urls:
                        continue
                    seen_media_urls.add(u)
                    seq_counter += 1
                    saved = download_media_file(u, f"status_{idx}_{post_id}", seq_counter)
                    if saved:
                        downloaded_files.append(saved)

            except Exception as e:
                log(f"שגיאה בעיבוד סטטוס {idx}: {e}")

        browser.close()

    full_text = "\n".join(text_blocks).strip()
    TEXT_FILE.write_text(full_text, encoding="utf-8")
    log(f"\nהטקסט נשמר בקובץ: {TEXT_FILE}")

    all_files = [TEXT_FILE] + downloaded_files
    send_batches_by_email(full_text, all_files)

    title("התהליך הסתיים")
    log(f"סה״כ קבצי מדיה שנשמרו: {len(downloaded_files)}")


if __name__ == "__main__":
    main()
