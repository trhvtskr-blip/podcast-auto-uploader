import os
import re
import subprocess
import requests
import smtplib
import zipfile
from email.message import EmailMessage
import xml.etree.ElementTree as ET

RSS_FEEDS = {
    "Gadi_Taub": "https://feeds.captivate.fm/shomersaf/",
    "Al_HaMashmaut": "https://rss.buzzsprout.com/278171.rss",
    "Tzemed_Reim": "https://anchor.fm/s/11479e1e4/podcast/rss",
    "Nadav_Perry": "https://anchor.fm/s/10ea64dc0/podcast/rss",
    "HaLiberal_Rafael": "https://anchor.fm/s/1152a1cbc/podcast/rss",
}

OUTPUT_DIR = "podcasts"
ARCHIVE_FILE = os.path.join(OUTPUT_DIR, "downloaded.txt")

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

def send_chunk_batch_as_zip(podcast_name, episode_title, batch_chunks, batch_num, total_batches):
    email_user = os.environ.get("EMAIL_USER")
    email_pass = os.environ.get("EMAIL_PASS")

    if not email_user or not email_pass:
        print("Error: EMAIL_USER or EMAIL_PASS environment variables are missing!")
        return False

    safe_podcast = sanitize_filename(podcast_name)
    safe_episode = sanitize_filename(episode_title)
    zip_filename = f"{safe_podcast} - {safe_episode} - batch_{batch_num}_of_{total_batches}.zip"
    zip_path = os.path.join(OUTPUT_DIR, zip_filename)

    # יצירת קובץ ה-ZIP עם בדיקת תקינות שהקובץ אינו ריק
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
        for chunk_path, chunk_name in batch_chunks:
            if os.path.exists(chunk_path) and os.path.getsize(chunk_path) > 0:
                zipf.write(chunk_path, arcname=chunk_name)
            else:
                print(f"Warning: Chunk file is missing or empty: {chunk_path}")

    msg = EmailMessage()
    msg["Subject"] = f"[{podcast_name}] {episode_title} - קבוצה {batch_num} מתוך {total_batches} (ZIP)"
    msg["From"] = email_user
    msg["To"] = email_user
    msg.set_content(f"הפרק '{episode_title}' מתוך הפודקאסט {podcast_name}\nמצורף קובץ ZIP המרכז את קבוצה {batch_num} מתוך {total_batches}.")

    with open(zip_path, "rb") as f:
        file_data = f.read()

    msg.add_attachment(
        file_data,
        maintype="application",
        subtype="zip",
        filename=zip_filename
    )

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
            smtp.login(email_user, email_pass)
            smtp.send_message(msg)
        print(f"Successfully sent ZIP batch {batch_num}/{total_batches} for {episode_title}")
        
        # ניקוי קובץ ה-ZIP המקומי לאחר השליחה
        if os.path.exists(zip_path):
            os.remove(zip_path)
        return True
    except Exception as e:
        print(f"Failed to send email for ZIP batch {batch_num}: {e}")
        if os.path.exists(zip_path):
            os.remove(zip_path)
        return False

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

def split_audio(file_path, output_folder, podcast_name, episode_title):
    duration = get_audio_duration(file_path)
    if duration <= 0:
        return []

    chunk_duration = 255  # 4 דקות ורבע (255 שניות)
    overlap = 1           # שנייה חפיפה
    step = chunk_duration - overlap  
    
    start = 0
    part_num = 1
    chunk_files = []

    os.makedirs(output_folder, exist_ok=True)

    while start < duration:
        safe_podcast = sanitize_filename(podcast_name)
        safe_episode = sanitize_filename(episode_title)
        output_filename = f"{safe_podcast} - {safe_episode} - part_{part_num:03d}.mp3"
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

            items = channel.findall('item')[:2]
            if not items:
                continue

            for item in items:
                title_elem = item.find('title')
                episode_title = title_elem.text if title_elem is not None else "Latest Episode"
                
                guid_elem = item.find('guid')
                episode_id = guid_elem.text if guid_elem is not None else episode_title

                enclosure = item.find('enclosure')
                if enclosure is None or 'url' not in enclosure.attrib:
                    print(f"No audio enclosure found for episode: {episode_title}")
                    continue

                audio_url = enclosure.attrib['url']

                if episode_id in downloaded:
                    print(f"Already downloaded: {episode_title}")
                    continue

                print(f"Found new episode: {episode_title}")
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
                print(f"Splitting audio into chunks (4.25 mins each)...")
                chunks = split_audio(local_filepath, chunks_folder, podcast_name, episode_title)

                if chunks:
                    print(f"Packing chunks into ZIP batches of 5 and sending via email...")
                    batch_size = 5
                    batches = [chunks[i:i + batch_size] for i in range(0, len(chunks), batch_size)]
                    total_batches = len(batches)
                    success_all = True
                    
                    for idx, batch in enumerate(batches, start=1):
                        sent = send_chunk_batch_as_zip(podcast_name, episode_title, batch, idx, total_batches)
                        if not sent:
                            success_all = False

                    if success_all:
                        save_downloaded(episode_id)
                        print(f"Successfully processed and sent all ZIP batches for: {episode_title}")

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
