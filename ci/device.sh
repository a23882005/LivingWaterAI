#!/usr/bin/env bash
set -euo pipefail
d="$PWD/evidence"
mkdir -p "$d"
apk="$RUNNER_TEMP/pinned02/probe.apk"
sha256sum "$apk" > "$d/apk.sha256"
adb shell svc wifi disable
adb shell svc data disable
adb install "$apk" | tee "$d/install.txt"
grep -Fx Success "$d/install.txt"
adb shell am force-stop test.offline.pinned02
adb shell am start -W -n test.offline.pinned02/.Main | tee "$d/cold-start.txt"
grep -q 'Status: ok' "$d/cold-start.txt"
adb shell dumpsys webviewupdate > "$d/webview.txt"
for attempt in {1..40}; do
  adb shell uiautomator dump /sdcard/probe.xml >/dev/null && adb pull /sdcard/probe.xml "$d/screen.xml" >/dev/null
  if python ci/read_screen.py "$d/screen.xml" > "$d/result.json"; then
    adb exec-out screencap -p > "$d/screen.png"
    cat "$d/result.json"
    exit 0
  fi
  sleep 2
done
adb exec-out screencap -p > "$d/screen.png"
exit 1
