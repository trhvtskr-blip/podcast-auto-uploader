import os
import re
import subprocess
import requests
from bs4 import BeautifulSoup
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

PODCAST_URLS = {
    "Gadi_Taub": "https://podcasts.apple.com/il/podcast/%D7%92%D7%93%D7%99-%D7%98%D7%90%D7%95%D7%91-%D7%A9%D7%95%D7%9E%D7%A8-%D7%A1%D7%A3/id1826859303?l=he",
    "Al_HaMashmaut": "https://podcasts.apple.com/il/podcast/%D7%A2%D7%9C-%D7%94%D7%9E%D7%A9%D7%9E%D7%A2%D7%95%D7%AA-%D7%A2%D7%A8%D7%95%D7%A5-%D7%A4%D7%9C%D7%99%D7%A1%D7%95%D7%A4%D7%99-%D7%A4%D7%95%D7%9C%D7%99%D7%98%D7%99-%D7%91%D7%94%D7%A0%D7%97%D7%99%D7%99%D7%AA-%D7%AA%D7%9E%D7%99%D7%A8-%D7%93%D7%95%D7%A8%D7%98%D7%9C/id1733670137?l=he",
    "Tzemed_Reim": "https://podcasts.apple.com/il/podcast/%D7%A6%D7%9E%D7%93-%D7%A8%D7%A2%D7%99%D7%9D-%D7%99%D7%95%D7%AA%D7%9D-%D7%96%D7%9E%D7%A8%D7%99-%D7%95%D7%90%D7%99%D7%AA%D7%9E%D7%A8-%D7%A4%D7%9C%D7%99%D7%99%D7%A9%D7%9E%D7%9F/id6797520448?l=he"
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
