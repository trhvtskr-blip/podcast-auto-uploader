name: Test Galei Israel Stream

on:
  workflow_dispatch:

jobs:
  test-stream:
    runs-on: ubuntu-latest
    steps:
      - name: Install ffmpeg + jq
        run: sudo apt-get update && sudo apt-get install -y ffmpeg jq curl

      - name: Find ONLY Galei Israel - not Zahal
        run: |
          curl -s "https://de1.api.radio-browser.info/json/stations/bycountry/Israel?hidebroken=true&order=votes&reverse=true&limit=200" -o all.json
          echo "=== ALL Galei - without Zahal ==="
          jq -r '.[] | select(.name | test("galei|גלי|galey"; "i")) | select(.name | test("zahal|tzahal|צה"; "i") | not) | "\(.name) | \(.url_resolved)"' all.json
          echo "=== 94fm ==="
          jq -r '.[] | select(.name | test("94fm"; "i")) | "\(.name) | \(.url_resolved)"' all.json

      - name: Test Galei Israel only
        run: |
          curl -s "https://de1.api.radio-browser.info/json/stations/bycountry/Israel?hidebroken=true&order=votes&reverse=true&limit=200" -o all.json
          URL=$(jq -r '[.[] | select(.name | test("galei|גלי|galey|94fm"; "i")) | select(.name | test("zahal|tzahal|צה"; "i") | not)][0].url_resolved // empty' all.json)
          echo "FOUND GLY: [$URL]"
          if [ -z "$URL" ] || [ "$URL" = "null" ]; then echo "❌ לא מצא גלי ישראל - תשלח צילום של השלב הקודם"; exit 0; fi
          ffmpeg -y -timeout 15000000 -i "$URL" -t 10 -vn -acodec libmp3lame -ab 64k test_gly.mp3 || echo "FFMPEG FAILED"
          ls -lh test_gly.mp3
          ffprobe test_gly.mp3 2>&1 | grep Duration
          test -s test_gly.mp3 && echo "✅ SUCCESS - גלי ישראל עובד!" || echo "❌ EMPTY"
