#!/usr/bin/env bash
set -euo pipefail
src=$PWD
B="$ANDROID_HOME/build-tools/35.0.0"
J="$ANDROID_HOME/platforms/android-35/android.jar"
out="$RUNNER_TEMP/pinned02"
mkdir -p "$out"/{assets,classes,dex}
cd "$out"
test "$(git hash-object "$src/family_menu02.py")" = 29f53dd99cb46a8edae24601e31d06c4c607ce2d
test "$(git hash-object "$src/family_conversation_lease.py")" = b5cce47a13628ab273cfda9d85e204e47eac53ba
wheel=sqlite3-1.0.0-cp312-cp312-pyodide_2024_0_wasm32.whl
curl --retry 3 -fsSL https://registry.npmjs.org/pyodide/-/pyodide-0.27.7.tgz -o runtime.tgz
curl --retry 3 -fsSL "https://cdn.jsdelivr.net/pyodide/v0.27.7/full/$wheel" -o "assets/$wheel"
echo '89d5d952675eb08e11286e52c7238f1248ce71726e896db9703e73bef23dc343  runtime.tgz' | sha256sum -c -
echo "43061928762b03482676a1e11dcef99a003148e59fe914b6a3e41180c382cfc3  assets/$wheel" | sha256sum -c -
tar xzf runtime.tgz
cp package/{pyodide.js,pyodide.asm.js,pyodide.asm.wasm,python_stdlib.zip,pyodide-lock.json} assets/
cp "$src"/{family_menu02.py,family_conversation_lease.py,probe.py,index.html} assets/
javac -source 8 -target 8 -bootclasspath "$J" -d classes "$src/Main.java"
"$B/d8" --min-api 24 --lib "$J" --output dex classes/test/offline/pinned02/*.class
"$B/aapt2" link -I "$J" --manifest "$src/AndroidManifest.xml" -A assets -o base.apk
(cd dex && zip -q -0 ../base.apk classes.dex)
"$B/zipalign" -f 4 base.apk aligned.apk
keytool -genkeypair -noprompt -storetype PKCS12 -keystore test.p12 -storepass probe-only -alias probe -keyalg RSA -keysize 2048 -validity 7 -dname CN=IsolatedProbe
"$B/apksigner" sign --ks test.p12 --ks-pass pass:probe-only --out probe.apk aligned.apk
"$B/apksigner" verify --verbose probe.apk
"$B/aapt" dump permissions probe.apk > permissions.txt
! grep -q 'uses-permission' permissions.txt || exit 1
sha256sum probe.apk
