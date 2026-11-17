import os
import re
import subprocess
import feedparser
import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

RSS_FEEDS = {
    "Gadi_Taub": "https://anchor.fm/s/fce9184c/podcast/rss",
    "Al_HaMashmaut": "https://anchor.fm/s/f1947cb8/podcast/rss",
    "Tzemed_Reim": "https://anchor.fm/s/fba1df70/podcast/rss",
}

OUTPUT_DIR = "podcasts"
ARCHIVE_FILE = os.path.join(OUTPUT_DIR, "downloaded.txt")
MAX_EPISODES = 1
MAIN_FOLDER_ID = "1QKDU3sa7GJtgKmKLxT0cUgl243EQTeEW"

def sanitize_filename(name):
    return re.sub(r'[\\/*?:"<>|]', "", name).strip()

def load_downloaded():
    if not os.path.exists(ARCHIVE_FILE):
        return set()
    with open(ARCHIVE_FILE, "r", encoding="utf-8") as f:
        return set(line.strip() for line in f if line.strip())

def save_downloaded(episode_id):
    os.makedirs(OUTPUT_DIR, exist_ok=True)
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
    file_metadata = {
        'name': folder_name,
        'mimeType': 'application/vnd.google-apps.folder',
        'parents': [parent_id]
    }
    folder = service.files().create(body=file_metadata, fields='id').execute()
    return folder.get('id')

def upload_file_to_drive(service, file_path, filename, parent_folder_id):
    file_metadata = {
        'name': filename,
        'parents': [parent_folder_id]
    }
    media = MediaFileUpload(file_path, resumable=True)
    file = service.files().create(body=file_metadata, media_body=media, fields='id').execute()
    print(f"Uploaded chunk: {filename}")

def get_audio_duration(file_path):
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
    duration = get_audio_duration(file_path)
    if duration <= 0:
        return []

    chunk_duration = 300  
    overlap = 1           
    step = chunk_duration - overlap  
    
    start = 0
    part_num = 1
    chunk_files = []

    os.makedirs(output_folder, exist_ok=True)

    while start < duration:
        output_filename = f"part_{part_num:03d}.mp3"
        output_path = os.path.join(output_folder, output_filename)
        
        cmd = [
            "ffmpeg", "-y", "-ss", str(start), "-i", file_path,
            "-t", str(chunk_duration), "-acodec", "libmp3lame", "-b:a", "128k", output_path
        ]
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        
        if os.path.exists(output_path) and os.path.getsize(output_path) > 0:
            chunk_files.append((output_path, output_filename))
        
        start += step
        part_num += 1

    return chunk_files

def process_podcasts():
    if not os.path.exists(OUTPUT_DIR):
        os.makedirs(OUTPUT_DIR)

    downloaded = load_downloaded()
    service = get_drive_service()

    for podcast_name, feed_url in RSS_FEEDS.items():
        print(f"--- Checking feed: {podcast_name} ---")
        feed = feedparser.parse(feed_url)

        if not feed.entries:
            print(f"No entries found for {podcast_name}")
            continue

        for entry in feed.entries[:MAX_EPISODES]:
            print(f"Found episode: {entry.title}")
            episode_id = entry.get("id") or entry.get("link") or entry.title
            
            if episode_id in downloaded:
                print(f"Skipping already downloaded: {entry.title}")
                continue

            audio_url = None
            
            # בדיקה רחבה יותר למציאת קובץ אודיו בפיד
            if 'enclosures' in entry and entry.enclosures:
                for enc in entry.enclosures:
                    if 'audio' in enc.get('type', '') or enc.get('href', '').endswith('.mp3'):
                        audio_url = enc.get('href')
                        break
            
            if not audio_url and 'links' in entry:
                for link in entry.get("links", []):
                    if "audio" in link.get("type", "") or link.get("href", "").endswith(".mp3") or "m4a" in link.get("href", ""):
                        audio_url = link.get("href")
                        break

            if not audio_url:
                print(f"Could not find audio URL for: {entry.title}")
                continue

            print(f"Audio URL found: {audio_url}")
            safe_title = sanitize_filename(entry.title)
            original_filename = f"{podcast_name} - {safe_title}.mp3"
            local_filepath = os.path.join(OUTPUT_DIR, original_filename)

            try:
                print(f"Downloading {original_filename}...")
                response = requests.get(audio_url, stream=True, timeout=120)
                response.raise_for_status()
                with open(local_filepath, "wb") as f:
                    for chunk in response.iter_content(chunk_size=8192):
                        f.write(chunk)

                chunks_folder = os.path.join(OUTPUT_DIR, safe_title)
                print(f"Splitting audio into chunks...")
                chunks = split_audio(local_filepath, chunks_folder)

                if chunks:
                    print(f"Creating Drive folder: {original_filename}")
                    episode_folder_id = create_drive_folder(service, original_filename, MAIN_FOLDER_ID)
                    for chunk_path, chunk_name in chunks:
                        upload_file_to_drive(service, chunk_path, chunk_name, episode_folder_id)

                    save_downloaded(episode_id)
                    print(f"Successfully processed and uploaded: {entry.title}")

                if os.path.exists(local_filepath):
                    os.remove(local_filepath)
                for chunk_path, _ in chunks:
                    if os.path.exists(chunk_path):
                        os.remove(chunk_path)
                if os.path.exists(chunks_folder):
                    os.rmdir(chunks_folder)

            except Exception as e:
                print(f"Error processing {entry.title}: {e}")

if __name__ == "__main__":
    process_podcasts()
