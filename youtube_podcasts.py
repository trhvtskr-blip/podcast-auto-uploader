import os
import re
import zipfile
import smtplib
import subprocess
import json
from email.message import EmailMessage

OUTPUT_DIR = "podcasts"
DOWNLOADED_FILE = os.path.join(OUTPUT_DIR, "downloaded_youtube.txt")
CHUNK_SECONDS = 255
OVERLAP_SECONDS = 1
BATCH_SIZE = 5

YOUTUBE_FEEDS = {}

def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/*?:"<>|]', "_", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:100] or "episode"

def load_downloaded(path=DOWNLOADED_FILE) -> set:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    if not os.path.exists(path):
        return set()
    with open(path, "r", encoding="utf-8") as f:
        return {line.strip() for line in f if line.strip()}

def save_downloaded(episode_id: str, path=DOWNLOADED_FILE) -> None:
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"{episode_id}\n")

def get_audio_duration(file_path: str) -> float:
    cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", file_path]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0:
        return 0.0
    try:
        return float(res.stdout.strip())
    except ValueError:
        return 0.0

def split_audio(input_file: str, chunks_folder: str, podcast_name: str, episode_title: str) -> list:
    os.makedirs(chunks_folder, exist_ok=True)
    duration = get_audio_duration(input_file)
    if duration <= 0:
        return []
    step = max(1, CHUNK_SECONDS - OVERLAP_SECONDS)
    chunks = []
    start = 0.0
    part_num = 1
    safe_pod = sanitize_filename(podcast_name)
    safe_ep = sanitize_filename(episode_title)
    while start < duration:
        out_path = os.path.join(chunks_folder, f"{safe_pod} - {safe_ep} - part_{part_num:02d}.mp3")
        cmd = ["ffmpeg", "-y", "-ss", f"{start:.2f}", "-t", f"{CHUNK_SECONDS:.2f}", "-i", input_file, "-c:a", "libmp3lame", "-b:a", "128k", out_path]
        res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if res.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 0:
            chunks.append(out_path)
        start += step
        part_num += 1
    return chunks

def send_chunk_batch_as_zip(podcast_name: str, episode_title: str, batch_files: list, batch_idx: int, total_batches: int) -> bool:
    smtp_server = os.environ.get("SMTP_SERVER", "smtp.gmail.com")
    smtp_port = int(os.environ.get("SMTP_PORT", "587"))
    email_user = os.environ.get("EMAIL_USER")
    email_pass = os.environ.get("EMAIL_PASS")
    email_to = os.environ.get("EMAIL_TO") or email_user
    if not email_user or not email_pass or not email_to:
        print("Missing email credentials")
        return False
    safe_pod = sanitize_filename(podcast_name)
    safe_ep = sanitize_filename(episode_title)
    zip_path = os.path.join(OUTPUT_DIR, f"{safe_pod} - {safe_ep} - batch_{batch_idx}_of_{total_batches}.zip")
    try:
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for fpath in batch_files:
                zf.write(fpath, arcname=os.path.basename(fpath))
        msg = EmailMessage()
        msg["Subject"] = f"[{podcast_name}] {episode_title} (Part {batch_idx}/{total_batches})"
        msg["From"] = email_user
        msg["To"] = email_to
        msg.set_content(f"Podcast: {podcast_name}\nEpisode: {episode_title}\nBatch: {batch_idx} of {total_batches}")
        with open(zip_path, "rb") as f:
            msg.add_attachment(f.read(), maintype="application", subtype="zip", filename=os.path.basename(zip_path))
        with smtplib.SMTP(smtp_server, smtp_port) as server:
            server.starttls()
            server.login(email_user, email_pass)
            server.send_message(msg)
        print(f"Sent batch {batch_idx}/{total_batches} for {podcast_name} - {episode_title}")
        return True
    except Exception as e:
        print(f"Failed sending batch {batch_idx}/{total_batches}: {e}")
        return False
    finally:
        if os.path.exists(zip_path):
            try:
                os.remove(zip_path)
            except OSError:
                pass

def cleanup_temp_files(audio_file: str, chunks: list, chunks_folder: str) -> None:
    for p in chunks:
        if os.path.exists(p):
            try:
                os.remove(p)
            except OSError:
                pass
    if os.path.exists(chunks_folder):
        try:
            os.rmdir(chunks_folder)
        except OSError:
            pass
    if audio_file and os.path.exists(audio_file):
        try:
            os.remove(audio_file)
        except OSError:
            pass

def process_youtube_feeds():
    if not YOUTUBE_FEEDS:
        print("No YouTube feeds configured. Skipping YouTube step.")
        return
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    downloaded = load_downloaded(DOWNLOADED_FILE)
    for podcast_name, yt_url in YOUTUBE_FEEDS.items():
        print(f"--- Fetching YouTube playlist for: {podcast_name} ---")
        try:
            cmd = ["yt-dlp", "--flat-playlist", "--playlist-reverse", "--playlist-end", "2", "-J", yt_url]
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60)
            if res.returncode != 0:
                print(f"[YouTube skipped/blocked] {podcast_name}: {res.stderr.strip()[:500]}")
                continue
            data = json.loads(res.stdout)
            entries = data.get("entries") or []
            for entry in entries[:2]:
                video_id = entry.get("id")
                if not video_id:
                    continue
                episode_id = f"yt:{video_id}"
                episode_title = entry.get("title") or f"YouTube_{video_id}"
                if episode_id in downloaded:
                    print(f"Already downloaded: {episode_title}")
                    continue
                print(f"Found new YouTube episode: {episode_title}")
                safe_title = sanitize_filename(episode_title)
                base_out = os.path.join(OUTPUT_DIR, f"{podcast_name} - {safe_title}")
                expected_mp3 = f"{base_out}.mp3"
                watch_url = entry.get("url") or f"https://www.youtube.com/watch?v={video_id}"
                chunks_folder = os.path.join(OUTPUT_DIR, safe_title)
                chunks = []
                try:
                    dl_cmd = ["yt-dlp", "-x", "--audio-format", "mp3", "--audio-quality", "128K", "-o", f"{base_out}.%(ext)s", watch_url]
                    dl_res = subprocess.run(dl_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=240)
                    if dl_res.returncode != 0 or not os.path.exists(expected_mp3):
                        print(f"[YouTube download failed] {episode_title}: {dl_res.stderr.strip()[:500]}")
                        continue
                    chunks = split_audio(expected_mp3, chunks_folder, podcast_name, episode_title)
                    if chunks:
                        batches = [chunks[i:i + BATCH_SIZE] for i in range(0, len(chunks), BATCH_SIZE)]
                        total_batches = len(batches)
                        success_all = True
                        for idx, batch in enumerate(batches, start=1):
                            sent = send_chunk_batch_as_zip(podcast_name, episode_title, batch, idx, total_batches)
                            if not sent:
                                success_all = False
                        if success_all:
                            save_downloaded(episode_id, DOWNLOADED_FILE)
                            downloaded.add(episode_id)
                            print(f"Successfully processed YouTube: {episode_title}")
                finally:
                    cleanup_temp_files(expected_mp3, chunks, chunks_folder)
        except Exception as e:
            print(f"[YouTube error isolated] {podcast_name}: {e}")

if __name__ == "__main__":
    process_youtube_feeds()
