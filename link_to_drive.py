import os
import json
from pathlib import Path
import requests

# ===== גיבוי: הורדת קובץ מקישור והעלאה לדרייב =====
# מויישה מוריד מיוטיוב ומאכסן אצלו, שם קישור לקובץ כאן,
# וגיטהאב מוריד מהקישור ומעלה לדרייב של חיים.
# קובץ בקשה link_request.txt: שורה 1 קישור, שורה 2 שם קובץ, שורה 3 תיקייה (לא חובה).

REQUEST_FILE = Path("link_request.txt")
DEFAULT_FOLDER = "העלאות מיוטיוב"


def log(msg):
    print(msg, flush=True)


def get_request():
    link = os.getenv("LINK", "").strip()
    filename = os.getenv("FILENAME", "").strip()
    folder = os.getenv("FOLDER", "").strip() or DEFAULT_FOLDER
    if not link and REQUEST_FILE.exists():
        lines = [l.strip() for l in REQUEST_FILE.read_text(encoding="utf-8").splitlines() if l.strip()]
        if lines:
            link = lines[0]
        if len(lines) > 1:
            filename = lines[1]
        if len(lines) > 2:
            folder = lines[2]
    return link, filename, folder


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


def main():
    link, filename, folder = get_request()
    if not link:
        log("אין קישור, מדלג")
        return
    if not filename:
        filename = link.rstrip("/").split("/")[-1].split("?")[0] or "קובץ"
    log(f"מוריד מהקישור: {filename}")
    with requests.get(link, stream=True, timeout=1800) as r:
        r.raise_for_status()
        with open(filename, "wb") as fh:
            for chunk in r.iter_content(chunk_size=1024 * 1024):
                fh.write(chunk)
    size = Path(filename).stat().st_size
    log(f"ירד: {size} בתים")
    token = get_access_token()
    folder_id = find_folder(folder, "root", token) or create_folder(folder, "root", token)
    upload_to_drive(filename, token, folder_id)
    log("סיום")


if __name__ == "__main__":
    main()
