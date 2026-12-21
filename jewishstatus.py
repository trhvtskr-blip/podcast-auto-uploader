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
# כל המדיה מוטמעת בתוך ה-HTML, בלי מגבלת גודל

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
    cat_id = find_folder(sub_name, root, token)
    if not cat_id:
        cat_id = create_folder(sub_name, root, token)
    sub_id = find_folder(today, cat_id, token)
    if not sub_id:
        sub_id = create_folder(today, cat_id, token)
    return sub_id

def upload_to_drive(file_path: Path, token: str, folder_id: str):
    import json
    metadata = {"name": file_path.name, "parents": [folder_id]}
    headers = {"Authorization": f"Bearer {token}"}
    size = file_path.stat().st_size
    if size <= 5 * 1024 * 1024:
        with open(file_path, "rb") as fh:
            files = {
                "metadata": ("metadata", json.dumps(metadata), "application/json"),
                "file": (file_path.name, fh, "application/octet-stream"),
            }
            r = requests.post(
                "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart",
                headers=headers, files=files, timeout=600)
        r.raise_for_status()
    else:
        # HTML עם כל הסרטונים מוטמעים יכול להיות גדול: העלאה מתחדשת (resumable)
        init = requests.post(
            "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable",
            headers={**headers,
                     "Content-Type": "application/json; charset=UTF-8",
                     "X-Upload-Content-Type": "application/octet-stream",
                     "X-Upload-Content-Length": str(size)},
            json=metadata, timeout=60)
        init.raise_for_status()
        session_url = init.headers["Location"]
        chunk_size = 8 * 1024 * 1024
        offset = 0
        with open(file_path, "rb") as fh:
            while offset < size:
                chunk = fh.read(chunk_size)
                end = offset + len(chunk) - 1
                r = requests.put(
                    session_url, data=chunk,
                    headers={"Content-Length": str(len(chunk)),
                             "Content-Range": f"bytes {offset}-{end}/{size}"},
                    timeout=600)
                if r.status_code in (200, 201):
                    break
                if r.status_code != 308:
                    r.raise_for_status()
                offset = end + 1
    log(f"הועלה לדרייב: {file_path.name} ({round(size/1024/1024,2)} MB)")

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
        # הקובץ המלא תחת /creators/ באותו מזהה, אבל הסיומת לא ידועה:
        # ממוזער תמיד .jpg, גם כשהמקור וידאו. מנסים וידאו קודם.
        full_url = url.replace("/thumbs/", "/creators/")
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


