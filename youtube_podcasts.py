import os
import json
import subprocess
from rss_podcasts import (
    OUTPUT_DIR,
    sanitize_filename,
    load_downloaded,
    save_downloaded,
    send_chunk_batch_as_zip,
    split_audio,
    cleanup_temp_files,
)

YOUTUBE_FEEDS = {
    "HaKvarnit": "https://youtube.com/playlist?list=PLcv3NFnLaZVasCHfk6TUJ57_RM_BnlPHB&si=a-inm2T6fvx1fX8T",
}

def process_youtube_feeds():
    if not YOUTUBE_FEEDS:
        print("No YouTube feeds configured. Skipping YouTube step.")
        return

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    downloaded = load_downloaded()

    for podcast_name, yt_url in YOUTUBE_FEEDS.items():
        print(f"--- Fetching YouTube playlist for: {podcast_name} ---")
        try:
            cmd = [
                "yt-dlp",
                "--flat-playlist",
                "--playlist-reverse",
                "--playlist-end", "2",
                "-J",
                yt_url
            ]
            res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60)
            if res.returncode != 0:
                print(f"[YouTube skipped/blocked] {podcast_name}: {res.stderr.strip()}")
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
                    dl_cmd = [
                        "yt-dlp",
                        "-x",
                        "--audio-format", "mp3",
                        "--audio-quality", "128K",
                        "-o", f"{base_out}.%(ext)s",
                        watch_url
                    ]
                    dl_res = subprocess.run(dl_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=240)
                    if dl_res.returncode != 0 or not os.path.exists(expected_mp3):
                        print(f"[YouTube download failed] {episode_title}: {dl_res.stderr.strip()}")
                        continue

                    chunks = split_audio(expected_mp3, chunks_folder, podcast_name, episode_title)
                    if chunks:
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
                            downloaded.add(episode_id)
                            print(f"Successfully processed and sent YouTube episode: {episode_title}")
                finally:
                    cleanup_temp_files(expected_mp3, chunks, chunks_folder)

        except Exception as e:
            print(f"[YouTube error isolated] {podcast_name}: {e}")

if __name__ == "__main__":
    try:
        process_youtube_feeds()
    except Exception as e:
        print(f"Fatal YouTube module error (ignored to keep pipeline healthy): {e}")
