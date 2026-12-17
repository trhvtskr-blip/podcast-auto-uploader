import base64
import html
import os
import re
from pathlib import Path
from urllib.parse import unquote, urlparse
import requests
from playwright.sync_api import sync_playwright

CREATOR_SLUG = "הסטטוס-של-וועלווא"
PROFILE_URL = f"https://jewishstatus.com/profile/{CREATOR_SLUG}"
# ?post=<uuid> פותח את הצופה רק ב-/c/, לא ב-/profile/
VIEWER_URL = f"https://jewishstatus.com/c/{CREATOR_SLUG}"

LATEST_COUNT = 20
MAX_EMBED_MB = 12

OUTPUT_DIR = Path("downloads")
OUTPUT_DIR.mkdir(exist_ok=True)
HTML_FILE = OUTPUT_DIR / "latest_statuses.html"
HISTORY_FILE = Path("jewishstatus_history.txt")

USER_AGENT = "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"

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
}

def log(msg: str) -> None:
    print(msg, flush=True)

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
    m = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", url, re.I)
    if m:
        return m.group(0)
    return unquote(url).strip()

def is_junk_image(url: str) -> bool:
    lower = url.lower()
    return any(bad in lower for bad in ("/avatars/", "avatar", "logo", "favicon", "icon", "sprite", "contentsquare", "placeholder"))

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
    # לכתובות R2 בלי סיומת כמו /thumbs/xxx/4 - זה תמיד תמונה
    if "/status-media/" in url.lower():
        return ".jpg"
    return ""

def get_access_token():
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": os.getenv("GOOGLE_OAUTH_CLIENT_ID"),
        "client_secret": os.getenv("GOOGLE_OAUTH_CLIENT_SECRET"),
        "refresh_token": os.getenv("GOOGLE_OAUTH_REFRESH_TOKEN"),
        "grant_type": "refresh_token",
    }, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]

def find_folder(name, parent_id, token):
    q = f"name='{name}' and mimeType='application/vnd.google-apps.folder' and '{parent_id}' in parents and trashed=false"
    r = requests.get("https://www.googleapis.com/drive/v3/files", headers={"Authorization": f"Bearer {token}"}, params={"q": q, "fields": "files(id,name)"}, timeout=30)
    files = r.json().get("files", [])
    return files[0]["id"] if files else None

def create_folder(name, parent_id, token):
    r = requests.post("https://www.googleapis.com/drive/v3/files", headers={"Authorization": f"Bearer {token}"}, json={"name": name, "mimeType": "application/vnd.google-apps.folder", "parents": [parent_id]}, timeout=30)
    r.raise_for_status()
    return r.json()["id"]

def get_daily_subfolder(token, sub_name):
    from datetime import datetime, timedelta
    root = os.getenv("DRIVE_FOLDER_ID", "").strip()
    today = (datetime.utcnow() + timedelta(hours=2)).strftime("%d-%m-%Y")
    daily_id = find_folder(today, root, token)
    if not daily_id:
        daily_id = create_folder(today, root, token)
    sub_id = find_folder(sub_name, daily_id, token)
    if not sub_id:
        sub_id = create_folder(sub_name, daily_id, token)
    return sub_id

def upload_to_drive(file_path: Path, token: str, folder_id: str):
    import json
    metadata = {"name": file_path.name, "parents": [folder_id]}
    files = {
        "metadata": ("metadata", json.dumps(metadata), "application/json"),
        "file": (file_path.name, open(file_path, "rb"), "application/octet-stream"),
    }
    headers = {"Authorization": f"Bearer {token}"}
    r = requests.post("https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart", headers=headers, files=files, timeout=600)
    r.raise_for_status()
    log(f"הועלה לדרייב: {file_path.name}")

