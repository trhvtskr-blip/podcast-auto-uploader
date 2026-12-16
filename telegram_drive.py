import asyncio
import base64
import html
import os
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
import requests
from telethon import TelegramClient
from telethon.sessions import StringSession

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
OUTPUT_DIR = Path("embedded")
OUTPUT_DIR.mkdir(exist_ok=True)

def log(msg):
    print(msg, flush=True)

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
    log(f"היסטוריה נשמרה: {len(new_ids)} חדשים, סה״כ {len(all_ids)}")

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
    today = (datetime.now() + timedelta(hours=2)).strftime("%d-%m-%Y")
    daily_id = find_folder(today, root, token)
    if not daily_id:
        daily_id = create_folder(today, root, token)
        log(f"נוצרה תיקיית יום חדשה: {today}")
    sub_id = find_folder(sub_name, daily_id, token)
    if not sub_id:
        sub_id = create_folder(sub_name, daily_id, token)
        log(f"נוצרה תת-תיקייה: {sub_name}")
    return sub_id

def upload_to_drive(file_path: Path, token: str):
    import json
    folder_id = get_daily_subfolder(token, "טלגרם")
    metadata = {"name": file_path.name, "parents": [folder_id]}
    files = {
        "metadata": ("metadata", json.dumps(metadata), "application/json"),
        "file": (file_path.name, open(file_path, "rb"), "application/zip"),
    }
    headers = {"Authorization": f"Bearer {token}"}
    r = requests.post("https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart",
        headers=headers, files=files, timeout=300)
    r.raise_for_status()
    log(f"עלה לדרייב: {file_path.name} לתוך תיקיית היום / טלגרם")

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
.topbar .back {{ font-size:22px; }}
.topbar .avatar {{ width:42px; height:42px; border-radius:50%; background:#5b9bd5; color:#fff; display:flex; align-items:center; justify-content:center; font-weight:800; font-size:18px; }}
.topbar .t {{ flex:1; }}
.topbar .name {{ font-weight:800; font-size:16px; }}
.topbar .subs {{ font-size:12px; color:#888; }}
.topbar .dots {{ font-size:22px; }}
.wrap {{ max-width:560px; margin:0 auto; display:flex; flex-direction:column; gap:12px; padding:12px 10px; }}
.date-pill {{ align-self:center; background:#7aa87a; color:#fff; font-size:13px; padding:4px 14px; border-radius:999px; }}
.bubble {{ background:#fff; border-radius:16px 16px 16px 4px; overflow:hidden; box-shadow:0 1px 2px rgba(0,0,0,0.12); }}
.bubble-inner {{ padding:8px 10px 6px; }}
.channel-name {{ color:#d35400; font-weight:800; font-size:14px; margin-bottom:6px; }}
.media-box {{ margin:0; background:#000; }}
.media-box img, .media-box video {{ display:block; width:100%; max-height:70vh; object-fit:contain; }}
.text {{ white-space:pre-wrap; font-size:15px; line-height:1.5; color:#111; margin:8px 0 6px; }}
.reactions {{ display:flex; flex-wrap:wrap; gap:6px; margin-top:8px; }}
.react {{ background:#e8f1ff; border-radius:999px; padding:3px 10px; font-size:13px; display:flex; gap:4px; align-items:center; }}
.meta {{ display:flex; gap:6px; align-items:center; font-size:12px; color:#888; margin-top:6px; }}
</style></head>
<body><div class="bg"><div class="topbar"><div class="back">←</div><div class="avatar">{html.escape(channel_name[:1])}</div><div class="t"><div class="name">{html.escape(channel_name)} ✓</div><div class="subs">ערוץ טלגרם</div></div><div class="dots">⋮</div></div><div class="wrap"><div style="text-align:center; font-weight:700; color:#2e5d2e;">טלגרם - חלק {part_num} מתוך {total_parts}</div>{cards_html}</div></div></body></html>
"""

async def main():
    history = load_history()
    api_id = int(os.getenv("TELEGRAM_API_ID", "0"))
    api_hash = os.getenv("TELEGRAM_API_HASH", "")
    session_str = os.getenv("TELEGRAM_SESSION_STRING", "")
    client = TelegramClient(StringSession(session_str), api_id, api_hash)
    await client.start()
    all_cards = []
    new_ids = []
    current_date = ""
    for ch in CHANNELS:
        username = ch["username"]
        display_name = ch["name"]
        log(f"\nבודק ערוץ: {display_name}")
        try:
            async for msg in client.iter_messages(username, limit=30):
                msg_key = f"{username}:{msg.id}"
                if msg_key in history:
                    continue
                text = msg.text or ""
                text_html = f'<div class="text">{html.escape(text)}</div>' if text.strip() else ""
                media_html = ""
                try:
                    if msg.photo:
                        data = await client.download_media(msg, file=bytes)
                        if data:
                            b64 = base64.b64encode(data).decode("ascii")
                            media_html = f'<div class="media-box"><img src="data:image/jpeg;base64,{b64}" /></div>'
                    elif msg.video or (msg.document and msg.document.mime_type and msg.document.mime_type.startswith("video")):
                        data = await client.download_media(msg, file=bytes)
                        if data:
                            mime = "video/mp4"
                            if msg.document and msg.document.mime_type:
                                mime = msg.document.mime_type
                            b64 = base64.b64encode(data).decode("ascii")
                            media_html = f'<div class="media-box"><video controls playsinline preload="metadata" src="data:{mime};base64,{b64}"></video></div>'
                    elif msg.document and msg.document.mime_type and msg.document.mime_type.startswith("image"):
                        data = await client.download_media(msg, file=bytes)
                        if data:
                            b64 = base64.b64encode(data).decode("ascii")
                            media_html = f'<div class="media-box"><img src="data:{msg.document.mime_type};base64,{b64}" /></div>'
                except Exception as e:
                    log(f"שגיאה בהורדת מדיה: {e}")
                if not text_html and not media_html:
                    continue
                date_str = msg.date.strftime("%d %B %Y") if msg.date else ""
                time_str = msg.date.strftime("%H:%M") if msg.date else ""
                if date_str != current_date:
                    current_date = date_str
                    all_cards.append(f'<div class="date-pill">{date_str}</div>')
                views = getattr(msg, "views", 0) or 0
                views_html = f"👁️ {views/1000:.1f}K" if views >= 1000 else f"👁️ {views}"
                reactions_html = ""
                try:
                    if msg.reactions and msg.reactions.results:
                        pills = []
                        for r in msg.reactions.results:
                            emo = getattr(r.reaction, "emoticon", "👍") if hasattr(r, "reaction") else "👍"
                            pills.append(f'<span class="react">{emo} {r.count}</span>')
                        reactions_html = f'<div class="reactions">{"".join(pills)}</div>'
                except:
                    pass
                card = f"""<div class="bubble">{media_html}<div class="bubble-inner"><div class="channel-name">{html.escape(display_name)}</div>{text_html}{reactions_html}<div class="meta"><span>{views_html}</span><span>{time_str}</span></div></div></div>"""
                all_cards.append(card)
                new_ids.append(msg_key)
        except Exception as e:
            log(f"שגיאה בערוץ {display_name}: {e}")
    await client.disconnect()
    if not all_cards:
        log("אין הודעות חדשות")
        return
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
    now = datetime.now() + timedelta(hours=2)
    zip_name = f"טלגרם_מוטמע_{now.strftime('%d-%m-%Y_%H-%M')}.zip"
    zip_path = Path(zip_name)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in html_files:
            z.write(f, f.name)
    token = get_access_token()
    upload_to_drive(zip_path, token)
    save_history(new_ids)
    log("סיום")

if __name__ == "__main__":
    asyncio.run(main())
