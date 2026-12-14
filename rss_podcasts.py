import os, re, zipfile, smtplib, subprocess, requests, feedparser
from email.message import EmailMessage

OUTPUT_DIR = "podcasts"
DOWNLOADED_FILE = os.path.join(OUTPUT_DIR, "downloaded.txt")
CHUNK_SECONDS = 255
OVERLAP_SECONDS = 1
BATCH_SIZE = 5

# --- כל הפודקאסטים שלך - RSS ---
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

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/rss+xml, application/xml, text/xml, */*;q=0.8"
}

def sanitize_filename(n):
    c = re.sub(r'[\\/*?:"<>|]', "_", n)
    c = re.sub(r"\s+", " ", c).strip()
    return c[:100] or "episode"

def load_downloaded(p=DOWNLOADED_FILE):
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    if not os.path.exists(p):
        return set()
    return {l.strip() for l in open(p, encoding="utf-8") if l.strip()}

def save_downloaded(e, p=DOWNLOADED_FILE):
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    open(p, "a", encoding="utf-8").write(f"{e}\n")

def get_audio_duration(fp):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", fp], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        return 0.0
    try:
        return float(r.stdout.strip())
    except:
        return 0.0

def split_audio(inp, folder, pod, ep):
    os.makedirs(folder, exist_ok=True)
    dur = get_audio_duration(inp)
    if dur <= 0:
        return []
    step = max(1, CHUNK_SECONDS - OVERLAP_SECONDS)
    chunks = []
    start = 0.0
    num = 1
    sp = sanitize_filename(pod)
    se = sanitize_filename(ep)
    while start < dur:
        out = os.path.join(folder, f"{sp} - {se} - part_{num:02d}.mp3")
        r = subprocess.run(["ffmpeg", "-y", "-ss", f"{start:.2f}", "-t", f"{CHUNK_SECONDS:.2f}", "-i", inp, "-c:a", "libmp3lame", "-b:a", "128k", out], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0:
            chunks.append(out)
        start += step
        num += 1
    return chunks

def send_chunk_batch_as_zip(pod, ep, files, idx, total):
    user = os.environ.get("EMAIL_USER")
    pwd = os.environ.get("EMAIL_PASS")
    to = os.environ.get("EMAIL_TO") or user
    if not user or not pwd or not to:
        print("Missing email credentials")
        return False
    sp = sanitize_filename(pod)
    se = sanitize_filename(ep)
    zp = os.path.join(OUTPUT_DIR, f"{sp} - {se} - batch_{idx}_of_{total}.zip")
    try:
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in files:
                zf.write(f, arcname=os.path.basename(f))
        msg = EmailMessage()
        msg["Subject"] = f"[{pod}] {ep} (Part {idx}/{total})"
        msg["From"] = user
        msg["To"] = to
        msg.set_content(f"Podcast: {pod}\nEpisode: {ep}\nBatch: {idx} of {total}")
        with open(zp, "rb") as f:
            msg.add_attachment(f.read(), maintype="application", subtype="zip", filename=os.path.basename(zp))
        with smtplib.SMTP(os.environ.get("SMTP_SERVER", "smtp.gmail.com"), int(os.environ.get("SMTP_PORT", "587"))) as s:
            s.starttls()
            s.login(user, pwd)
            s.send_message(msg)
        print(f"Sent batch {idx}/{total} for {pod} - {ep}")
        return True
    except Exception as e:
        print(f"Failed sending batch {idx}/{total}: {e}")
        return False
    finally:
        if os.path.exists(zp):
            try:
                os.remove(zp)
            except:
                pass

def cleanup_temp_files(audio, chunks, folder):
    for p in chunks:
        if os.path.exists(p):
            try:
                os.remove(p)
            except:
                pass
    try:
        os.rmdir(folder)
    except:
        pass
    if audio and os.path.exists(audio):
        try:
            os.remove(audio)
        except:
            pass

def find_audio_url(entry):
    for enc in entry.get("enclosures", []) or []:
        h = enc.get("href") or enc.get("url")
        if h:
            return h
    for link in entry.get("links", []) or []:
        if "audio" in (link.get("type") or "") and link.get("href"):
            return link.get("href")
    return ""

def fetch_feed_smart(url, name):
    try:
        r = requests.get(url, headers=HEADERS, timeout=30, allow_redirects=True)
        print(f"[{name}] requests status={r.status_code}, bytes={len(r.content)}")
        if r.status_code == 200 and r.content:
            return feedparser.parse(r.content)
    except Exception as e:
        print(f"[{name}] requests fallback: {e}")
    return feedparser.parse(url)

def download_file(url, dest):
    tries = [
        {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36", "Accept": "audio/mpeg, audio/*, */*;q=0.8", "Accept-Language": "en-US,en;q=0.9,he;q=0.8", "Referer": "https://podcasts.apple.com/", "Connection": "keep-alive"},
        {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1", "Accept": "*/*", "Referer": "https://feeds.buzzsprout.com/"}
    ]
    last = ""
    for h in tries:
        try:
            with requests.get(url, headers=h, stream=True, timeout=180, allow_redirects=True) as r:
                if r.status_code == 403:
                    print("Got 403, trying next headers...")
                    last = "403"
                    continue
                r.raise_for_status()
                with open(dest, "wb") as f:
                    for c in r.iter_content(chunk_size=8192):
                        if c:
                            f.write(c)
            if os.path.exists(dest) and os.path.getsize(dest) > 0:
                return True
        except Exception as e:
            last = str(e)
            print(f"download try failed: {e}")
            continue
    try:
        r = subprocess.run(["curl", "-L", "-A", "Mozilla/5.0", "--max-time", "180", "-o", dest, url], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if r.returncode == 0 and os.path.exists(dest) and os.path.getsize(dest) > 0:
            return True
    except Exception as e:
        print(f"curl fallback failed: {e}")
    print(f"All download attempts failed: {last}")
    return False

def process_rss_feeds():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    downloaded = load_downloaded()
    for pod, url in RSS_FEEDS.items():
        print(f"--- Fetching RSS for: {pod} ---")
        try:
            feed = fetch_feed_smart(url, pod)
            entries = feed.entries or []
            if not entries:
                print(f"No entries for {pod}")
                continue
            for entry in entries[:2]:
                ep_id = entry.get("id") or entry.get("link") or entry.get("title")
                if not ep_id:
                    continue
                eid = f"rss:{pod}:{ep_id}"
                title = entry.get("title") or "Episode"
                if eid in downloaded:
                    print(f"Already downloaded: {title}")
                    continue
                audio = find_audio_url(entry)
                if not audio:
                    print(f"No audio URL: {title}")
                    continue
                print(f"Downloading RSS episode: {title}")
                safe = sanitize_filename(title)
                raw = os.path.join(OUTPUT_DIR, f"{pod} - {safe}.mp3")
                folder = os.path.join(OUTPUT_DIR, safe)
                chunks = []
                try:
                    if not download_file(audio, raw):
                        print(f"Download failed: {title}")
                        continue
                    chunks = split_audio(raw, folder, pod, title)
                    if chunks:
                        batches = [chunks[i:i+BATCH_SIZE] for i in range(0, len(chunks), BATCH_SIZE)]
                        ok = True
                        for idx, b in enumerate(batches, 1):
                            if not send_chunk_batch_as_zip(pod, title, b, idx, len(batches)):
                                ok = False
                        if ok:
                            save_downloaded(eid)
                            downloaded.add(eid)
                            print(f"Successfully processed RSS: {title}")
                finally:
                    cleanup_temp_files(raw, chunks, folder)
        except Exception as e:
            print(f"[RSS error] {pod}: {e}")

if __name__ == "__main__":
    process_rss_feeds()
