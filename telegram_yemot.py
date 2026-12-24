# ===== ערוצי טלגרם לקו ימות המשיח של חיים (0772520521) =====
# כל פוסט חדש בערוץ מוקרא בקול של גוגל (gTTS, קול 3 שחיים בחר)
# ועולה לשלוחת הערוץ. פוסט עם וידאו: שומעים את הקול של הוידאו.
# בכל ריצה מעלים את 15 הפוסטים האחרונים כקבצים 000-014 מהישן לחדש,
# כך שהשלוחה תמיד מעודכנת בלי כפילויות. כישלון לא מפיל כלום.

import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import requests
from bs4 import BeautifulSoup

import yemot_upload

CHANNELS = [
    {"name": "עמית סגל", "username": "amitsegal", "ext": "6/1"},
    {"name": "ינון מגל", "username": "yinonews", "ext": "6/2"},
    {"name": "יותם זמרי", "username": "Yotamzimritelegram", "ext": "6/3"},
    {"name": "חדשות הפרגוד", "username": "Moshepargod", "ext": "6/4"},
    {"name": "תמיר מורג", "username": "tamirmorag14", "ext": "6/5"},
    {"name": "שלמה פילבר", "username": "filbers", "ext": "6/6"},
    {"name": "הימין הלא מתנצל של הצל", "username": "TheBigBadShadow", "ext": "6/7"},
    {"name": "אריאל כהנא", "username": "Ariel_Kahana", "ext": "6/8"},
    {"name": "אלי ציפורי", "username": "Eli_tsipori", "ext": "6/9"},
]
MAX_POSTS = 15
STATE_FILE = Path("telegram_yemot_state.json")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Referer": "https://t.me/",
}


def log(msg):
    print(f"[טלגרם-קו] {msg}", flush=True)


def fetch_posts(username):
    r = requests.get(f"https://t.me/s/{username}", headers=HEADERS, timeout=60)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    posts = []
    for div in soup.find_all("div", class_="tgme_widget_message"):
        text_div = div.find("div", class_="tgme_widget_message_text")
        text = text_div.get_text("\n", strip=True) if text_div else ""
        video_url = None
        for v in div.find_all("video"):
            if v.get("src"):
                video_url = v["src"]
                break
        if text or video_url:
            posts.append({"text": text, "video": video_url})
    return list(reversed(posts[-MAX_POSTS:]))


def clean_text(text):
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[@#][\w_]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:1500]


def tts_file(text):
    from gtts import gTTS
    fd, out = tempfile.mkstemp(suffix=".mp3", prefix="tg_tts_")
    os.close(fd)
    gTTS(text=text, lang="iw").save(out)
    return Path(out)


def video_audio(url):
    r = requests.get(url, headers=HEADERS, timeout=300)
    r.raise_for_status()
    fd, vid = tempfile.mkstemp(suffix=".mp4", prefix="tg_vid_")
    os.close(fd)
    Path(vid).write_bytes(r.content)
    fd, out = tempfile.mkstemp(suffix=".mp3", prefix="tg_aud_")
    os.close(fd)
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", vid,
         "-vn", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "64k", out],
        check=True, timeout=600)
    os.remove(vid)
    return Path(out)


def main():
    if not yemot_upload.enabled():
        log("אין סיסמת קו, מדלג")
        return
    for ch in CHANNELS:
        try:
            posts = fetch_posts(ch["username"])
        except Exception as e:
            log(f"{ch['name']}: שגיאה בקריאת הערוץ {e}")
            continue
        fingerprint = hashlib.sha256(
            json.dumps({"v": 2, "posts": posts}, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        state = {}
        if STATE_FILE.exists():
            try:
                state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            except Exception:
                state = {}
        if state.get(ch["username"]) == fingerprint:
            log(f"{ch['name']}: אין פוסטים חדשים, מדלג")
            continue
        log(f"{ch['name']}: {len(posts)} פוסטים אחרונים")
        for i, post in enumerate(posts):
            tmp = None
            try:
                if post["video"]:
                    aud = video_audio(post["video"])
                    text = clean_text(post["text"])
                    if text:
                        intro = tts_file(f"{ch['name']}. {text}")
                        fd, out = tempfile.mkstemp(suffix=".mp3", prefix="tg_both_")
                        os.close(fd)
                        subprocess.run(
                            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                             "-i", str(intro), "-i", str(aud),
                             "-filter_complex", "[0:a][1:a]concat=n=2:v=0:a=1",
                             "-ac", "1", "-c:a", "libmp3lame", "-b:a", "64k", out],
                            check=True, timeout=600)
                        intro.unlink(); aud.unlink()
                        tmp = Path(out)
                    else:
                        tmp = aud
                else:
                    text = clean_text(post["text"])
                    if not text:
                        continue
                    tmp = tts_file(f"{ch['name']}. {text}")
                yemot_upload._upload_one(tmp, ch["ext"], f"{i:03d}")
                log(f"{ch['name']}: פוסט {i + 1}/{len(posts)} עלה לשלוחה {ch['ext']}")
            except Exception as e:
                log(f"{ch['name']}: פוסט {i + 1} נכשל {e}")
            finally:
                if tmp and tmp.exists():
                    tmp.unlink()
        yemot_upload.announce_update(
            f"עלו פוסטים חדשים של {ch['name']} בשלוחה {ch['ext'].replace('/', ' ')}")
        state[ch["username"]] = fingerprint
        STATE_FILE.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    log("סיום")


if __name__ == "__main__":
    main()
