import base64
import html
import os
from datetime import datetime, timedelta
from pathlib import Path
import re
import requests
from bs4 import BeautifulSoup

# ===== הערוצים שלך - כבר מודבק, לא לגעת =====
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

HISTORY_FILE = Path("telegram_history.txt")
LAST_RUN_FILE = Path("telegram_last_run.txt")
OUTPUT_DIR = Path("embedded")
OUTPUT_DIR.mkdir(exist_ok=True)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Referer": "https://t.me/"
}

def log(msg):
    print(msg, flush=True)

def israel_now():
    # בגיטהאב השעון הוא UTC, בישראל +2 בחורף
    return datetime.utcnow() + timedelta(hours=2)

def load_history():
    if not HISTORY_FILE.exists():
        return set()
    return {l.strip() for l in HISTORY_FILE.read_text(encoding="utf-8").splitlines() if l.strip()}

def save_history(new_ids):
    if not new_ids:
        return
    old = load_history()
    all_ids = old | set(new_ids)
    HISTORY_FILE.write_text("\n".join(sorted(all_ids)) + "\n", encoding="utf-8")

def load_last_run():
    # אם אין קובץ - פעם ראשונה, לוקחים 12 שעות אחורה
    if not LAST_RUN_FILE.exists():
        return israel_now() - timedelta(hours=12)
    try:
        txt = LAST_RUN_FILE.read_text(encoding="utf-8").strip()
        return datetime.fromisoformat(txt)
    except:
        return israel_now() - timedelta(hours=12)

def save_last_run(dt):
    LAST_RUN_FILE.write_text(dt.isoformat(), encoding="utf-8")
    log(f"נשמר זמן הרצה אחרונה: {dt.strftime('%d-%m-%Y %H:%M')}")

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
    r = requests.get("https://www.googleapis.com/drive/v3/files",
        headers={"Authorization": f"Bearer {token}"},
        params={"q": q, "fields": "files(id,name)"}, timeout=30)
    files = r.json().get("files", [])
    return files[0]["id"] if files else None

def create_folder(name, parent_id, token):
    r = requests.post("https://www.googleapis.com/drive/v3/files",
        headers={"Authorization": f"Bearer {token}"},
        json={"name": name, "mimeType": "application/vnd.google-apps.folder", "parents": [parent_id]}, timeout=30)
    r.raise_for_status()
    return r.json()["id"]

def get_daily_subfolder(token, sub_name):
    root = os.getenv("DRIVE_FOLDER_ID", "").strip()
    today = israel_now().strftime("%d-%m-%Y")
    daily_id = find_folder(today, root, token)
    if not daily_id:
        daily_id = create_folder(today, root, token)
        log(f"נוצרה תיקיית יום חדשה: {today}")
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
    r = requests.post("https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart",
        headers=headers, files=files, timeout=600)
    r.raise_for_status()
    log(f"הועלה לדרייב: {file_path.name}")

def build_html(cards, part_num, total_parts, channel_name):
    cards_html = "".join(cards)
    return f"""<!DOCTYPE html>
<html lang="he" dir="rtl">
<head><meta charset="utf-8" /><meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{html.escape(channel_name)} - חלק {part_num}/{total_parts}</title>
<style>
* {{ box-sizing: border-box; }}
body {{ margin:0; padding:0; background:#a8d5a2; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif; }}
.bg {{ background-color:#a8d5a2; background-image: radial-gradient(rgba(255,255,255,0.15) 1px, transparent 1px); background-size:22px 22px; min-height:100vh; padding-bottom:40px; }}
.topbar {{ position:sticky; top:0; z-index:10; display:flex; align-items:center; gap:10px; background:#fff; padding:8px 12px; box-shadow:0 1px 4px rgba(0,0,0,0.15); }}
.topbar .avatar {{ width:42px; height:42px; border-radius:50%; background:#5b9bd5; color:#fff; display:flex; align-items:center; justify-content:center; font-weight:800; font-size:18px; }}
.topbar .t {{ flex:1; }}
.topbar .name {{ font-weight:800; font-size:16px; }}
.topbar .subs {{ font-size:12px; color:#888; }}
.wrap {{ max-width:560px; margin:0 auto; display:flex; flex-direction:column; gap:12px; padding:12px 10px; }}
.date-pill {{ align-self:center; background:#7aa87a; color:#fff; font-size:13px; padding:4px 14px; border-radius:999px; }}
.bubble {{ background:#fff; border-radius:16px 16px 16px 4px; overflow:hidden; box-shadow:0 1px 2px rgba(0,0,0,0.12); }}
.bubble-inner {{ padding:8px 10px 6px; }}
.channel-name {{ color:#d35400; font-weight:800; font-size:14px; margin-bottom:6px; }}
.media-box {{ margin:0; background:#000; }}
.media-box img, .media-box video {{ display:block; width:100%; max-height:70vh; object-fit:contain; }}
.text {{ white-space:pre-wrap; font-size:15px; line-height:1.5; color:#111; margin:8px 0 6px; }}
.meta {{ display:flex; gap:6px; align-items:center; font-size:12px; color:#888; margin-top:6px; }}
.video-link {{ display:block; background:#222; color:#fff; text-align:center; padding:18px 10px; text-decoration:none; font-size:15px; font-weight:700; }}
</style></head>
<body><div class="bg"><div class="topbar"><div class="avatar">T</div><div class="t"><div class="name">{html.escape(channel_name)} ✓</div><div class="subs">ערוץ טלגרם</div></div></div><div class="wrap"><div style="text-align:center; font-weight:700; color:#2e5d2e;">טלגרם - חלק {part_num} מתוך {total_parts}</div>{cards_html}</div></div></body></html>
"""

