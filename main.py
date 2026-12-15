import os
import json
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

def main():
    key_text = os.environ.get("GOOGLE_DRIVE_KEY", "")
    folder_id = os.environ.get("DRIVE_FOLDER_ID", "")
    if not key_text or not folder_id:
        print("חסר מפתח או מזהה תיקייה")
        return

    info = json.loads(key_text)
    creds = service_account.Credentials.from_service_account_info(
        info, scopes=["https://www.googleapis.com/auth/drive"]
    )
    service = build("drive", "v3", credentials=creds)

    tracks = "tracks"
    if not os.path.isdir(tracks):
        print("אין קבצים בתיקיית tracks")
        return

    files = [f for f in os.listdir(tracks) if os.path.isfile(os.path.join(tracks, f))]
    if not files:
        print("אין קבצים בתיקיית tracks")
        return

    for name in files:
        path = os.path.join(tracks, name)
        print(f"מעלה: {name}")
        media = MediaFileUpload(path, resumable=True)
        service.files().create(
            body={"name": name, "parents": [folder_id]},
            media_body=media,
            fields="id"
        ).execute()
        print(f"הועלה: {name}")

    print("סיום העלאה")

if __name__ == "__main__":
    main()
