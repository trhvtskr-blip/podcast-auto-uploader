import os
import re
import json
import requests
import feedparser
from datetime import datetime

# ===== רשימת שרתים חדשה - פיפד =====
PIPED_INSTANCES = [
    "https://api.piped.private.coffee",
    "https://pipedapi.wireway.ch",
    "https://pipedapi.nosebs.ru",
    "https://pipedapi.leptons.xyz",
    "https://pipedapi.kavin.rocks",
    "https://pipedapi-libre.kavin.rocks",
]

CHANNELS = [
    {"name": "עמית סגל", "rss": "https://www.youtube.com/feeds/videos.xml?channel_id=UCodPVg2MpjNdCKd6Zrv78Jg"},
    {"name": "לאומנות", "rss": "https://www.youtube.com/feeds/videos.xml?channel_id=UCHIFpmAnJMX57gU2X1usZ_A"},
    {"name": "עודד הרוש", "rss": "https://www.youtube.com/feeds/videos.xml?playlist_id=PLTZug04_T3wP0q3oCTU8FmRvXAEgzQMq_"},
    {"name": "הקברניט", "rss": "https://www.youtube.com/feeds/videos.xml?playlist_id=PLcv3NFnLaZVasCHfk6TUJ57_RM_BnlPHB"},
]

HISTORY_FILE = "youtube_history.txt"
DOWNLOAD_DIR = "downloads"
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

# ===== עוגיות =====
def get_cookies_file():
    cookies = os.environ.get("YOUTUBE_COOKIES", "")
    if cookies and "youtube" in cookies.lower():
        with open("cookies_tmp.txt", "w", encoding="utf-8") as f:
            f.write(cookies)
        print("Cookies loaded")
        return "cookies_tmp.txt"
    print("No cookies found")
    return None

# ===== היסטוריה =====
def load_history():
    if os.path.exists(HISTORY_FILE):
        with open(HISTORY_FILE, encoding="utf-8") as f:
            return set([l.strip() for l in f if l.strip()])
    return set()

def save_history(history):
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        for vid in sorted(history):
            f.write(vid + "\n")

def clean_name(name):
    return re.sub(r'[\\/:*?"<>|]', '', name).strip()[:100]

def get_video_id(entry):
    link = entry.get("link", "")
    m = re.search(r'v=([A-Za-z0-9_-]{11})', link)
    if m:
        return m.group(1)
    yt_id = entry.get("yt_videoid", "")
    return yt_id

