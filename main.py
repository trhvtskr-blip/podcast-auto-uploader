import os
import json
import re
import requests
import feedparser
import subprocess
import zipfile
from datetime import datetime, timedelta

HISTORY = "downloaded.json"

# --- כל הפודקאסטים שלך ---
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

HEADERS = {
    "User-Agent": "Mozilla/5.0"
}

CHUNK_SECONDS = 255  # 4 דקות ורבע
OVERLAP_SECONDS = 1  # חפיפה של שנייה אחת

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

def find_folder(name, parent_id, token):
    q = f"name='{name}' and mimeType='application/vnd.google-apps.folder' and '{parent_id}' in parents and trashed=false"
    r = requests.get("https://www.googleapis.com/drive/v3/files", headers={"Authorization": f"Bearer {token}"}, params={"q": q, "fields": "files(id,name)"}, timeout=30)
    files = r.json().get("files", [])
    return files[0]["id"] if files else None

def create_folder(name, parent_id, token):
    r = requests.post("https://www.googleapis.com/drive/v3/files", headers={"Authorization": f"Bearer {token}"}, json={"name": name, "mimeType": "application/vnd.google-apps.folder", "parents": [parent_id]}, timeout=30)
    r.raise_for_status()
    return r.json()["id"]

def get_daily_podcasts_folder(token):
    root = os.getenv("DRIVE_FOLDER_ID", "").strip()
    today = (datetime.utcnow() + timedelta(hours=2)).strftime("%d-%m-%Y")
    daily_id = find_folder(today, root, token)
    if not daily_id:
        daily_id = create_folder(today, root, token)
    podcasts_id = find_folder("פודקאסטים", daily_id, token)
    if not podcasts_id:
        podcasts_id = create_folder("פודקאסטים", daily_id, token)
    return podcasts_id

def upload_to_drive(file_path, filename, token, folder_id, mime):
    metadata = {"name": filename, "parents": [folder_id]}
    files = {
        "metadata": ("metadata", json.dumps(metadata), "application/json"),
        "file": (filename, open(file_path, "rb"), mime),
    }
    headers = {"Authorization": f"Bearer {token}"}
    r = requests.post("https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart", headers=headers, files=files, timeout=600)
    r.raise_for_status()

def get_duration(path):
    try:
        res = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", path], capture_output=True, text=True, timeout=30)
        if res.returncode == 0 and res.stdout.strip():
            return float(res.stdout.strip())
    except:
        pass
    try:
        res = subprocess.run(["ffmpeg", "-i", path], capture_output=True, text=True, timeout=30)
        m = re.search(r"Duration: (\d+):(\d+):(\d+)", res.stderr)
        if m:
            h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3))
            return h * 3600 + mi * 60 + s
    except:
        pass
    return 0

def split_and_zip(full_path, base_name):
    duration = get_duration(full_path)
    print(f"חותך: {base_name} - אורך כולל {round(duration,1) if duration else 'לא ידוע'} שניות", flush=True)
    step = CHUNK_SECONDS - OVERLAP_SECONDS
    parts = []
    start = 0
    index = 1
    while True:
        if duration and start >= duration:
            break
        part_name = f"{base_name}_חלק{index:03d}.mp3"
        cmd = ["ffmpeg", "-y", "-ss", str(start), "-t", str(CHUNK_SECONDS), "-i", full_path, "-c", "copy", part_name]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if not os.path.exists(part_name) or os.path.getsize(part_name) == 0:
            print(f"לא הצליח לחתוך חלק {index}, עוצר", flush=True)
            break
        print(f"נחתך חלק {index}: מתחיל ב-{start} שניות", flush=True)
        parts.append(part_name)
        if duration and start + CHUNK_SECONDS >= duration:
            break
        start += step
        index += 1
        if index > 500:
            break
        if not duration and index > 1:
            break
    if not parts:
        return None
    zip_name = f"{base_name}.zip"
    with zipfile.ZipFile(zip_name, "w", zipfile.ZIP_DEFLATED) as z:
        for p in parts:
            z.write(p, arcname=os.path.basename(p))
    for p in parts:
        try:
            os.remove(p)
        except:
            pass
    try:
        os.remove(full_path)
    except:
        pass
    print(f"נוצר זיפ עם {len(parts)} חלקים: {zip_name}", flush=True)
    return zip_name

def main():
    history = load_history()
    token = get_access_token()
    folder_id = get_daily_podcasts_folder(token)
    new_count = 0
    for name, url in RSS_FEEDS.items():
        print(f"--- בודק: {name} ---", flush=True)
        try:
            r = requests.get(url, timeout=30, headers=HEADERS)
            print(f"[{name}] status={r.status_code}, bytes={len(r.content)}", flush=True)
            feed = feedparser.parse(r.content)
        except Exception as e:
            print(f"[RSS error] {name}: {e}", flush=True)
            continue
        for entry in feed.entries[:2]:
            title = entry.get("title", "פרק")
            if title in history:
                print(f"[{name}] כבר הורד בעבר, מדלג: {title}", flush=True)
                continue
            audio_url = ""
            if entry.get("enclosures"):
                audio_url = entry.enclosures[0].get("href", "")
            if not audio_url:
                audio_url = entry.get("link", "")
            print(f"[{name}] מוריד: {title}", flush=True)
            try:
                resp = requests.get(audio_url, timeout=60, stream=True, headers=HEADERS)
                resp.raise_for_status()
                base_name = f"{name}_{clean_name(title)}"
                full_path = f"{base_name}_מלא.mp3"
                with open(full_path, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=8192):
                        if chunk:
                            f.write(chunk)
                zip_path = split_and_zip(full_path, base_name)
                if not zip_path:
                    print(f"[RSS error] {name}: לא הצליח לחתוך", flush=True)
                    continue
                zip_filename = os.path.basename(zip_path)
                upload_to_drive(zip_path, zip_filename, token, folder_id, "application/zip")
                print(f"עלה לדרייב: {zip_filename}", flush=True)
                history.add(title)
                save_history(history)
                new_count += 1
                try:
                    os.remove(zip_path)
                except:
                    pass
            except Exception as e:
                print(f"[RSS error] {name}: {e}", flush=True)
    print(f"סיום. {new_count} פרקים חדשים עלו היום לתיקיית היום / פודקאסטים", flush=True)

if __name__ == "__main__":
    main()
