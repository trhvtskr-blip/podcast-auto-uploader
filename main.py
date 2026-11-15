import os
import yt_dlp

print("Starting podcast download process for Gadi Taub...")

# יצירת התיקייה אם אינה קיימת
os.makedirs("podcasts", exist_ok=True)

# הגדרות ההורדה בעזרת yt-dlp לערוץ של גדי טאוב
ydl_opts = {
    'format': 'bestaudio/best', # מוריד את איכות האדיו הטובה ביותר
    'outtmpl': 'podcasts/%(title)s.%(ext)s',
    'postprocessors': [{
        'key': 'FFmpegExtractAudio',
        'preferredcodec': 'mp3',
        'preferredquality': '192',
    }],
    # מגביל לדוגמה רק לפרק האחרון כדי לא להעמיס בהרצה הראשונה
    'playlistend': 1, 
}

# קישור לערוץ "שומר סף" של גדי טאוב ביוטיוב
channel_url = 'https://www.youtube.com/@GadiTaub'

try:
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([channel_url])
    print("Download completed successfully!")
except Exception as e:
    print(f"An error occurred during download: {e}")