def discover_targets(page):
    """מחזיר את הסטטוסים האחרונים מהחדש לישן.

    כתובת ממוזער בגריד היא /status-media/thumbs/<creator>/<media>.jpg:
    המזהה הראשון הוא היוצר (קבוע), השני הוא הסטטוס. אוספים לפי סדר
    הופעה במסמך תוך גלילה הדרגתית, כי הרשימה נטענת בעצלתיים.
    מחזיר (label, thumb_url, media_id).
    """
    thumb_re = re.compile(
        r"/status-media/thumbs/[0-9a-f-]{36}/([0-9a-f-]{36})\.[a-z0-9]+", re.I)
    log(f"סורק דף יוצר: {PROFILE_URL}")
    page.goto(PROFILE_URL, wait_until="domcontentloaded", timeout=25000)
    page.wait_for_timeout(4000)
    try:
        page.get_by_text("See all", exact=False).first.click(timeout=5000)
        page.wait_for_timeout(3000)
        log("נלחץ See all")
    except Exception as e:
        log(f"לא נמצא See all, ממשיך עם הגריד הראשוני: {e}")

    media_responses = []

    def on_response(response):
        try:
            if "/status-media/" in response.url and "/thumbs/" not in response.url:
                media_responses.append(response.url)
        except Exception:
            pass

    page.on("response", on_response)
    ordered = []
    seen = set()

    def collect_from_dom():
        srcs = page.eval_on_selector_all(
            "img, video, video source",
            """els => els.map(e => e.currentSrc || e.src || e.poster ||
                e.getAttribute('data-src') || '').filter(Boolean)""")
        for src in srcs:
            m = thumb_re.search(src)
            if not m:
                continue
            pid = m.group(1).lower()
            if pid not in seen:
                seen.add(pid)
                ordered.append((src, pid))

    collect_from_dom()
    for _ in range(40):
        if len(ordered) >= LATEST_COUNT:
            break
        page.evaluate("window.scrollBy(0, 900)")
        page.wait_for_timeout(400)
        collect_from_dom()

    # אבחון: מה כתוב ב-HTML סביב מזהה המדיה הראשון (מבנה הנתונים המוטמע)
    html_content = page.content()
    for _, pid in ordered[:2]:
        idx = html_content.find(pid)
        if idx >= 0:
            ctx = html_content[max(0, idx - 400):idx + 400].replace("\n", " ")
            log(f"הקשר HTML סביב {pid[:8]}: {ctx}")

    # אבחון: לחיצה על האריח הראשון ומעקב אחרי כתובות מדיה מלאה
    if ordered:
        first_pid = ordered[0][1]
        try:
            page.evaluate("window.scrollTo(0, 0)")
            page.wait_for_timeout(1000)
            clicked = page.evaluate(
                """pid => {
                    const img = document.querySelector(`img[src*="${pid}"]`);
                    if (!img) return false;
                    const el = img.closest('button, a') || img;
                    el.click();
                    return true;
                }""", first_pid)
            log(f"לחיצה על אריח ראשון: {clicked}")
            page.wait_for_timeout(5000)
            log(f"כתובת הדף אחרי לחיצה: {page.url}")
            dom_media = page.eval_on_selector_all(
                "video, video source, img",
                """els => els.map(e => e.currentSrc || e.src || e.poster || '')
                    .filter(u => u.includes('/status-media/'))""")
            for u in dict.fromkeys(dom_media):
                log(f"מדיה ב-DOM אחרי לחיצה: {u[:180]}")
        except Exception as e:
            log(f"אבחון לחיצה נכשל: {e}")
    page.remove_listener("response", on_response)
    for u in dict.fromkeys(media_responses):
        log(f"תגובת מדיה מלאה מהרשת: {u[:180]}")

    targets = [
        (f"post_{i+1}_{pid[:8]}", thumb_url, pid)
        for i, (thumb_url, pid) in enumerate(ordered[:LATEST_COUNT])
    ]
    log(f"נמצאו {len(targets)} סטטוסים אחרונים: {[pid[:8] for _, _, pid in targets]}")
    return targets

