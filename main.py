import os

print("Starting podcast process...")

# יצירת תיקייה ושמירת קובץ מקומי
os.makedirs("podcasts", exist_ok=True)

file_path = "podcasts/latest_podcast.txt"
with open(file_path, "w", encoding="utf-8") as f:
    f.write("כאן יהיו קבצי הפודקאסט שלך בעתיד!")

print(f"File created successfully at {file_path}")
