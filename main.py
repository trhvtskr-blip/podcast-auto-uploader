import os
import yt_dlp

# שימוש בקישורי הערוצים המדויקים ובפורמט נתמך
CHANNELS = [
    "https://www.youtube.com/@GadiTaub",      # הערוץ של גדי טאוב
    "https://www.youtube.com/@AlHaMashmaut",   # תמיר דורטל - על המשמעות
    "https://www.youtube.com/@NVP_IL",         # צמד רעים / NVP
]

OUTPUT_DIR = "podcasts"

def download_podcasts():
    if not os.path.exists(OUTPUT_DIR):
        os.makedirs(OUTPUT_DIR)

    ydl_opts = {
        'format': 'bestaudio/best',
        'postprocessors': [{
            'key': 'FFmpegExtractAudio',
            'preferredcodec': 'mp3',
            'preferredquality': '128',
        }],
        'outtmpl': os.path.join(OUTPUT_DIR, '%(uploader)s - %(title)s.%(ext)s'),
        'download_archive': os.path.join(OUTPUT_DIR, 'downloaded.txt'),
        'playlistend': 2,
        'ignoreerrors': True,
        # התאמת הגדרות הנגן לעקיפת זיהוי בוטים
        'extractor_args': {'youtube': {'player_client': ['mweb', 'web']}},
    }

    for channel in CHANNELS:
        print(f"Downloading from: {channel}")
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([channel])
        except Exception as e:
            print(f"Error downloading {channel}: {e}")

if __name__ == "__main__":
    print("Starting podcast download process...")
    download_podcasts()
