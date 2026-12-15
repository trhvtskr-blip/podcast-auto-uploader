import os
import glob
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

def main():
    creds = Credentials(
        token=None,
        refresh_token=os.environ["GOOGLE_OAUTH_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["GOOGLE_OAUTH_CLIENT_ID"],
        client_secret=os.environ["GOOGLE_OAUTH_CLIENT_SECRET"],
        scopes=["https://www.googleapis.com/auth/drive"]
    )
    service = build("drive", "v3", credentials=creds)
    folder_id = os.environ["DRIVE_FOLDER_ID"]
    files = sorted(glob.glob("**/*.mp3", recursive=True))
    print(f"נמצאו {len(files)} קבצים")
    for path in files:
        print(f"מעלה: {path}")
        media = MediaFileUpload(path, mimetype="audio/mpeg", resumable=True)
        service.files().create(
            body={"name": os.path.basename(path), "parents": [folder_id]},
            media_body=media,
            fields="id"
        ).execute()
        print(f"הועלה: {path}")
    print("סיום")

if __name__ == "__main__":
    main()
