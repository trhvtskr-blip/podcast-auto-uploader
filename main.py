import os
import json
import re
import shutil
import subprocess
import zipfile
import requests
import feedparser
from datetime import datetime

import yemot_upload

HISTORY = "downloaded.json"
CHUNK = 255
OVERLAP = 1
STEP = CHUNK - OVERLAP

RSS_FEEDS = {
    "Nadav_Perry": "https://anchor.fm/s/10ea64dc0/podcast/rss",
    "Tzemed_Reim": "https://anchor.fm/s/11479e1e4/podcast/rss",
    "HaLiberal": "https://anchor.fm/s/1152a1cbc/podcast/rss",
    "Al_HaMashmaut": "https://feeds.buzzsprout.com/278171.rss",
    "Gadi_Taub": "https://feeds.captivate.fm/shomersaf/",
    "Ori_Melamed": "https://anchor.fm/s/f5b254a8/podcast/rss",
    "Hayda": "https://feeds.megaphone.fm/POLTD6860225458",
    "HaKoteret": "https://www.omnycontent.com/d/playlist/de0f04c1-f777-4661-b029-af6d01426cad/026b5414-4254-4038-9761-af7a00e8707e/30c4e768-7d14-4c98-bb13-af7a00e87095/podcast.rss",
    "Besalon_Shel_Sharon": "https://feed.podbean.com/sharongaloffice/feed.xml",
    "Limin_Shor": "https://anchor.fm/s/11846571c/podcast/rss",
}

HEADERS = {"User-Agent": "Mozilla/5.0"}

# שלוחה בקו לכל פודקאסט: רק הפרק האחרון בכל שלוחה, מחליף קודם,
# עם תקליט כותרת הפרק לפניו
YEMOT_EXT = {
    "Nadav_Perry": ("2/1", "נדב פרי"),
    "Tzemed_Reim": ("2/2", "צמד רעים"),
    "HaLiberal": ("2/3", "הליברל"),
    "Al_HaMashmaut": ("2/4", "על המשמעות"),
    "Gadi_Taub": ("2/5", "גדי טאוב"),
    "Ori_Melamed": ("2/6", "אורי מלמד"),
    "Hayda": ("2/7", "היידה"),
    "HaKoteret": ("2/8", "הכותרת"),
    "Besalon_Shel_Sharon": ("2/9", "בסלון של שרון"),
    "Limin_Shor": ("2/0", "לימין שור"),
}

def clean_name(text):
    # משאיר רק עברית, אנגלית, מספרים, רווח ומקף. כל השאר הופך ל _
    text = re.sub(r'[^\u0590-\u05FFa-zA-Z0-9 _\-]', '_', text)
    text = re.sub(r'_+', '_', text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text[:80].strip() or "פרק"

def load_history():
    if os.path.exists(HISTORY):
        try:
            with open(HISTORY, "r", encoding="utf-8") as f:
                data = json.load(f)
                return set(data) if isinstance(data, list) else set()
        except:
            return set()
    return set()

def save_history(history):
    with open(HISTORY, "w", encoding="utf-8") as f:
        json.dump(sorted(list(history)), f, ensure_ascii=False, indent=2)

def get_token():
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": os.environ["GOOGLE_OAUTH_CLIENT_ID"],
        "client_secret": os.environ["GOOGLE_OAUTH_CLIENT_SECRET"],
        "refresh_token": os.environ["GOOGLE_OAUTH_REFRESH_TOKEN"],
        "grant_type": "refresh_token",
    }, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]

def get_or_create_folder(token, name, parent_id):
    h = {"Authorization": f"Bearer {token}"}
    q = f"name='{name}' and '{parent_id}' in parents and mimeType='application/vnd.google-apps.folder' and trashed=false"
    r = requests.get("https://www.googleapis.com/drive/v3/files", headers=h, params={"q": q, "fields": "files(id,name)"}, timeout=30)
    files = r.json().get("files", [])
    if files:
        return files[0]["id"]
    r = requests.post("https://www.googleapis.com/drive/v3/files", headers={**h, "Content-Type": "application/json"}, json={
        "name": name, "mimeType": "application/vnd.google-apps.folder", "parents": [parent_id]
    }, timeout=30)
    r.raise_for_status()
    return r.json()["id"]

def upload_file(token, local_path, filename, parent_id):
    h = {"Authorization": f"Bearer {token}"}
    meta = {"name": filename, "parents": [parent_id]}
    with open(local_path, "rb") as f:
        data = f.read()
    files = {
        "metadata": ("metadata", json.dumps(meta), "application/json"),
        "media": ("media", data, "application/zip"),
    }
    r = requests.post("https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart", headers=h, files=files, timeout=300)
    r.raise_for_status()
    return r.json().get("id")

def get_duration_ascii(path_ascii):
    # ffprobe עם פלט JSON, בלי פענוח טקסט בעברית
    try:
        p = subprocess.run(["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", path_ascii],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60)
        out = p.stdout.decode("utf-8", errors="ignore")
        d = json.loads(out)
        return float(d.get("format", {}).get("duration", 0))
    except Exception as e:
        print(f"לא הצליח למדוד אורך: {e}")
        return 0