def download_bytes(url):
    try:
        r = requests.get(url, headers=HEADERS, timeout=120)
        if r.status_code == 200 and len(r.content) > 1000:
            return r.content
    except Exception as e:
        log(f"שגיאה בהורדה {url[:70]}: {e}")
    return None

def get_post_id(msg_div):
    link = msg_div.find("a", class_="tgme_widget_message_date")
    if link and link.get("href"):
        parts = link["href"].strip("/").split("/")
        if parts:
            try:
                return int(parts[-1])
            except:
                return 0
    return 0

def get_msg_datetime(msg_div):
    link = msg_div.find("a", class_="tgme_widget_message_date")
    if link and link.find("time"):
        dt_str = link.find("time").get("datetime", "")
        try:
            dt_obj = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
            # הופך לשעון ישראל
            return dt_obj + timedelta(hours=2)
        except:
            pass
    return None

def find_video_url(msg_div):
    # 1. תגית video רגילה
    for v in msg_div.find_all("video"):
        if v.get("src"):
            return v.get("src")
        src_tag = v.find("source")
        if src_tag and src_tag.get("src"):
            return src_tag.get("src")
        if v.get("data-src"):
            return v.get("data-src")
    # 2. כפתור נגן וידאו
    for a in msg_div.find_all("a", href=True):
        cls = " ".join(a.get("class", []))
        href = a["href"]
        if "video" in cls and href.startswith("http"):
            return href
        if ".mp4" in href and href.startswith("http"):
            return href
    # 3. קובץ מצורף שהוא וידאו
    doc = msg_div.find("a", class_="tgme_widget_message_document_wrap")
    if doc and doc.get("href") and doc.get("href").startswith("http"):
        txt = doc.get_text().lower()
        if ".mp4" in txt or "video" in txt or "mp4" in txt:
            return doc.get("href")
    return None

def fetch_channel_messages(username):
    # מביא עד 3 עמודים אחורה כדי לא לפספס אם היו הרבה הודעות
    all_msgs = {}
    before = None
    for page in range(3):
        url = f"https://t.me/s/{username}"
        if before:
            url = f"{url}?before={before}"
        try:
            r = requests.get(url, headers=HEADERS, timeout=30)
            soup = BeautifulSoup(r.text, "html.parser")
            msgs = soup.find_all("div", class_="tgme_widget_message")
            if not msgs:
                break
            for m in msgs:
                pid = get_post_id(m)
                if pid and pid not in all_msgs:
                    all_msgs[pid] = m
            # לעמוד הבא - לוקחים את הכי ישן
            oldest = min([get_post_id(m) for m in msgs if get_post_id(m) > 0], default=0)
            if oldest == 0 or oldest == before:
                break
            before = oldest
            if len(msgs) < 10:
                break
        except Exception as e:
            log(f"שגיאה בטעינת עמוד {username}: {e}")
            break
    # מסדר מהישן לחדש לפי מספר הודעה
    sorted_ids = sorted(all_msgs.keys())
    return [all_msgs[i] for i in sorted_ids]