def collect_media_for_post(page, post_id: str, post_url: str):
    # פותח רק את הפוסט הזה, ולוקח רק מדיה שמכילה את המספר שלו
    media = []
    seen = set()
    def on_response(response):
        try:
            u = response.url
            if post_id not in u:
                return
            ct = response.headers.get("content-type", "").lower()
            low = u.lower()
            if ("video/" in ct or "image/" in ct or "/status-media/" in low):
                if u not in seen and not is_junk_image(u) and "blob:" not in u and "data:" not in u:
                    seen.add(u)
                    media.append(u)
        except:
            pass
    page.on("response", on_response)
    try:
        page.goto(post_url, wait_until="domcontentloaded", timeout=25000)
        page.wait_for_timeout(4000)
        # גם מה-DOM - רק מה שמכיל את המספר של הפוסט הזה
        dom_media = page.eval_on_selector_all("video, video source, img", """els => els.map(e => { if (e.tagName === 'IMG') return e.currentSrc || e.src || e.getAttribute('data-src') || ''; return e.currentSrc || e.src || ''; }).filter(Boolean)""")
        for u in dom_media:
            if post_id in u and u.startswith("http") and u not in seen and not is_junk_image(u):
                seen.add(u)
                media.append(u)
    finally:
        page.remove_listener("response", on_response)
    return media

def download_one(page, url: str, prefix: str, seq: int):
    # מנסה קודם קובץ מלא בלי thumbs, אחר כך את הממוזער
    candidates = []
    if "/thumbs/" in url:
        # הקובץ המלא באותו נתיב בלי thumbs, אבל הסיומת לא ידועה:
        # ממוזער תמיד .jpg, גם כשהמקור וידאו. מנסים וידאו קודם.
        full_url = url.replace("/thumbs/", "/")
        stem = full_url.rsplit(".", 1)[0]
        for ext in (".mp4", ".mov", ".webm", ".jpg", ".jpeg", ".png", ".webp"):
            candidates.append(stem + ext)
        # בלי גיבוי ממוזער: ממוזער בלבד אינו הורדה, והסטטוס ינסה שוב
    else:
        candidates.append(url)
    for try_url in candidates:
        try:
            if ".m3u8" in try_url.lower():
                continue
            resp = page.request.get(try_url, timeout=60000)
            if resp.status != 200:
                log(f"ניסיון נכשל HTTP {resp.status}: {try_url[:110]}")
                continue
            ct = resp.headers.get("content-type", "").lower()
            if "mpegurl" in ct or "x-mpegurl" in ct or "text/html" in ct:
                log(f"דילוג content-type {ct}: {try_url[:100]}")
                continue
            body = resp.body()
            total = len(body)
            if total < 200:
                log(f"דילוג - קובץ ריק {total} בייט: {try_url[:100]}")
                continue
            ext = guess_extension(try_url, ct)
            if not ext:
                log(f"דילוג - לא זיהיתי סיומת, content-type={ct}: {try_url[:100]}")
                continue
            out_path = OUTPUT_DIR / f"{prefix}_{seq}{ext}"
            out_path.write_bytes(body)
            kind = "מלא" if "/thumbs/" not in try_url else "ממוזער"
            log(f"נשמר ({kind}): {out_path.name} ({total} בייט, {ct}) - מ-{try_url[:80]}")
            return out_path
        except Exception as e:
            log(f"שגיאה בהורדת {try_url[:100]}: {e}")
            continue
    return None

