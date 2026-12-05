#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
: "${ANDROID_JAR:?set path to Android SDK android.jar}"
: "${BUILD_TOOLS:?set path to Android SDK build-tools directory}"
: "${SIGNING_KEYSTORE:?set path to the private release or pilot signing keystore}"
: "${SIGNING_ALIAS:?set signing alias}"
: "${APK_SIGN_PW:?supply keystore password as a secret environment variable}"
export APK_SIGN_PW
if grep -RqE '__PROJECT_[A-Z]+__|__PIN_[A-Z]+__' src assets; then
 echo 'Install the authorized local household configuration before building.' >&2
 exit 2
fi
mkdir -p output/classes output/dex
if command -v javac >/dev/null; then
 javac -source 8 -target 8 -bootclasspath "$ANDROID_JAR" -d output/classes $(find src -name '*.java')
else
 : "${ECJ_JAR:?set path to Eclipse compiler jar if javac unavailable}"
 java -jar "$ECJ_JAR" -source 8 -target 8 -proc:none -bootclasspath "$ANDROID_JAR" -d output/classes $(find src -name '*.java')
fi
"$BUILD_TOOLS/d8" --min-api 24 --lib "$ANDROID_JAR" --output output/dex $(find output/classes -name '*.class')
"$BUILD_TOOLS/aapt2" compile --no-crunch --dir res -o output/res.zip
"$BUILD_TOOLS/aapt2" link -I "$ANDROID_JAR" --manifest AndroidManifest.xml -A assets -o output/base.apk output/res.zip
(cd output/dex && zip -q -0 ../base.apk classes.dex)
"$BUILD_TOOLS/zipalign" -f -p 4 output/base.apk output/aligned.apk
"$BUILD_TOOLS/apksigner" sign --min-sdk-version 23 --v1-signing-enabled true --v2-signing-enabled true --v3-signing-enabled true --ks "$SIGNING_KEYSTORE" --ks-key-alias "$SIGNING_ALIAS" --ks-pass env:APK_SIGN_PW --out output/LivingWaterAI-Android-Pilot.apk output/aligned.apk
"$BUILD_TOOLS/apksigner" verify --verbose output/LivingWaterAI-Android-Pilot.apk
