import os
import json
import re
import requests
import feedparser
from datetime import datetime, timedelta
from pathlib import Path

# ===== כל הפודקאסטים שלך - כבר מודבק, לא לגעת =====
RSS_FEEDS = {
    "Nadav_Perry": "https://anchor.fm/s/10ea64dc0/podcast/rss",
    "Tzemed_Reim": "https://anchor.fm/s/11479e1e4/podcast/rss",
    "HaLiberal": "https://anchor.fm/s/1152a1cbc/podcast/rss",
    "Al_HaMashmaut": "https://feeds.buzzsprout.com/278171.rss",
    "Gadi_Taub": "https://feeds.captivate.fm/shomersaf/",
    "Ori_Melamed": "https://anchor.fm/s/f5b254a8/podcast/rss",
    "Hayda": "https://feeds.megaphone.fm/POLTD6860225458",
    "HaKoteret": "https://www.omnycontent.com/d/playlist/de0f04c1-f777-4661-b029-af6d01426cad/026b5414-4254-4038-9761-af7a00e8707e/30c4e768-7d14-4c98-bb13-af7a00e87095/podcast.rss",
    "Besalon_Shel_Sharon": "https://feed.podbean.com/sharongaloffice/feed.xml",
}

HISTORY = "downloaded.json"
HEADERS = {"User-Agent": "Mozilla/5.0"}

def log(msg):
    print(msg, flush=True)

def clean_name(text):
    text = re.sub(r'[\\/:*?"<>|]', '', text)
    return text.strip()[:100]

def load_history():
    if os.path.exists(HISTORY):
        try:
            with open(HISTORY, "r", encoding="utf-8") as f:
                return set(json.load(f))
        except:
            return set()
    return set()

def save_history(history):
    with open(HISTORY, "w", encoding="utf-8") as f:
        json.dump(list(history), f, ensure_ascii=False, indent=2)

def get_access_token():
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": os.getenv("GOOGLE_OAUTH_CLIENT_ID"),
        "client_secret": os.getenv("GOOGLE_OAUTH_CLIENT_SECRET"),
        "refresh_token": os.getenv("GOOGLE_OAUTH_REFRESH_TOKEN"),
        "grant_type": "refresh_token",
    }, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]

# ===== תיקיית יום + תת-תיקייה =====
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

def upload_to_drive(file_path, token, folder_id):
    metadata = {"name": Path(file_path).name, "parents": [folder_id]}
    files = {
        "metadata": ("metadata", json.dumps(metadata), "application/json"),
        "file": (Path(file_path).name, open(file_path, "rb"), "application/octet-stream"),
    }
    headers = {"Authorization": f"Bearer {token}"}
    r = requests.post("https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart",
        headers=headers, files=files, timeout=600)
    r.raise_for_status()
    log(f"עלה לדרייב: {Path(file_path).name}")

def get_audio_url(entry):
    # מנסה כל דרך אפשרית למצוא את קובץ האודיו
    if hasattr(entry, "enclosures") and entry.enclosures:
        for enc in entry.enclosures:
            if enc.get("href"):
                return enc.get("href")
    for link in getattr(entry, "links", []):
        if link.get("type", "").startswith("audio") or link.get("href", "").endswith(".mp3"):
            return link.get("href")
    return None

def main():
    history = load_history()
    token = get_access_token()
    folder_id = get_daily_subfolder(token, "פודקאסטים")
    new_count = 0

    for name, url in RSS_FEEDS.items():
        log(f"--- בודק: {name} ---")
        try:
            r = requests.get(url, timeout=30, headers=HEADERS)
            log(f"[{name}] status={r.status_code}, bytes={len(r.content)}")
            feed = feedparser.parse(r.content)
            # 2 האחרונים בלבד
            for entry in feed.entries[:2]:
                title = clean_name(entry.get("title", "פרק"))
                audio_url = get_audio_url(entry)
                if not audio_url:
                    log(f"[{name}] אין קישור אודיו ל: {title}")
                    continue
                # מזהה ייחודי - כדי לא להוריד פעמיים
                entry_id = entry.get("id") or entry.get("link") or audio_url
                if entry_id in history:
                    log(f"[{name}] כבר הורד בעבר, מדלג: {title}")
                    continue

                log(f"[{name}] מוריד: {title}")
                dl = requests.get(audio_url, timeout=600, headers=HEADERS, stream=True)
                if dl.status_code != 200:
                    log(f"[{name}] שגיאת הורדה {dl.status_code} ל: {title}")
                    continue

                tmp_path = Path(f"{name}_{title}.mp3")
                with open(tmp_path, "wb") as f:
                    for chunk in dl.iter_content(chunk_size=8192):
                        if chunk:
                            f.write(chunk)

                upload_to_drive(tmp_path, token, folder_id)
                history.add(entry_id)
                save_history(history)
                new_count += 1
                # מוחק מהמחשב של גיטהאב אחרי העלאה - לא שומר שם
                try:
                    tmp_path.unlink()
                except:
                    pass

        except Exception as e:
            log(f"[{name}] שגיאה: {e}")

    log(f"סיום. {new_count} פרקים חדשים עלו היום לתיקיית היום / פודקאסטים")

if __name__ == "__main__":
    main()
