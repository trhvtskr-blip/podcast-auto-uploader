import os
import re
import json
import subprocess
from pathlib import Path
import requests

# ===== יוטיוב - הורדה מקישור והעלאה לדרייב =====
# חיים שולח קישור במייל למויישה, מויישה כותב אותו ל-youtube_request.txt
# בגיטהאב, והסקריפט הזה מוריד ומעלה לתיקיית "העלאות מיוטיוב" בדרייב.
# אפשר גם להפעיל ידנית מהכפתור בגיטהאב עם קישור.
# שורה ראשונה בקובץ הבקשה: הקישור. שורה שנייה: audio או video.

REQUEST_FILE = Path("youtube_request.txt")
DRIVE_FOLDER = "העלאות מיוטיוב"


def log(msg):
    print(msg, flush=True)


def get_request():
    url = os.getenv("URL", "").strip()
    mode = os.getenv("MODE", "").strip() or "audio"
    if not url and REQUEST_FILE.exists():
        lines = [l.strip() for l in REQUEST_FILE.read_text(encoding="utf-8").splitlines() if l.strip()]
        if lines:
            url = lines[0]
        if len(lines) > 1:
            mode = lines[1]
    return url, mode


def get_access_token():
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": os.getenv("GOOGLE_OAUTH_CLIENT_ID"),
        "client_secret": os.getenv("GOOGLE_OAUTH_CLIENT_SECRET"),
        "refresh_token": os.getenv("GOOGLE_OAUTH_REFRESH_TOKEN"),
        "grant_type": "refresh_token",
    }, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]


def find_folder(name, parent_id, token):
    q = f"name='{name}' and mimeType='application/vnd.google-apps.folder' and '{parent_id}' in parents and trashed=false"
    r = requests.get("https://www.googleapis.com/drive/v3/files",
                     headers={"Authorization": f"Bearer {token}"},
                     params={"q": q, "fields": "files(id,name)"}, timeout=30)
    files = r.json().get("files", [])
    return files[0]["id"] if files else None


def create_folder(name, parent_id, token):
    r = requests.post("https://www.googleapis.com/drive/v3/files",
                      headers={"Authorization": f"Bearer {token}"},
                      json={"name": name, "mimeType": "application/vnd.google-apps.folder",
                            "parents": [parent_id]}, timeout=30)
    r.raise_for_status()
    return r.json()["id"]


def upload_to_drive(file_path, token, folder_id):
    metadata = {"name": Path(file_path).name, "parents": [folder_id]}
    with open(file_path, "rb") as fh:
        files = {
            "metadata": ("metadata", json.dumps(metadata), "application/json"),
            "file": (Path(file_path).name, fh, "application/octet-stream"),
        }
        r = requests.post(
            "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart",
            headers={"Authorization": f"Bearer {token}"}, files=files, timeout=1800)
    r.raise_for_status()
    log(f"עלה לדרייב: {Path(file_path).name}")


def download(url, mode):
    out_template = "%(title)s.%(ext)s"
    if mode == "video":
        cmd = ["yt-dlp", "-f", "bv*[height<=720]+ba/b[height<=720]/b",
               "--merge-output-format", "mp4", "-o", out_template, url]
    else:
        cmd = ["yt-dlp", "-x", "--audio-format", "mp3", "-o", out_template, url]
    before = set(Path(".").glob("*"))
    subprocess.run(cmd, check=True)
    new_files = [p for p in Path(".").glob("*") if p not in before and p.suffix.lower() in (".mp3", ".mp4", ".m4a", ".webm")]
    if not new_files:
        raise RuntimeError("ההורדה הסתיימה אבל לא נמצא קובץ")
    return max(new_files, key=lambda p: p.stat().st_mtime)


def main():
    url, mode = get_request()
    if not url:
        log("אין קישור בבקשה - מדלג")
        return
    log(f"מוריד מיוטיוב ({mode}): {url}")
    file_path = download(url, mode)
    log(f"ירד: {file_path.name} ({file_path.stat().st_size / 1e6:.1f} מגה)")
    token = get_access_token()
    folder_id = find_folder(DRIVE_FOLDER, "root", token) or create_folder(DRIVE_FOLDER, "root", token)
    upload_to_drive(file_path, token, folder_id)
    log(f"גמור - הקובץ בדרייב בתיקיית {DRIVE_FOLDER}")


if __name__ == "__main__":
    main()
