import os
import re
import json
import requests
import feedparser
from datetime import datetime

RSS_FEEDS = {
    "Nadav_Perry": "https://anchor.fm/s/10ea64dc0/podcast/rss",
    "Tzemed_Reim": "https://anchor.fm/s/11479e1e4/podcast/rss",
    "HaLiberal": "https://anchor.fm/s/1152a1cbc/podcast/rss",
    "Al_HaMashmaut": "https://feeds.buzzsprout.com/278171.rss",
    "Gadi_Taub": "https://feeds.captivate.fm/shomersaf/",
    "Ori_Melamed": "https://anchor.fm/s/f5b254a8/podcast/rss",
    "Hayda": "https://feeds.megaphone.fm/POLTD6860225458",
    "HaKoteret": "https://www.omnycontent.com/d/playlist/de0f04c1-f777-4661-b029-af6d01426cad/026b5414-4254-4038-9761-af7a00e8707e/30c4e768-7d14-4c98-bb13-af7a00e87095/podcast.rss",
}

TRACKS = "tracks"
HISTORY = "uploaded_history.txt"
HEADERS = {"User-Agent": "Mozilla/5.0"}

def clean_name(text):
    text = re.sub(r'[\\/:*?"<>|]', '', text)
    return text.strip()[:100]

def load_history():
    history = set()
    if os.path.exists(HISTORY):
        with open(HISTORY, encoding="utf-8") as f:
            for l in f:
                if l.strip():
                    history.add(l.strip())
    if os.path.exists("downloaded.json"):
        try:
            with open("downloaded.json", encoding="utf-8") as f:
                old = json.load(f)
                for t in old:
                    history.add(t)
        except:
            pass
    return history

def save_history(history):
    with open(HISTORY, "w", encoding="utf-8") as f:
        for t in sorted(history):
            f.write(t + "\n")

def get_drive_service():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    creds = Credentials(
        token=None,
        refresh_token=os.environ.get("GOOGLE_OAUTH_REFRESH_TOKEN"),
        client_id=os.environ.get("GOOGLE_OAUTH_CLIENT_ID"),
        client_secret=os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET"),
        token_uri="https://oauth2.googleapis.com/token",
        scopes=["https://www.googleapis.com/auth/drive"],
    )
    return build("drive", "v3", credentials=creds)

def get_hebrew_date_str():
    try:
        from convertdate import hebrew
        today = datetime.now()
        hy, hm, hd = hebrew.from_gregorian(today.year, today.month, today.day)
        months = {
            1: "ניסן", 2: "אייר", 3: "סיון", 4: "תמוז", 5: "אב", 6: "אלול",
            7: "תשרי", 8: "חשוון", 9: "כסלו", 10: "טבת", 11: "שבט", 12: "אדר",
            13: "אדר ב'"
        }
        letters = ["", "א'", "ב'", "ג'", "ד'", "ה'", "ו'", "ז'", "ח'", "ט'", "י'",
                   "י\"א", "י\"ב", "י\"ג", "י\"ד", "ט\"ו", "ט\"ז", "י\"ז", "י\"ח", "י\"ט", "כ'",
                   "כ\"א", "כ\"ב", "כ\"ג", "כ\"ד", "כ\"ה", "כ\"ו", "כ\"ז", "כ\"ח", "כ\"ט", "ל'"]
        day_str = letters[hd] if hd < len(letters) else str(hd)
        hebrew_date = f"{day_str} {months.get(hm, '')} תשפ\"ז"
        greg = today.strftime("%d.%m.%Y")
        return hebrew_date, greg
    except Exception as e:
        print(f"Hebrew date failed: {e}")
        return datetime.now().strftime("%d.%m.%Y"), datetime.now().strftime("%d.%m.%Y")

def main():
    os.makedirs(TRACKS, exist_ok=True)
    history = load_history()
    service = get_drive_service()
    drive_folder_id = os.environ.get("DRIVE_FOLDER_ID")
    new_files = []
    old_count = 0
    new_count = 0

    for name, url in RSS_FEEDS.items():
        print(f"=== בודק את {name} ===")
        try:
            r = requests.get(url, timeout=30, headers=HEADERS)
            feed = feedparser.parse(r.content)
        except Exception as e:
            print(f"[שגיאה] {name}: {e}")
            continue
        for entry in feed.entries[:2]:
            title = entry.get("title", "פרק")
            filename = f"{name} - {clean_name(title)}.mp3"
            if title in history:
                print(f"ישן - כבר הועלה, מדלג: {title}")
                old_count += 1
                continue
            print(f"חדש - מוריד עכשיו: {title}")
            new_count += 1
            audio_url = ""
            if entry.get("enclosures"):
                audio_url = entry.enclosures[0].get("href", "")
            if not audio_url:
                audio_url = entry.get("link", "")
            try:
                resp = requests.get(audio_url, timeout=60, stream=True, headers=HEADERS)
                resp.raise_for_status()
                path = os.path.join(TRACKS, filename)
                with open(path, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=8192):
                        if chunk:
                            f.write(chunk)
                new_files.append((filename, path))
                history.add(title)
                print(f"חדש - ירד בהצלחה: {filename}")
            except Exception as e:
                print(f"[שגיאה בהורדה] {name}: {e}")

    print(f"=== סיכום בדיקה: {new_count} חדשים, {old_count} ישנים ===")

    if not new_files:
        print("אין חדשים - לא מעלה כלום לדרייב")
        save_history(history)
        return

    from googleapiclient.http import MediaFileUpload
    try:
        res = service.files().list(q=f"'{drive_folder_id}' in parents and mimeType='application/vnd.google-apps.folder'", fields="files(name)").execute()
        count = len([f for f in res.get("files", []) if f["name"].startswith("העלאה")])
    except Exception:
        count = 0
    hebrew_date, greg = get_hebrew_date_str()
    folder_name = f"העלאה {count+1} - {hebrew_date} - {greg}"
    print(f"יוצר תיקייה חדשה בדרייב: {folder_name}")
    folder = service.files().create(body={"name": folder_name, "mimeType": "application/vnd.google-apps.folder", "parents": [drive_folder_id]}, fields="id").execute()
    folder_id = folder.get("id")

    for fname, fpath in new_files:
        print(f"מעלה לדרייב: {fname}")
        media = MediaFileUpload(fpath, mimetype="audio/mpeg", resumable=True)
        service.files().create(body={"name": fname, "parents": [folder_id]}, media_body=media, fields="id").execute()
        try:
            os.remove(fpath)
        except:
            pass

    save_history(history)
    print(f"סיום: {len(new_files)} חדשים הועלו ל-{folder_name}")

if __name__ == "__main__":
    main()
