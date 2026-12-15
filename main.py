import os
import glob
from datetime import date
from convertdate import hebrew
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

HISTORY_FILE = "uploaded_history.txt"

def to_gematria(num):
    if num == 15:
        return 'ט"ו'
    if num == 16:
        return 'ט"ז'
    values = [(400,'ת'),(300,'ש'),(200,'ר'),(100,'ק'),(90,'צ'),(80,'פ'),(70,'ע'),(60,'ס'),(50,'נ'),(40,'מ'),(30,'ל'),(20,'כ'),(10,'י'),(9,'ט'),(8,'ח'),(7,'ז'),(6,'ו'),(5,'ה'),(4,'ד'),(3,'ג'),(2,'ב'),(1,'א')]
    result = ""
    remaining = num
    for val, letter in values:
        while remaining >= val:
            result += letter
            remaining -= val
    if len(result) == 1:
        return result + "'"
    return result[:-1] + '"' + result[-1]

def get_next_number(service, parent_id):
    res = service.files().list(q=f"'{parent_id}' in parents and mimeType='application/vnd.google-apps.folder' and trashed=false", fields="files(name)", pageSize=100).execute()
    max_n = 0
    for f in res.get("files", []):
        name = f.get("name", "")
        if name.startswith("העלאה "):
            try:
                n = int(name.split(" ")[1])
                if n > max_n:
                    max_n = n
            except:
                pass
    return max_n + 1

def get_existing_names(service, parent_id):
    existing = set()
    res = service.files().list(q=f"'{parent_id}' in parents and trashed=false", fields="files(id,name,mimeType)", pageSize=100).execute()
    for f in res.get("files", []):
        if f.get("mimeType") == "application/vnd.google-apps.folder":
            sub = service.files().list(q=f"'{f['id']}' in parents and trashed=false", fields="files(name)", pageSize=100).execute()
            for sf in sub.get("files", []):
                existing.add(sf.get("name"))
        else:
            existing.add(f.get("name"))
    return existing

def load_history():
    if not os.path.exists(HISTORY_FILE):
        return set()
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        return set(line.strip() for line in f if line.strip())

def save_history(all_names):
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        for name in sorted(all_names):
            f.write(name + "\n")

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
    parent_id = os.environ["DRIVE_FOLDER_ID"]
    files = sorted(glob.glob("**/*.mp3", recursive=True))
    history = load_history()
    existing_drive = get_existing_names(service, parent_id)
    already = history | existing_drive
    new_files = [p for p in files if os.path.basename(p) not in already]
    print(f"נמצאו {len(files)} קבצים, חדשים: {len(new_files)}")
    if len(new_files) == 0:
        print("אין קבצים חדשים, הכל כבר הועלה")
        save_history(already)
        return
    today = date.today()
    hy, hm, hd = hebrew.from_gregorian(today.year, today.month, today.day)
    is_leap = hebrew.leap(hy)
    if is_leap:
        month_names = {1:"תשרי",2:"חשון",3:"כסלו",4:"טבת",5:"שבט",6:"אדר א'",7:"אדר ב'",8:"ניסן",9:"אייר",10:"סיון",11:"תמוז",12:"אב",13:"אלול"}
    else:
        month_names = {1:"תשרי",2:"חשון",3:"כסלו",4:"טבת",5:"שבט",6:"אדר",7:"ניסן",8:"אייר",9:"סיון",10:"תמוז",11:"אב",12:"אלול"}
    month_name = month_names[hm]
    hebrew_date = f"{to_gematria(hd)} {month_name} {to_gematria(hy % 1000)}"
    greg_date = today.strftime("%d.%m.%Y")
    next_num = get_next_number(service, parent_id)
    folder_name = f"העלאה {next_num} - {hebrew_date} - {greg_date}"
    print(f"יוצר תיקייה: {folder_name}")
    folder = service.files().create(body={"name": folder_name, "mimeType": "application/vnd.google-apps.folder", "parents": [parent_id]}, fields="id").execute()
    folder_id = folder.get("id")
    for path in new_files:
        print(f"מעלה: {path}")
        media = MediaFileUpload(path, mimetype="audio/mpeg", resumable=True)
        service.files().create(body={"name": os.path.basename(path), "parents": [folder_id]}, media_body=media, fields="id").execute()
        print(f"הועלה: {path}")
    all_names = already | set(os.path.basename(p) for p in new_files)
    save_history(all_names)
    print("סיום, היסטוריה נשמרה")

if __name__ == "__main__":
    main()
