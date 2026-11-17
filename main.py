import os
import re
import subprocess
import feedparser
import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

# כתובות ה-RSS
RSS_FEEDS = {
    "Gadi_Taub": "https://pca.st/podcast/ed4e7b60-7858-0138-edeb-0acc26574db2", # גדי טאוב - שומר סף
}

OUTPUT_DIR = "podcasts"
ARCHIVE_FILE = os.path.join(OUTPUT_DIR, "downloaded.txt")
MAX_EPISODES = 1  # פרק אחרון לדוגמה (אפשר לשנות לפי הצורך)

# מזהה התיקייה הראשית בגוגל דרייב
MAIN_FOLDER_ID = "1QKDU3sa7GJtgKmKLxT0cUgl243EQTeEW"

def sanitize_filename(name):
    return re.sub(r'[\\/*?:"<>|]', "", name).strip()

def load_downloaded():
    if not os.path.exists(ARCHIVE_FILE):
        return set()
    with open(ARCHIVE_FILE, "r", encoding="utf-8") as f:
        return set(line.strip() for line in f if line.strip())

def save_downloaded(episode_id):
    with open(ARCHIVE_FILE, "a", encoding="utf-8") as f:
        f.write(episode_id + "\n")

def get_drive_service():
    client_id = os.environ.get("GDRIVE_CLIENT_ID")
    client_secret = os.environ.get("GDRIVE_CLIENT_SECRET")
    refresh_token = os.environ.get("GDRIVE_REFRESH_TOKEN")

    creds = Credentials(
        None,
        refresh_token=refresh_token,
        client_id=client_id,
        client_secret=client_secret,
        token_uri="https://oauth2.googleapis.com/token",
    )
    return build('drive', 'v3', credentials=creds)

def create_drive_folder(service, folder_name, parent_id):
    """יוצר תיקייה חדשה בגוגל דרייב ומחזיר את ה-ID שלה"""
    file_metadata = {
        'name': folder_name,
        'mimeType': 'application/vnd.google-apps.folder',
        'parents': [parent_id]
    }
    folder = service.files().create(body=file_metadata, fields='id').execute()
    return folder.get('id')

def upload_file_to_drive(service, file_path, filename, parent_folder_id):
    """מעלה קובץ בודד לתיקייה ספציפית בדרייב"""
    file_metadata = {
        'name': filename,
        'parents': [parent_folder_id]
    }
    media = MediaFileUpload(file_path, resumable=True)
    file = service.files().create(body=file_metadata, media_body=media, fields='id').execute()
    print(f"Uploaded chunk: {filename} (ID: {file.get('id')})")

def get_audio_duration(file_path):
    """מחזיר את אורך קובץ האודיו בשניות באמצעות ffprobe"""
    cmd = [
        "ffprobe", "-v", "error", "-show_entries",
        "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", file_path
    ]
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        return float(result.stdout.strip())
    except ValueError:
        return 0.0

def split_audio(file_path, output_folder):
    """חיתוך האודיו לרצועות של 5 דקות (300 שניות) עם חפיפה של שנייה אחת"""
    duration = get_audio_duration(file_path)
    if duration <= 0:
        print("Error getting audio duration.")
        return []

    chunk_duration = 300  # 5 דקות
    overlap = 1           # חפיפה של שנייה אחת
    step = chunk_duration - overlap  # 299 שניות התקדמות לכל חלק
    
    start = 0
    part_num = 1
    chunk_files = []

    os.makedirs(output_folder, exist_ok=True)

    while start < duration:
        output_filename = f"part_{part_num:03d}.mp3"
        output_path = os.path.join(output_folder, output_filename)
        
        # פקודת ffmpeg לחיתוך מדויק
        cmd = [
            "ffmpeg", "-y", "-ss", str(start), "-i", file_path,
            "-t", str(chunk_duration), "-acodec", "libmp3lame", "-b:a", "128k", output_path
        ]
        
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        
        if os.path.exists(output_path) and os.path.getsize(output_path) > 0:
            chunk_files.append((output_path, output_filename))
            print(f"Created chunk {part_num} (start: {start}s)")
        
        start += step
        part_num += 1

    return chunk_files

def process_podcasts():
    if not os.path.exists(OUTPUT_DIR):
        os.makedirs(OUTPUT_DIR)

    downloaded = load_downloaded()
    service = get_drive_service()

    for podcast_name, feed_url in RSS_FEEDS.items():
        print(f"Checking feed: {podcast_name}")
        feed = feedparser.parse(feed_url)

        if not feed.entries:
            print(f"No episodes found for {podcast_name}.")
            continue

        for entry in feed.entries[:MAX_EPISODES]:
            episode_id = entry.get("id") or entry.get("link") or entry.title
            if episode_id in downloaded:
                print(f"Already processed: {entry.title}")
                continue

            audio_url = None
            for link in entry.get("links", []):
                if "audio" in link.get("type", "") or link.get("href", "").endswith(".mp3"):
                    audio_url = link.get("href")
                    break

            if not audio_url:
                print(f"No audio URL found for: {entry.title}")
                continue

            safe_title = sanitize_filename(entry.title)
            original_filename = f"{podcast_name} - {safe_title}.mp3"
            local_filepath = os.path.join(OUTPUT_DIR, original_filename)

            print(f"Downloading: {original_filename}...")
            try:
                response = requests.get(audio_url, stream=True, timeout=60)
                response.raise_for_status()
                with open(local_filepath, "wb") as f:
                    for chunk in response.iter_content(chunk_size=8192):
                        f.write(chunk)
                print("Download completed.")

                # חיתוך הקובץ לרצועות
                print("Splitting audio into 5-minute chunks with 1s overlap...")
                chunks_folder = os.path.join(OUTPUT_DIR, safe_title)
                chunks = split_audio(local_filepath, chunks_folder)

                if chunks:
                    # יצירת תיקייה חדשה בדרייב עבור הפרק עם השם המקורי
                    print(f"Creating folder in Google Drive: {original_filename}")
                    episode_folder_id = create_drive_folder(service, original_filename, MAIN_FOLDER_ID)

                    # העלאת כל הרצועות לתיקייה הייעודית בדרייב
                    for chunk_path, chunk_name in chunks:
                        upload_file_to_drive(service, chunk_path, chunk_name, episode_folder_id)

                    save_downloaded(episode_id)
                    print(f"Successfully processed and uploaded: {entry.title}")

                # ניקוי קבצים מקומיים מהשרת
                if os.path.exists(local_filepath):
                    os.remove(local_filepath)
                for chunk_path, _ in chunks:
                    if os.path.exists(chunk_path):
                        os.remove(chunk_path)
                if os.path.exists(chunks_folder):
                    os.rmdir(chunks_folder)

            except Exception as e:
                print(f"Failed to process {entry.title}: {e}")

if __name__ == "__main__":
    print("Starting automated podcast pipeline (Download -> Split -> Upload)...")
    process_podcasts()
