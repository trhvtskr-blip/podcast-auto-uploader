import os
import json
import glob
import zipfile
from datetime import date

# העלאה ישרה לדרייב - בלי דואר, בלי ניפוח, בלי מגבלת 25 מגה
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

FILES_PER_GROUP = 5

def get_drive_service():
    key_json = os.environ.get("GOOGLE_DRIVE_KEY", "")
    if not key_json:
        raise Exception("חסר סוד GOOGLE_DRIVE_KEY בגיטהאב")
    info = json.loads(key_json)
    creds = service_account.Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/drive"]
    )
    return build("drive", "v3", credentials=creds)

def file_exists(service, folder_id, name):
    q = f"name = '{name}' and '{folder_id}' in parents and trashed = false"
    res = service.files().list(q=q, fields="files(id)").execute()
    return len(res.get("files", [])) > 0

def upload_file(service, folder_id, local_path):
    name = os.path.basename(local_path)
    if file_exists(service, folder_id, name):
        print(f"כבר קיים בדרייב, מדלג: {name}")
        return True
    media = MediaFileUpload(local_path, resumable=True)
    body = {"name": name, "parents": [folder_id]}
    service.files().create(body=body, media_body=media, fields="id").execute()
    print(f"הועלה לדרייב: {name}")
    return True

def main():
    folder_id = os.environ.get("DRIVE_FOLDER_ID", "")
    if not folder_id:
        raise Exception("חסר סוד DRIVE_FOLDER_ID בגיטהאב")
    service = get_drive_service()
    tracks = sorted(glob.glob("tracks/*.mp3"))
    if not tracks:
        print("אין קבצים בתיקיית tracks")
        return
    today = date.today().isoformat()
    os.makedirs("zips", exist_ok=True)
    for i in range(0, len(tracks), FILES_PER_GROUP):
        group = tracks[i:i+FILES_PER_GROUP]
        part_num = i // FILES_PER_GROUP + 1
        total = (len(tracks) + FILES_PER_GROUP - 1) // FILES_PER_GROUP
        zip_name = f"podcasts-{today}-part-{part_num}-of-{total}.zip"
        zip_path = os.path.join("zips", zip_name)
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
            for t in group:
                z.write(t, os.path.basename(t))
        print(f"נוצר: {zip_name} עם {len(group)} קבצים")
        upload_file(service, folder_id, zip_path)

if __name__ == "__main__":
    main()
