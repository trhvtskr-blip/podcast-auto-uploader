import os
import re
import subprocess
import requests
import xml.etree.ElementTree as ET
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

RSS_FEEDS = {
    "Gadi_Taub": "https://feeds.captivate.fm/shomersaf/",
    "Al_HaMashmaut": "https://rss.buzzsprout.com/278171.rss",
    "Tzemed_Reim": "https://anchor.fm/s/11479e1e4/podcast/rss",
}

OUTPUT_DIR = "podcasts"
ARCHIVE_FILE = os.path.join(OUTPUT_DIR, "downloaded.txt")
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

    chunk_duration = 300  # 5 דקות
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
        print(f"--- Fetching RSS for: {podcast_name} ---")
        try:
            headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
            response = requests.get(feed_url, headers=headers, timeout=30)
            response.raise_for_status()
            
            root = ET.fromstring(response.content)
            channel = root.find('channel')
            if channel is None:
                continue

            item = channel.find('item')
            if item is None:
                continue

            title_elem = item.find('title')
            episode_title = title_elem.text if title_elem is not None else "Latest Episode"
            
            guid_elem = item.find('guid')
            episode_id = guid_elem.text if guid_elem is not None else episode_title

            enclosure = item.find('enclosure')
            if enclosure is None or 'url' not in enclosure.attrib:
                print(f"No audio enclosure found for {podcast_name}")
                continue

            audio_url = enclosure.attrib['url']

            if episode_id in downloaded:
                print(f"Already downloaded: {episode_title}")
                continue

            print(f"Found episode: {episode_title}")
            print(f"Audio URL: {audio_url}")

            safe_title = sanitize_filename(episode_title)
            original_filename = f"{podcast_name} - {safe_title}.mp3"
            local_filepath = os.path.join(OUTPUT_DIR, original_filename)

            print(f"Downloading audio...")
            res = requests.get(audio_url, headers=headers, stream=True, timeout=120)
            res.raise_for_status()
            with open(local_filepath, "wb") as f:
                for chunk in res.iter_content(chunk_size=8192):
                    f.write(chunk)

            chunks_folder = os.path.join(OUTPUT_DIR, safe_title)
            print(f"Splitting audio into chunks...")
            chunks = split_audio(local_filepath, chunks_folder)

            if chunks:
                print(f"Uploading to Google Drive...")
                folder_id = create_drive_folder(service, original_filename, MAIN_FOLDER_ID)
                for chunk_path, chunk_name in chunks:
                    upload_file_to_drive(service, chunk_path, chunk_name, folder_id)

                save_downloaded(episode_id)
                print(f"Successfully processed and uploaded: {episode_title}")

            if os.path.exists(local_filepath):
                os.remove(local_filepath)
            for cp, _ in chunks:
                if os.path.exists(cp):
                    os.remove(cp)
            if os.path.exists(chunks_folder):
                os.rmdir(chunks_folder)

        except Exception as e:
            print(f"Error processing {podcast_name}: {e}")

if __name__ == "__main__":
    process_podcasts()