def main():
    history = load_history()
    last_run = load_last_run()
    # חפיפה של 10 דקות כדי לא לפספס הודעה שנכתבה בדיוק בזמן הריצה - הכפילות נמנעת על ידי ההיסטוריה
    filter_time = last_run - timedelta(minutes=10)
    run_start = israel_now()

    log(f"הרצה אחרונה הייתה: {last_run.strftime('%d-%m-%Y %H:%M')}")
    log(f"מוריד רק הודעות אחרי: {filter_time.strftime('%d-%m-%Y %H:%M')}")

    all_items = []  # (datetime, card_html)
    new_ids = []
    total_photos = 0
    total_videos = 0
    total_video_links = 0
    total_bytes = 0

    for ch in CHANNELS:
        username = ch["username"]
        display_name = ch["name"]
        log(f"\n--- בודק ערוץ: {display_name} ---")
        try:
            messages = fetch_channel_messages(username)
            new_for_channel = 0
            skipped_old = 0
            for msg_div in messages:
                post_id = get_post_id(msg_div)
                if not post_id:
                    continue
                msg_key = f"{username}:{post_id}"
                # בדיקה 1: כבר הורדנו לפי מספר
                if msg_key in history:
                    continue
                # בדיקה 2: לפי שעה - זה התיקון שלך
                msg_dt = get_msg_datetime(msg_div)
                if msg_dt and msg_dt <= filter_time:
                    skipped_old += 1
                    continue
                if not msg_dt:
                    msg_dt = run_start

                text_div = msg_div.find("div", class_="tgme_widget_message_text")
                text = text_div.get_text("\n", strip=False) if text_div else ""
                text_html = f'<div class="text">{html.escape(text)}</div>' if text.strip() else ""

                media_html = ""
                # קודם מחפשים וידאו - כי לפעמים יש גם תמונת קאבר
                video_url = find_video_url(msg_div)
                if video_url:
                    data = download_bytes(video_url)
                    if data and len(data) < 35 * 1024 * 1024:
                        b64 = base64.b64encode(data).decode("ascii")
                        media_html = f'<div class="media-box"><video controls playsinline preload="metadata" src="data:video/mp4;base64,{b64}"></video></div>'
                        total_videos += 1
                        total_bytes += len(data)
                        log(f"סרטון ירד: {username}_{post_id} ({len(data)/1024/1024:.1f} MB)")
                    else:
                        # סרטון גדול מדי או נכשל - לא מוותרים, שמים קישור לחיץ
                        link = f"https://t.me/{username}/{post_id}"
                        media_html = f'<a class="video-link" href="{link}" target="_blank">▶ לחץ לצפייה בסרטון בטלגרם - {display_name}</a>'
                        total_video_links += 1
                        log(f"סרטון גדול / נכשל, נשמר כקישור: {username}_{post_id}")

                # אם אין וידאו - מחפשים תמונה
                if not media_html:
                    photo_wrap = msg_div.find("a", class_="tgme_widget_message_photo_wrap")
                    if photo_wrap and photo_wrap.get("style"):
                        m = re.search(r"url\('([^']+)'\)", photo_wrap["style"])
                        if m:
                            img_url = m.group(1)
                            data = download_bytes(img_url)
                            if data:
                                b64 = base64.b64encode(data).decode("ascii")
                                media_html = f'<div class="media-box"><img src="data:image/jpeg;base64,{b64}" /></div>'
                                total_photos += 1
                                total_bytes += len(data)

                if not text_html and not media_html:
                    continue

                time_str = msg_dt.strftime("%H:%M") if msg_dt else ""
                card = f"""<div class="bubble">{media_html}<div class="bubble-inner"><div class="channel-name">{html.escape(display_name)}</div>{text_html}<div class="meta"><span>{time_str}</span></div></div></div>"""
                all_items.append((msg_dt, card))
                new_ids.append(msg_key)
                new_for_channel += 1

            log(f"חדש ל-{display_name}: {new_for_channel}, ישן שדילגנו: {skipped_old}")

        except Exception as e:
            log(f"שגיאה בערוץ {display_name}: {e}")

    if not all_items:
        log("אין הודעות חדשות - מעדכן רק את השעון")
        save_last_run(run_start)
        return

    # מסדר הכל לפי שעה - מהישן לחדש, כמו בטלגרם
    all_items.sort(key=lambda x: x[0])
    all_cards = []
    current_date = ""
    for dt, card in all_items:
        date_str = dt.strftime("%d %B %Y")
        if date_str != current_date:
            current_date = date_str
            all_cards.append(f'<div class="date-pill">{date_str}</div>')
        all_cards.append(card)

    log(f"סה״כ: {total_photos} תמונות, {total_videos} סרטונים מוטמעים, {total_video_links} סרטונים כקישור ({total_bytes/1024/1024:.1f} MB)")

    mid = (len(all_cards) + 1) // 2
    groups = [all_cards[:mid], all_cards[mid:]]
    if len(groups[1]) == 0:
        groups = [groups[0]]

    html_files = []
    first_channel = CHANNELS[0]["name"] if CHANNELS else "טלגרם"
    for idx, group in enumerate(groups, start=1):
        html_text = build_html(group, idx, len(groups), first_channel)
        out = OUTPUT_DIR / f"טלגרם_חלק_{idx}.html"
        out.write_text(html_text, encoding="utf-8")
        html_files.append(out)

    # העלאה - רק HTML, בלי זיפ
    token = get_access_token()
    folder_id = get_daily_subfolder(token, "טלגרם")
    for f in html_files:
        upload_to_drive(f, token, folder_id)

    save_history(new_ids)
    save_last_run(run_start)
    log(f"סיום: {len(new_ids)} הודעות חדשות הועלו")

if __name__ == "__main__":
    main()
