from pathlib import Path
from playwright.sync_api import sync_playwright

# ==========================================
# הגדרות
# ==========================================

PROFILE_URL = (
    "https://jewishstatus.com/profile/"
    "%D7%94%D7%A1%D7%98%D7%98%D7%95%D7%A1-%D7%A9%D7%9C-%D7%95%D7%95%D7%9C%D7%95%D7%95%D7%90"
)

OUTPUT_DIR = Path("downloads")
OUTPUT_DIR.mkdir(exist_ok=True)

USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 13) "
    "AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36"
)


def log(msg: str) -> None:
    print(msg, flush=True)


def main() -> None:
    log("=== בדיקת תעבורת רשת בעמוד הפרופיל ===")
    seen_endpoints: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-dev-shm-usage", "--no-sandbox"],
        )
        context = browser.new_context(user_agent=USER_AGENT)
        page = context.new_page()
        page.set_default_timeout(20000)

        def handle_response(response):
            url = response.url
            rtype = response.request.resource_type
            low = url.lower()

            # מסננים החוצה קובצי JS/CSS/פונטים כדי לראות קריאות נתונים ומדיה
            if rtype in ("script", "stylesheet", "font", "image"):
                return

            if url not in seen_endpoints:
                seen_endpoints.append(url)
                log(f"[{response.status} | {rtype}] {url[:180]}")

                if any(k in low for k in ("supabase", "rest/v1", "api", "post", "status", "creator")):
                    ct = response.headers.get("content-type", "")
                    if "json" in ct.lower():
                        try:
                            body_preview = response.text()[:600].replace("\n", " ")
                            log(f"    JSON preview: {body_preview}")
                        except Exception:
                            pass

        page.on("response", handle_response)

        log("טוען עמוד פרופיל...")
        page.goto(PROFILE_URL, wait_until="domcontentloaded", timeout=20000)
        page.wait_for_timeout(5000)

        # בדיקת קישורים, כפתורים וטקסט שהתווספו אחרי הרינדור
        links = page.eval_on_selector_all(
            "a[href]",
            "els => els.map(e => e.href).filter(Boolean)",
        )
        log(f"\nנמצאו {len(links)} קישורי <a> בדף:")
        for h in links[:25]:
            log(f"  LINK: {h}")

        body_text = (page.inner_text("body") or "").strip()
        (OUTPUT_DIR / "profile_debug.txt").write_text(body_text, encoding="utf-8")
        log(f"\nאורך טקסט הדף: {len(body_text)} תווים")
        log(body_text[:1000])

        browser.close()

    log("\n=== סיום בדיקת שלב 2 ===")


if __name__ == "__main__":
    main()