# ===== הורדה דרך פיפד - בלי עוגיות =====
def download_via_piped(video_id, out_path):
    for instance in PIPED_INSTANCES:
        try:
            print(f"Trying Piped {instance} for {video_id}")
            r = requests.get(f"{instance}/streams/{video_id}", timeout=20)
            if r.status_code != 200:
                print(f"Piped {instance} failed: HTTP {r.status_code}")
                continue
            data = r.json()
            audios = data.get("audioStreams", [])
            if not audios:
                print(f"Piped {instance} no audio")
                continue
            # הכי איכותי קודם
            audios = sorted(audios, key=lambda x: x.get("bitrate", 0), reverse=True)
            audio_url = audios[0].get("url")
            if not audio_url:
                continue
            print(f"Downloading audio from Piped {instance}")
            resp = requests.get(audio_url, timeout=120, stream=True)
            if resp.status_code != 200:
                continue
            with open(out_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
            if os.path.exists(out_path) and os.path.getsize(out_path) > 10000:
                print(f"Piped success {instance}")
                return True
        except Exception as e:
            print(f"Piped {instance} failed: {e}")
            continue
    return False

# ===== הורדה דרך yt-dlp - עם עוגיות =====
def download_via_ytdlp(video_id, out_path, cookies_file):
    try:
        import yt_dlp
    except Exception as e:
        print(f"yt-dlp import failed: {e}")
        return False

    url = f"https://www.youtube.com/watch?v={video_id}"
    clients = ["web", "tv", "ios", "android"]
    for client in clients:
        try:
            print(f"Trying yt-dlp client {client} for {url}")
            opts = {
                "format": "bestaudio/best",
                "outtmpl": out_path.replace(".mp3", ""),
                "quiet": False,
                "noplaylist": True,
                "impersonate": client,
                "postprocessors": [{
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                }],
            }
            if cookies_file:
                opts["cookiefile"] = cookies_file
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([url])
            # yt-dlp יוצר קובץ mp3
            if os.path.exists(out_path) and os.path.getsize(out_path) > 10000:
                return True
            # לפעמים השם שונה קצת
            for f in os.listdir(DOWNLOAD_DIR):
                if f.startswith(os.path.basename(out_path).replace(".mp3", "")) and f.endswith(".mp3"):
                    os.rename(os.path.join(DOWNLOAD_DIR, f), out_path)
                    return True
        except Exception as e:
            print(f"yt-dlp {client} failed: {e}")
            continue
    return False

# ===== גוגל דרייב =====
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
        # אותיות לגימטריה פשוטה ליום
        letters = ["", "א'", "ב'", "ג'", "ד'", "ה'", "ו'", "ז'", "ח'", "ט'", "י'",
                   "י\"א", "י\"ב", "י\"ג", "י\"ד", "ט\"ו", "ט\"ז", "י\"ז", "י\"ח", "י\"ט", "כ'",
                   "כ\"א", "כ\"ב", "כ\"ג", "כ\"ד", "כ\"ה", "כ\"ו", "כ\"ז", "כ\"ח", "כ\"ט", "ל'"]
        day_str = letters[hd] if hd < len(letters) else str(hd)
        year_str = f"תשפ\"{chr(1488 + (hy % 100 // 10))}{chr(1488 + (hy % 10))}" if False else str(hy)
        # תאריך עברי מלא פשוט
        hebrew_date = f"{day_str} {months.get(hm, '')} תשפ\"ז"
        greg = today.strftime("%d.%m.%Y")
        return hebrew_date, greg
    except Exception as e:
        print(f"Hebrew date failed: {e}")
        return datetime.now().strftime("%d.%m.%Y"), datetime.now().strftime("%d.%m.%Y")

def main():
    cookies_file = get_cookies_file()
    history = load_history()
    drive_folder_id = os.environ.get("DRIVE_FOLDER_ID")
    service = get_drive_service()

    new_files = []  # רשימה של (שם קובץ, נתיב מקומי, שם ערוץ)

    for ch in CHANNELS:
        print(f"Fetching RSS for {ch['name']}: {ch['rss']}")
        try:
            feed = feedparser.parse(ch["rss"])
        except Exception as e:
            print(f"RSS failed for {ch['name']}: {e}")
            continue
        entries = feed.entries[:2]
        print(f"Found {len(entries)} latest for {ch['name']}")
        for entry in entries:
            video_id = get_video_id(entry)
            title = entry.get("title", video_id)
            if not video_id:
                continue
            if video_id in history:
                print(f"Already in history, skip: {title}")
                continue
            print(f"Downloading: {title}")
            safe = clean_name(f"{ch['name']} - {title}")
            out_path = os.path.join(DOWNLOAD_DIR, safe + ".mp3")

            ok = download_via_piped(video_id, out_path)
            if not ok:
                print("Piped failed, trying yt-dlp fallback")
                ok = download_via_ytdlp(video_id, out_path, cookies_file)

            if ok:
                print(f"Downloaded OK: {title}")
                new_files.append((safe + ".mp3", out_path, ch["name"]))
                history.add(video_id)
            else:
                print(f"Failed to download {title}")

    if not new_files:
        print("No new files to upload")
        save_history(history)
        return

    # יצירת תיקיית העלאה עם תאריך עברי
    from googleapiclient.http import MediaFileUpload
    # מספר העלאה - סופרים כמה תיקיות העלאה כבר יש
    try:
        res = service.files().list(q=f"'{drive_folder_id}' in parents and mimeType='application/vnd.google-apps.folder'", fields="files(name)").execute()
        count = len([f for f in res.get("files", []) if f["name"].startswith("העלאה")])
    except Exception:
        count = 0
    hebrew_date, greg = get_hebrew_date_str()
    folder_name = f"העלאה {count+1} - {hebrew_date} - {greg}"
    print(f"Creating folder: {folder_name}")
    folder = service.files().create(body={"name": folder_name, "mimeType": "application/vnd.google-apps.folder", "parents": [drive_folder_id]}, fields="id").execute()
    folder_id = folder.get("id")

    for fname, fpath, ch_name in new_files:
        print(f"Uploading {fname}")
        media = MediaFileUpload(fpath, mimetype="audio/mpeg", resumable=True)
        service.files().create(body={"name": fname, "parents": [folder_id]}, media_body=media, fields="id").execute()
        try:
            os.remove(fpath)
        except:
            pass

    save_history(history)
    print(f"Done, uploaded {len(new_files)} files to {folder_name}")

if __name__ == "__main__":
    main()