def _strip_tags(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", " ", fragment)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()

def _caption_from_link_text(text: str) -> str:
    # טקסט הקישור ברשימת הסטטוסים: "Dec 17, 2026 — הכיתוב" או רק תאריך
    m = re.match(r"^[A-Z][a-z]{2} \d{1,2}, \d{4}\s*[\u2014\u2013-]\s*(.+)$", text)
    if m:
        return m.group(1).strip()
    if re.match(r"^[A-Z][a-z]{2} \d{1,2}, \d{4}$", text):
        return ""
    return ""

def _caption_from_status_page(page_html: str) -> str:
    # כותרת הדף: "Velvel Kirshenbaum status, Dec 17, 2026: הכיתוב | JewishStatus"
    for pattern in (
        r'<meta[^>]+og:title[^>]+content="([^"]*)"',
        r'<meta[^>]+content="([^"]*)"[^>]+og:title',
        r"<title>([^<]*)</title>",
    ):
        m = re.search(pattern, page_html, re.I)
        if m:
            title = html.unescape(m.group(1)).strip()
            tm = re.search(r"status, [^:]*:\s*(.+?)\s*\|\s*JewishStatus$", title)
            if tm:
                return tm.group(1).strip()
    # תיאור: "Watch ... on JewishStatus. הכיתוב"
    m = re.search(r'on JewishStatus\.\s*([^"]+)"', page_html)
    if m:
        return html.unescape(m.group(1)).strip()
    return ""

def fetch_captions(wanted: set[str]) -> dict[str, str]:
    """ממפה מזהה מדיה -> כיתוב הסטטוס (הטקסט שמופיע מתחת למדיה בצופה).

    דף היוצר (/c/) מכיל רשימת סטטוסים אחרונים עם קישור /s/<slug>/<post>
    לכל סטטוס ועם הכיתוב בטקסט הקישור. פותחים כל קישור, מוצאים בדף
    את מזהה המדיה מכתובת status-media/creators, ומחברים לכיתוב.
    מחזיר גם כיתוב ריק לסטטוס שנמצא אבל אין לו כיתוב.
    """
    captions: dict[str, str] = {}
    if not wanted:
        return captions
    headers = {"User-Agent": USER_AGENT}
    try:
        r = requests.get(VIEWER_URL, headers=headers, timeout=30)
        r.raise_for_status()
        list_html = r.text
    except Exception as e:
        log(f"לא הצלחתי להביא רשימת סטטוסים לכיתובים: {e}")
        return captions
    links = []
    seen_hrefs = set()
    for m in re.finditer(r'<a[^>]+href="([^"]*/s/[^"]+)"[^>]*>(.*?)</a>', list_html, re.S | re.I):
        href = html.unescape(m.group(1)).split("?")[0]
        if href in seen_hrefs:
            continue
        seen_hrefs.add(href)
        links.append((href, _strip_tags(m.group(2))))
    log(f"נמצאו {len(links)} קישורי סטטוסים לחיפוש כיתובים")
    media_re = re.compile(
        r"/status-media/(?:creators|thumbs)/[0-9a-f-]{36}/([0-9a-f-]{36})\.", re.I)
    for href, link_text in links[:60]:
        if len(captions) >= len(wanted):
            break
        url = href if href.startswith("http") else "https://jewishstatus.com" + href
        try:
            pr = requests.get(url, headers=headers, timeout=30)
            if pr.status_code != 200:
                continue
            page_html = pr.text
        except Exception as e:
            log(f"שגיאה בפתיחת דף סטטוס לכיתוב {url[:90]}: {e}")
            continue
        mm = media_re.search(page_html)
        if not mm:
            continue
        media_id = mm.group(1).lower()
        if media_id not in wanted or media_id in captions:
            continue
        caption = _caption_from_link_text(link_text) or _caption_from_status_page(page_html)
        captions[media_id] = caption
        log(f"כיתוב ל-{media_id[:8]}: {caption if caption else '(אין כיתוב)'}")
    missing = wanted - set(captions)
    if missing:
        log(f"לא נמצא דף סטטוס לכיתוב עבור: {[p[:8] for p in sorted(missing)]}")
    return captions

def build_html_feed(cards: list[dict]):
    cards_html = []
    large_files = []  # נשאר ריק: הכל מוטמע ב-HTML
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
            # מטמיעים כל קובץ, גם סרטון גדול, כדי שה-HTML יהיה שלם בפני עצמו
            b64 = base64.b64encode(fp.read_bytes()).decode("ascii")
            data_uri = f"data:{mime};base64,{b64}"
            if maintype == "video":
                media_blocks.append(f'<div class="media-box"><video controls playsinline preload="metadata" src="{data_uri}"></video></div>')
            elif maintype == "image":
                media_blocks.append(f'<div class="media-box"><img src="{data_uri}" alt="{label}" /></div>')
            log(f"מוטמע ב-HTML: {fp.name} ({round(size/1024/1024,2)} MB)")
        if not media_blocks:
            continue
        caption = (c.get("caption") or "").strip()
        caption_html = f'<div class="status-caption">{html.escape(caption)}</div>' if caption else ""
        cards_html.append(f"""<article class="status-card"><div class="status-header"><span class="status-badge">סטטוס #{c["num"]}</span><span class="status-label">{label}</span></div>{"".join(media_blocks)}{caption_html}</article>""")
    page_html = f"""<!DOCTYPE html><html lang="he" dir="rtl"><head><meta charset="utf-8" /><meta name="viewport" content="width=device-width, initial-scale=1.0" /><title>סטטוסים — JewishStatus</title><style>* {{ box-sizing: border-box; }} body {{ margin:0; padding:20px 14px 48px; background:#0f1714; color:#f3f6f4; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; }} .feed-wrap {{ max-width:540px; margin:0 auto; display:flex; flex-direction:column; gap:18px; }} .feed-title {{ text-align:center; font-size:1.25rem; font-weight:700; color:#86efac; }} .status-card {{ background:linear-gradient(160deg,#163828 0%,#12261d 100%); border:1px solid rgba(134,239,172,0.22); border-radius:18px; padding:16px; }} .status-header {{ display:flex; gap:8px; margin-bottom:12px; font-size:0.85rem; color:#bbf7d0; }} .status-badge {{ background:#16a34a; color:#fff; font-weight:700; padding:3px 10px; border-radius:999px; }} .media-box {{ margin-top:10px; border-radius:12px; overflow:hidden; background:#000; }} .media-box img,.media-box video {{ display:block; width:100%; max-height:75vh; object-fit:contain; }} .media-note {{ margin-top:10px; padding:10px 12px; border-radius:10px; background:rgba(255,255,255,0.08); font-size:0.88rem; color:#fde68a; }} .status-caption {{ margin-top:12px; padding:10px 12px; border-radius:10px; background:rgba(0,0,0,0.35); font-size:1rem; line-height:1.55; text-align:center; white-space:pre-wrap; word-break:break-word; }}</style></head><body><main class="feed-wrap"><div class="feed-title">סטטוסים — JewishStatus</div>{"".join(cards_html)}</main></body></html>"""
    HTML_FILE.write_text(page_html, encoding="utf-8")
    log(f"נוצר קובץ HTML: {HTML_FILE} ({round(HTML_FILE.stat().st_size/1024/1024,2)} MB)")
    return HTML_FILE, large_files

def main() -> None:
    # עצור לבקשת חיים (21-12-2026): ריצות מתוזמנות לא מורידות כלום.
    # הכפתור הידני (workflow_dispatch) עדיין עובד. להחזרה: למחוק את שלוש השורות הבאות.
    if os.getenv("GITHUB_EVENT_NAME") == "schedule":
        log("סטטוסים עצורים לבקשת חיים - ריצה מתוזמנת מדלגת")
        return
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
        captions = fetch_captions({pid for _, _, pid in targets})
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
                cards_data.append({"num": idx, "label": label, "files": item_files, "caption": captions.get(pid, "")})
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