def build_html_feed(cards: list[dict]):
    max_embed_bytes = MAX_EMBED_MB * 1024 * 1024
    cards_html = []
    large_files = []
    for c in cards:
        label = html.escape(c["label"])
        media_blocks = []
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
                    media_blocks.append(f'<div class="media-box"><video controls playsinline preload="metadata" src="{data_uri}"></video></div>')
                elif maintype == "image":
                    media_blocks.append(f'<div class="media-box"><img src="{data_uri}" alt="{label}" /></div>')
            else:
                large_files.append(fp)
                media_blocks.append(f'<div class="media-note">קובץ גדול ({round(size/1024/1024,2)} MB): <strong>{html.escape(fp.name)}</strong></div>')
        if not media_blocks:
            continue
        cards_html.append(f"""<article class="status-card"><div class="status-header"><span class="status-badge">סטטוס #{c["num"]}</span><span class="status-label">{label}</span></div>{"".join(media_blocks)}</article>""")
    page_html = f"""<!DOCTYPE html><html lang="he" dir="rtl"><head><meta charset="utf-8" /><meta name="viewport" content="width=device-width, initial-scale=1.0" /><title>סטטוסים — JewishStatus</title><style>* {{ box-sizing: border-box; }} body {{ margin:0; padding:20px 14px 48px; background:#0f1714; color:#f3f6f4; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; }} .feed-wrap {{ max-width:540px; margin:0 auto; display:flex; flex-direction:column; gap:18px; }} .feed-title {{ text-align:center; font-size:1.25rem; font-weight:700; color:#86efac; }} .status-card {{ background:linear-gradient(160deg,#163828 0%,#12261d 100%); border:1px solid rgba(134,239,172,0.22); border-radius:18px; padding:16px; }} .status-header {{ display:flex; gap:8px; margin-bottom:12px; font-size:0.85rem; color:#bbf7d0; }} .status-badge {{ background:#16a34a; color:#fff; font-weight:700; padding:3px 10px; border-radius:999px; }} .media-box {{ margin-top:10px; border-radius:12px; overflow:hidden; background:#000; }} .media-box img,.media-box video {{ display:block; width:100%; max-height:75vh; object-fit:contain; }} .media-note {{ margin-top:10px; padding:10px 12px; border-radius:10px; background:rgba(255,255,255,0.08); font-size:0.88rem; color:#fde68a; }}</style></head><body><main class="feed-wrap"><div class="feed-title">סטטוסים — JewishStatus</div>{"".join(cards_html)}</main></body></html>"""
    HTML_FILE.write_text(page_html, encoding="utf-8")
    log(f"נוצר קובץ HTML: {HTML_FILE} ({round(HTML_FILE.stat().st_size/1024/1024,2)} MB)")
    return HTML_FILE, large_files

def main() -> None:
    log("הורדת מדיה מ-JewishStatus והטמעה ב-HTML")
    history = load_history()
    log(f"היסטוריה קיימת: {len(history)} סטטוסים כבר הורדו")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--disable-dev-shm-usage", "--no-sandbox"])
        context = browser.new_context(user_agent=USER_AGENT)
        page = context.new_page()
        page.set_default_timeout(25000)
        all_targets = discover_targets(page)
        log(f"נמצאו {len(all_targets)} סטטוסים אחרונים באתר")
        targets = []
        skipped = 0
        for label, url, pid in all_targets:
            if pid in history:
                skipped += 1
                continue
            targets.append((label, url, pid))
        log(f"מדלג על {skipped} ישנים, נשארו {len(targets)} חדשים להורדה")
        if not targets:
            log("אין סטטוסים חדשים")
            browser.close()
            return
        cards_data = []
        successful_pids = []
        downloaded_total = 0
        seq = 0
        seen_global = set()
        for idx, (label, post_url, pid) in enumerate(targets, start=1):
            log(f"\n--- בודק {idx}. {label} - {pid} ---")
            media_urls = [post_url]  # כתובת הממוזער מהגריד; ההורדה גוזרת ממנה את הקובץ המלא
            log(f"כתובת מדיה מהגריד: {post_url[:120]}")
            for u in media_urls:
                log(f"מדיה: {u[:120]}")
            item_files = []
            for u in media_urls:
                if u in seen_global:
                    continue
                seen_global.add(u)
                seq += 1
                saved = download_one(page, u, label, seq)
                if saved:
                    item_files.append(saved)
                    downloaded_total += 1
            if item_files:
                cards_data.append({"num": idx, "label": label, "files": item_files})
                successful_pids.append(pid)
            else:
                log(f"לא נמצאה מדיה לפוסט {label}")
        browser.close()
        if downloaded_total == 0:
            log("לא נשמרו קובצי מדיה חדשים")
            return
        html_path, large_files = build_html_feed(cards_data)
        token = get_access_token()
        folder_id = get_daily_subfolder(token, "סטטוסים")
        upload_to_drive(html_path, token, folder_id)
        for fp in large_files:
            upload_to_drive(fp, token, folder_id)
        # רק סטטוסים שהורדו בהצלחה נכנסים להיסטוריה; כשל ינסה שוב בריצה הבאה
        save_history(successful_pids)
        log(f"סיום: {downloaded_total} קבצים הועלו")

if __name__ == "__main__":
    main()