def split_audio_ascii(input_ascii, output_dir_ascii, base_safe):
    # מחלק לקטעים של 255 שניות עם חפיפה של 1 שניה, בשמות אנגלית בלבד
    os.makedirs(output_dir_ascii, exist_ok=True)
    total = get_duration_ascii(input_ascii)
    if total <= 0:
        print("אורך כולל לא ידוע, לא חותך")
        return []
    print(f"חותך: {base_safe} - אורך כולל {total:.1f} שניות")
    parts = []
    start = 0.0
    part_num = 1
    while start < total:
        chunk_len = min(CHUNK, total - start)
        out_path = os.path.join(output_dir_ascii, f"part_{part_num:03d}.mp3")
        cmd = ["ffmpeg", "-y", "-v", "error", "-ss", str(start), "-t", str(chunk_len), "-i", input_ascii, "-c:a", "libmp3lame", "-q:a", "4", out_path]
        p = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)
        if p.returncode != 0 or not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
            print(f"לא הצליח לחתוך חלק {part_num}, עוצר")
            return []
        parts.append(out_path)
        print(f"נחתך חלק {part_num}")
        if start + chunk_len >= total:
            break
        start += STEP
        part_num += 1
    return parts

def main():
    token = get_token()
    root_id = os.environ["DRIVE_FOLDER_ID"]
    today = datetime.now().strftime("%d-%m-%Y")
    cat_folder = get_or_create_folder(token, "פודקאסטים", root_id)
    podcasts_folder = get_or_create_folder(token, today, cat_folder)
    # תיקייה בשם Podcasts בתוך תיקיית היום, כדי שיהיה כמו שביקשת: יום / פודקאסטים
    # אם כבר יש תיקיית Podcasts בתוך היום, נשתמש בה
    history = load_history()
    yemot_history = yemot_upload.load_history()
    total_new = 0

    for name, url in RSS_FEEDS.items():
        print(f"--- בודק: {name} ---")
        try:
            r = requests.get(url, timeout=30, headers=HEADERS)
            print(f"[{name}] status={r.status_code}, bytes={len(r.content)}")
            feed = feedparser.parse(r.content)
        except Exception as e:
            print(f"[RSS error] {name}: {e}")
            continue

        for idx, entry in reversed(list(enumerate(feed.entries[:2]))):
            title = entry.get("title", "פרק")
            drive_needed = title not in history
            # לקו עולה כל פרק חדש שיורד, מהישן לחדש, כך שהאחרון נשאר אחרון.
            # היסטוריית הקו נפרדת: פרק שכבר בדרייב אבל לא בקו יורד שוב
            # מהמקור ויעלה רק לקו, בלי כפילות בדרייב
            ext, hebrew_name = YEMOT_EXT.get(name, (None, name))
            yemot_key = f"פודקאסט {hebrew_name} | {title}"
            yemot_needed = (ext is not None
                            and (drive_needed or idx == 0)
                            and yemot_upload.needs_upload(yemot_history, yemot_key))
            if not drive_needed and not yemot_needed:
                print(f"[{name}] כבר הורד בעבר, מדלג: {title}")
                continue
            audio_url = ""
            if entry.get("enclosures"):
                audio_url = entry.enclosures[0].get("href", "")
            if not audio_url:
                audio_url = entry.get("link", "")
            if not audio_url:
                continue
            print(f"[{name}] מוריד: {title}")
            safe = clean_name(f"{name}_{title}")
            tmp_input = "temp_input.mp3"
            tmp_parts_dir = "temp_parts"
            zip_path = f"{safe}.zip"
            try:
                # ניקוי זמניים ישנים
                if os.path.exists(tmp_input):
                    os.remove(tmp_input)
                if os.path.exists(tmp_parts_dir):
                    shutil.rmtree(tmp_parts_dir)
                if os.path.exists(zip_path):
                    os.remove(zip_path)

                resp = requests.get(audio_url, timeout=120, stream=True, headers=HEADERS)
                resp.raise_for_status()
                with open(tmp_input, "wb") as f:
                    for chunk in resp.iter_content(chunk_size=8192):
                        if chunk:
                            f.write(chunk)

                if drive_needed:
                    parts = split_audio_ascii(tmp_input, tmp_parts_dir, safe)
                    if not parts:
                        print(f"[RSS error] {name}: לא הצליח לחתוך")
                        continue

                    # יצירת זיפ אחד לפרק
                    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
                        for i, p in enumerate(parts, start=1):
                            arcname = f"{safe}_חלק{i:03d}.mp3"
                            z.write(p, arcname=arcname)
                    print(f"מעלה לדרייב: {zip_path}")
                    upload_file(token, zip_path, zip_path, podcasts_folder)
                    print(f"עלה בהצלחה: {zip_path}")
                    # רק אחרי שהעלאה הצליחה - שומרים היסטוריה
                    history.add(title)
                    save_history(history)
                    total_new += 1
                # לקו אחרי הדרייב, מבודד: כישלון בקו לא מפיל כלום
                if yemot_needed:
                    yemot_upload.upload_podcast(
                        tmp_input, ext, yemot_history, yemot_key, hebrew_name, title)
            except Exception as e:
                print(f"[RSS error] {name}: {e}")
                continue
            finally:
                try:
                    if os.path.exists(tmp_input):
                        os.remove(tmp_input)
                except:
                    pass
                try:
                    if os.path.exists(tmp_parts_dir):
                        shutil.rmtree(tmp_parts_dir)
                except:
                    pass
                try:
                    if os.path.exists(zip_path):
                        os.remove(zip_path)
                except:
                    pass
    print(f"סיום. {total_new} פרקים חדשים עלו היום לתיקיית פודקאסטים / היום")

if __name__ == "__main__":
    main()
