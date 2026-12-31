#!/bin/bash
# Checks the native Android code without an Android SDK: compiles it for real, checks the resources and the manifest, finds
# calls that are too new for the oldest supported Android, and runs the unit tests on Android 16 framework code.
#
#   scripts/check-android.sh [--no-tests] [test class …]      prints OK, or the errors (exit status 1)
#   KEEP=1 scripts/check-android.sh                         keeps the work folder (classes, full test log) in the cache
#
# Uses only openly licensed files from Maven Central, Google's Maven repository and AOSP, each pinned below by its sha256; no
# sdkmanager, no SDK licence. Needs JDK 21, python3, curl, unzip and `npm ci` (for @capacitor/android). The first run downloads about
# 515 MB (265 MB with --no-tests) to ~/.cache/unidentified-dev/android; later runs work offline.
# What it is not: a Gradle build. Packaging, dexing, signing, Android lint and everything a real phone does differently remain.
set -u
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd); and=$root/android; src=$and/app/src
cache=${UNIDENTIFIED_ANDROID_CACHE:-$HOME/.cache/unidentified-dev/android}; dl=$cache/dl
capacitor=$root/node_modules/@capacitor/android/capacitor
tests=1; [ "${1:-}" = --no-tests ] && { tests=0; shift; }

fail() { echo "FAILED: $*" >&2; exit 1; }
say() { echo "== $*"; }

# ---------- tools ----------
# version 21 where there is one, as in Gradle; the compiler and the test framework do not follow every newer one at once
jdk=
for d in "${JAVA_HOME:-/none}" /usr/lib/jvm/*21* "$(dirname "$(dirname "$(readlink -f "$(command -v javac || echo /none/bin/javac)")")")"; do
  v=$("$d/bin/javac" -version 2>/dev/null | sed 's/[^0-9]*\([0-9]*\).*/\1/')
  [ "${v:-0}" = 21 ] && { jdk=$d; break; }; [ "${v:-0}" -gt 21 ] && [ -z "$jdk" ] && jdk=$d
done
[ -n "$jdk" ] || fail "no JDK found (needs version 21 or later, set JAVA_HOME)"
java=$jdk/bin/java; javac=$jdk/bin/javac
for t in curl unzip sha256sum base64 flock python3; do command -v $t >/dev/null || fail "$t is missing"; done
[ "$(uname -sm)" = "Linux x86_64" ] || fail "the pinned aapt2 is for Linux on x86-64"
[ -d "$capacitor" ] || fail "@capacitor/android is missing: run npm ci"

# ---------- downloads ----------
# fetch <sha256> <url> <file> [base64]: keeps nothing that does not match
fetch() {
  [ -f "$3" ] && echo "$1  $3" | sha256sum -c --status && return
  echo "   $(basename "$3")"
  curl -fsSL --proto '=https' --retry 3 -o "$3.part" "$2" || fail "download of $2"
  if [ "${4:-}" = base64 ]; then base64 -d "$3.part" > "$3.dec" && mv "$3.dec" "$3.part"; fi
  echo "$1  $3.part" | sha256sum -c --status || { rm -f "$3.part"; fail "checksum of $2 is not the recorded one"; }
  mv "$3.part" "$3"
}
fetch_maven() {   # reads "<sha256> <path in the repository>"
  local sum path repo
  while read -r sum path; do
    [ -n "$sum" ] || continue
    case $path in androidx/*|com/android/*) repo=https://dl.google.com/dl/android/maven2 ;; *) repo=https://repo1.maven.org/maven2 ;; esac
    fetch "$sum" "$repo/$path" "$dl/$(basename "$path")" || exit 1
  done
}
files() { while read -r sum path; do [ -n "$sum" ] && basename "$path"; done; }
aars() { files | grep '\.aar$' | sed 's/\.aar$//'; }
# class path of a pin list: the jars, and classes.jar out of the archives
classpath() { local f; while read -r f; do case $f in *.aar) [ -f "$base/lib/${f%.aar}/classes.jar" ] && printf '%s:' "$base/lib/${f%.aar}/classes.jar" ;; *) printf '%s:' "$dl/$f" ;; esac; done < <(files); }

main() {
say "names shared with the page"
python3 -I "$root/scripts/check-bridge.py" android || fail "the page and the plugin do not agree"
mkdir -p "$dl" "$cache/api" || exit 1
exec 9>"$cache/lock"; flock 9          # several working copies share the cache
say "downloads"
{ pins_tools; pins_app; } | fetch_maven || exit 1
if [ $tests = 1 ]; then pins_test | fetch_maven || exit 1; fi
# API signatures, from the tree of the Android 16 release ("main" has an older file for 36)
while read -r level sum; do
  fetch "$sum" "https://android.googlesource.com/platform/prebuilts/sdk/+/3b7daadc4e54d51439e5ae9b4dbd96cda8b6104e/$level/public/api/android.txt?format=TEXT" "$cache/api/$level.txt" base64 || exit 1
done < <(pins_api)

# ---------- do the pins still describe the project? ----------
gradle() { sed -n "s/^ *$1 *= *'\{0,1\}\([^' ]*\)'\{0,1\} *$/\1/p" "$and/variables.gradle"; }
stale=0
pinned() { { pins_tools; pins_app; pins_test; } | grep -q "/$2/$1/" || { echo "error: $2 is $1 in Gradle, but another version is pinned in this script"; stale=1; }; }
pinned "$(gradle androidxActivityVersion)" activity; pinned "$(gradle androidxAppCompatVersion)" appcompat; pinned "$(gradle androidxCoordinatorLayoutVersion)" coordinatorlayout
pinned "$(gradle androidxCoreVersion)" core; pinned "$(gradle androidxFragmentVersion)" fragment; pinned "$(gradle coreSplashScreenVersion)" core-splashscreen
pinned "$(gradle androidxWebkitVersion)" webkit; pinned "$(gradle cordovaAndroidVersion)" framework; pinned "$(gradle junitVersion)" junit
pinned "$(sed -n "s/.*kotlin-gradle-plugin:\([0-9.]*\).*/\1/p" "$and/build.gradle")" kotlin-compiler-embeddable
pinned "$(sed -n "s/.*org.robolectric:robolectric:\([0-9.]*\).*/\1/p" "$and/app/build.gradle")" robolectric
[ "$(gradle compileSdkVersion)" = 36 ] || { echo "error: this script checks against API 36, Gradle compiles against $(gradle compileSdkVersion)"; stale=1; }
grep -q '^distributionSha256Sum=[0-9a-f]\{64\}$' "$and/gradle/wrapper/gradle-wrapper.properties" || { echo "error: gradle-wrapper.properties has no distributionSha256Sum; Gradle publishes it as <distributionUrl>.sha256"; stale=1; }
[ $stale = 0 ] || fail "update the pins"
min=$(gradle minSdkVersion); target=$(gradle targetSdkVersion)

# ---------- parts that change rarely: libraries, platform, Capacitor ----------
platform=$dl/android-all-16-robolectric-13921718-2.jar; asm=$dl/asm-9.11.1.jar; helper=$and/tools/CheckAndroid.java
key=$({ cat "$0" "$helper"; find "$capacitor/src/main" -type f -print0 | sort -z | xargs -0 cat; } | sha256sum | cut -c1-16)
base=$cache/base-$key
if [ ! -d "$base" ]; then
  say "libraries and Capacitor"
  rm -rf "$cache"/base-*; tmp=$base; base=$cache/new-base; rm -rf "$base"; mkdir -p "$base/lib" "$base/res" "$base/gen" "$base/cap"
  unzip -qo "$dl/aapt2-8.13.0-13719691-linux.jar" aapt2 -d "$base" && chmod +x "$base/aapt2" || fail "aapt2"
  # every library reads its own R class by name at run time
  { pins_app; pins_test; } | aars | while read -r a; do
    [ -f "$dl/$a.aar" ] || continue
    mkdir "$base/lib/$a"; unzip -qo "$dl/$a.aar" -d "$base/lib/$a" || exit 1
    grep -o 'package="[^"]*"' "$base/lib/$a/AndroidManifest.xml" | head -1 | cut -d'"' -f2 >> "$base/packages"
    if [ -n "$(ls -A "$base/lib/$a/res" 2>/dev/null)" ]; then "$base/aapt2" compile --dir "$base/lib/$a/res" -o "$base/res/$a.zip" || exit 1; fi
  done || fail "unpacking the libraries"
  "$base/aapt2" compile --dir "$capacitor/src/main/res" -o "$base/res/~capacitor.zip" || fail "resources of Capacitor"
  "$java" -cp "$asm" "$helper" stub "$cache/api/36.txt" "$platform" "$base/platform.jar" || fail "platform stub"
  echo '<manifest package="com.getcapacitor.android"/>' > "$base/M.xml"
  "$base/aapt2" link -I "$platform" --manifest "$base/M.xml" --min-sdk-version "$min" --target-sdk-version "$target" --non-final-ids --java "$base/gen" --auto-add-overlay -o "$base/x.apk" $(printf ' -R %s' "$base"/res/*.zip) || fail "resources of Capacitor"
  # R is only borrowed here: the app's own link gives every resource its final number
  "$javac" -nowarn -proc:none -Xlint:none -source 21 -target 21 -cp "$base/platform.jar:$(pins_app | classpath)" -d "$base/cap" $(find "$capacitor/src/main/java" "$base/gen" -name '*.java') 2>&1 | grep -v '^Note:\|^warning: \[options\]\|^1 warning'
  [ -f "$base/cap/com/getcapacitor/Bridge.class" ] || fail "Capacitor does not compile"
  rm -rf "$base/cap/com/getcapacitor/android" "$base/gen" "$base/x.apk"
  sort -u -o "$base/packages" "$base/packages"; mv "$base" "$tmp"; base=$tmp
fi
flock -u 9

# ---------- the app ----------
work=$(mktemp -d "$cache/run.XXXXXX") || exit 1; [ -n "${KEEP:-}" ] || trap 'rm -rf "$work"' EXIT; mkdir "$work/app" "$work/gen" "$work/r"
libs=$(pins_app | classpath); libs=${libs%:}; stdlib=$dl/kotlin-stdlib-2.1.20.jar; bad=0

say "resources and manifest"
sed "s/\${applicationId}/com.alienmajik.unidentified/; s/<manifest /<manifest package=\"com.alienmajik.unidentified\" /" "$src/main/AndroidManifest.xml" > "$work/M.xml"
"$base/aapt2" compile --dir "$src/main/res" -o "$work/app.zip" &&
"$base/aapt2" link -I "$platform" --manifest "$work/M.xml" --min-sdk-version "$min" --target-sdk-version "$target" --non-final-ids --java "$work/gen" \
  --extra-packages "com.getcapacitor.android:$(paste -sd: "$base/packages")" --auto-add-overlay -o "$work/app.apk" $(printf ' -R %s' "$base"/res/*.zip) -R "$work/app.zip" > "$work/link" 2>&1 || { sed "s|$work/M.xml|AndroidManifest.xml|; s|$root/||" "$work/link"; fail "resources: see above"; }
"$javac" -nowarn -proc:none -Xlint:none -J-Xmx1200m -d "$work/r" $(find "$work/gen" -name '*.java') || fail "R classes"

say "Kotlin"
compiler=$({ pins_tools; pins_app; } | files | grep '^kotlin\|^trove4j\|^annotations-[0-9]*\.0\.0' | sed "s|^|$dl/|" | paste -sd:)
kotlinc() { "$java" -Xmx1200m -cp "$compiler" org.jetbrains.kotlin.cli.jvm.K2JVMCompiler -no-stdlib -no-reflect -jvm-target 21 "$@" 2>&1 | sed "s|$root/||"; return "${PIPESTATUS[0]}"; }
kotlinc -Xreport-all-warnings -cp "$base/platform.jar:$work/r:$base/cap:$stdlib:$libs" -d "$work/app" "$src/main/java" || fail "the Kotlin code does not compile"

say "classes and permissions in the manifest"
"$java" -cp "$asm" "$helper" manifest "$work/M.xml" com.alienmajik.unidentified "$cache/api/36.txt" "$work/app" "$base/cap" "$base/platform.jar" $(echo "$libs" | tr : ' ') || bad=1
for p in $(grep -rho 'Manifest\.permission\.[A-Z_]*' "$src/main/java" | sort -u); do
  grep -q "\"android.permission.${p##*.}\"" "$work/M.xml" || { echo "error: the code uses $p, which the manifest does not declare"; bad=1; }
done
# these are needed without being named, and without them a call fails only on a phone, where the service goes on without it
while read -r call p; do
  ! grep -rqF -- "$call" "$src/main/java" || grep -q "\"android.permission.$p\"" "$work/M.xml" || { echo "error: the code uses $call, which needs the permission $p in the manifest"; bad=1; }
done <<'EOF'
startForeground( FOREGROUND_SERVICE
FOREGROUND_SERVICE_TYPE_LOCATION FOREGROUND_SERVICE_LOCATION
newWakeLock WAKE_LOCK
VibrationEffect VIBRATE
connectionInfo ACCESS_WIFI_STATE
EOF
grep -q 'CellCaptureService"[^>]*android:foregroundServiceType="location"' "$work/M.xml" || { echo "error: CellCaptureService runs in the foreground with the type location, the manifest does not say so"; bad=1; }

say "API levels"
"$java" -cp "$asm" "$helper" since "$min" $(pins_api | while read -r l s; do echo "$l=$cache/api/$l.txt"; done) -- "$work/app" "$work/r" "$base/cap" "$stdlib" $(echo "$libs" | tr : ' ') || bad=1
[ $bad = 0 ] || fail "see the errors above"
[ $tests = 1 ] || { echo "OK (compiled; tests not run)"; exit 0; }

# ---------- unit tests, on the real framework code of Android 16 (Robolectric) ----------
say "tests"
mkdir "$work/tests" "$work/assets"; tlibs=$(pins_test | grep -v android-all | classpath); tlibs=${tlibs%:}   # Robolectric loads that one itself
kotlinc -Xfriend-paths="$work/app" -cp "$work/app:$base/platform.jar:$work/r:$base/cap:$stdlib:$libs:$tlibs" -d "$work/tests" "$src/test/java/com/alienmajik" || fail "the tests do not compile"
# what `npx cap sync` puts into the app; the page itself is tested by scripts/smoke.js
cp "$root/capacitor.config.json" "$work/assets/"; echo '[]' > "$work/assets/capacitor.plugins.json"; mkdir "$work/assets/public"; echo '<html></html>' > "$work/assets/public/index.html"
cp "$capacitor/src/main/assets/native-bridge.js" "$work/assets/"
cp "$src"/test/resources/* "$work/tests/"; mkdir -p "$work/tests/com/android/tools"
printf '%s\n' "android_merged_manifest=$work/M.xml" "android_resource_apk=$work/app.apk" "android_merged_assets=$work/assets" "android_custom_package=com.alienmajik.unidentified" > "$work/tests/com/android/tools/test_config.properties"
[ $# -gt 0 ] || set -- $(cd "$work/tests" && find . -name '*Test.class' | sed 's|^\./||; s|/|.|g; s|\.class$||' | sort)
# the full platform jar goes last: the tests need code, not the public stubs, and the libraries must win over its copies of them
if "$java" -Xmx1500m -Djava.io.tmpdir="$work" -Drobolectric.offline=true -Drobolectric.dependency.dir="$dl" -Drobolectric.logging.enabled=false \
  -cp "$work/tests:$work/app:$work/r:$base/cap:$asm:$tlibs:$stdlib:$libs:$platform" org.junit.runner.JUnitCore "$@" > "$work/log" 2>&1; then grep '^OK' "$work/log"
else
  grep -v '^WARNING\|Intent = Intent \|^[[:space:]]*at \(org\.junit\|java\.\|jdk\.\|org\.robolectric\|android\.\|com\.android\.\|androidx\.\)\|^[[:space:]]*\.\.\. ' "$work/log" | grep . | cut -c1-400 | tail -150
  fail "tests"
fi
}

# ---------- pinned files: sha256 and path in the Maven repository ----------
# compiler, platform (Apache-2.0, as all of AOSP), resource compiler, class file reader
pins_tools() { cat <<'EOF'
c54a00718c8c0e3ee858bf42771c7f401c5e3c1738861e18e9536371042fa1b3 org/jetbrains/kotlin/kotlin-compiler-embeddable/2.1.20/kotlin-compiler-embeddable-2.1.20.jar
1bcc74e8ce84e2c25eaafde10f1248349cce3062b6e36978cbeec610db1e930a org/jetbrains/kotlin/kotlin-stdlib/2.1.20/kotlin-stdlib-2.1.20.jar
ae4397fbb3aa2a1ada09290e753bba99a4114548977c3115526b9958f4cb1a04 org/jetbrains/kotlin/kotlin-script-runtime/2.1.20/kotlin-script-runtime-2.1.20.jar
3277ac102ae17aad10a55abec75ff5696c8d109790396434b496e75087854203 org/jetbrains/kotlin/kotlin-reflect/1.6.10/kotlin-reflect-1.6.10.jar
d9e83df1d847a201ba3c016a786ced091be9503997d09f6a9cf1796ee489f374 org/jetbrains/kotlin/kotlin-daemon-embeddable/2.1.20/kotlin-daemon-embeddable-2.1.20.jar
c5fd725bffab51846bf3c77db1383c60aaaebfe1b7fe2f00d23fe1b7df0a439d org/jetbrains/intellij/deps/trove4j/1.0.20200330/trove4j-1.0.20200330.jar
9860906a1937490bf5f3b06d2f0e10ef451e65b95b269f22daf68a3d1f5065c5 org/jetbrains/kotlinx/kotlinx-coroutines-core-jvm/1.8.0/kotlinx-coroutines-core-jvm-1.8.0.jar
ead18e465e8a4c2b93a59d7d7a68c1830f3cd8f1b6bcdfd96f45d658ba979ce3 org/robolectric/android-all/16-robolectric-13921718-2/android-all-16-robolectric-13921718-2.jar
c1aebd96a144313da65de675cc1f59041b41a52e844228d311bb580ed830b0d9 com/android/tools/build/aapt2/8.13.0-13719691/aapt2-8.13.0-13719691-linux.jar
ae4e6e10d59d0a1500317764b21881ad883f8550e33c66e6142f7032c6fb566c org/ow2/asm/asm/9.11.1/asm-9.11.1.jar
EOF
}
# what the app and Capacitor are compiled against: the versions of android/variables.gradle and what Gradle would resolve for them
pins_app() { cat <<'EOF'
26726186b34f90b0fe55bbf0ebbf640ade99915bc35f4cb0153ddcf751499bd3 androidx/activity/activity/1.11.0/activity-1.11.0.aar
fa5e67ffcc52a0413f4b39c2737b43c1ba6c6975b4bd4a4ea8627549e766285b androidx/annotation/annotation/1.8.1/annotation-1.8.1.jar
6bd4c7c7476f8260cd3bdbb81183583e93fc9f790c27dea7dc314181cbf87aa0 androidx/annotation/annotation-experimental/1.4.1/annotation-experimental-1.4.1.aar
9aab326d9492800991854360ac248f493ce7f7c3183519309b78ace9e240f6f6 androidx/annotation/annotation-jvm/1.8.1/annotation-jvm-1.8.1.jar
2ad334a323b28046e89b738c77d184cb3dcca32a551ab048851b2fda23a3ba26 androidx/appcompat/appcompat/1.7.1/appcompat-1.7.1.aar
8e2db31224ca53b108c784da2b361959062716d416b210cfef3d5a3828306df0 androidx/appcompat/appcompat-resources/1.7.1/appcompat-resources-1.7.1.aar
65308a06b1c00ee186cb9e19321383f043b993813f1522c47f4a3e3303bdba41 androidx/arch/core/core-common/2.2.0/core-common-2.2.0.jar
a1be5e0caa2b07623862af6ae21b3ab0718123245184d0e30dea81b53f990a47 androidx/arch/core/core-runtime/2.2.0/core-runtime-2.2.0.aar
28ccf80e14a1144710ab3af69fb7ca8037d938a07ee4dcdbc325b6c6c09c549c androidx/collection/collection/1.4.2/collection-1.4.2.jar
984ce9bd780055eafb8a105aca3f514686bf7b1b6272ec7c645a98ce40fc7db4 androidx/collection/collection-jvm/1.4.2/collection-jvm-1.4.2.jar
0ce067c514a0d1049d1bebdf709e344ed3266fe9744275682937cdcb13334e9e androidx/concurrent/concurrent-futures/1.1.0/concurrent-futures-1.1.0.jar
3041e69a1784a7e0994d89256b5b545dda81b565bc0a60b27ec0595d923e0ed8 androidx/coordinatorlayout/coordinatorlayout/1.3.0/coordinatorlayout-1.3.0.aar
e1bd22bbcf5cee3a992dedb7d2d3c3b31c9f761c01e56d00ea443c8aaa981182 androidx/core/core/1.17.0/core-1.17.0.aar
4d23190b8623b8abb3c5247a0a7727eca347062d026335c427a09e82711b15f8 androidx/core/core-ktx/1.17.0/core-ktx-1.17.0.aar
5ace865c4eb7e0f24369790d2c76eddafd0dbb1ebea3288f55c18d9605ea0ee0 androidx/core/core-splashscreen/1.2.0/core-splashscreen-1.2.0.aar
dc1b678d58ebcf2bfa1587be68ff826694ce3d221251b9ef30d4d4b36297e6de androidx/core/core-viewtree/1.0.0/core-viewtree-1.0.0.aar
a81c8fe78815fa47df5b749deb52727ad11f9397da58b16017f4eb2c11e28564 androidx/cursoradapter/cursoradapter/1.0.0/cursoradapter-1.0.0.aar
20e5b8f6526a34595a604f56718da81167c0b40a7a94a57daa355663f2594df2 androidx/customview/customview/1.0.0/customview-1.0.0.aar
9402442cdc5a43cf62fb14f8cf98c63342d4d9d9b805c8033c6cf7e802749ac1 androidx/drawerlayout/drawerlayout/1.0.0/drawerlayout-1.0.0.aar
2bf23818b23a996ddaa1b5fd5bb32129daff6bbb2dce15166e2fccdd2010b1a5 androidx/emoji2/emoji2/1.3.0/emoji2-1.3.0.aar
7ffa4d464d9db259fca0cdb50fbd4ab63d6872bcda59468b9f7555504c7d5ac4 androidx/emoji2/emoji2-views-helper/1.2.0/emoji2-views-helper-1.2.0.aar
12de5b89ab6641c1d8da82b63dc816652622b06d2781b949b6fbd2dff9fac492 androidx/fragment/fragment/1.8.9/fragment-1.8.9.aar
33193135a64fe21fa2c35eec6688f1a76e512606c0fc83dc1b689e37add7732a androidx/interpolator/interpolator/1.0.0/interpolator-1.0.0.aar
f34831b6c71cd844e1d35d1be49d5e79447c5ab856346531b1e8676fda7374b1 androidx/lifecycle/lifecycle-common/2.6.2/lifecycle-common-2.6.2.jar
c82609ced8c498f0a701a30fb6771bb7480860daee84d82e0a81ee86edf7ba39 androidx/lifecycle/lifecycle-livedata/2.0.0/lifecycle-livedata-2.0.0.aar
2256780a3cff4a1e57fbb3d442557c17dc363ab8af105bcaf5261d8e2d5db949 androidx/lifecycle/lifecycle-livedata-core/2.6.1/lifecycle-livedata-core-2.6.1.aar
db649b3efa24e31052145310b002db91da346b3f89c093ec38c3046db45e794e androidx/lifecycle/lifecycle-process/2.4.1/lifecycle-process-2.4.1.aar
4867fd5279742fba8388821930cb2affe06d81a52814e7e41e70392ea0ef887c androidx/lifecycle/lifecycle-runtime/2.6.2/lifecycle-runtime-2.6.2.aar
e4ff4338999e1c6c9c724719f5d4aa7dd61bf6f545d5256a27a9d375df9f2330 androidx/lifecycle/lifecycle-viewmodel/2.6.1/lifecycle-viewmodel-2.6.1.aar
c82f89221adbe19df7c7adbab63f4ecc857fc746e3c9494256ab8fa5c20491b2 androidx/lifecycle/lifecycle-viewmodel-savedstate/2.6.1/lifecycle-viewmodel-savedstate-2.6.1.aar
11f735cb3b55c458d470bed9e25254375b518b4b1bad6926783a7026db0f5025 androidx/loader/loader/1.0.0/loader-1.0.0.aar
d502141fcce902430f62b674c32aecd0f75262e7ee2cd15c74adb617cd13130a androidx/profileinstaller/profileinstaller/1.4.0/profileinstaller-1.4.0.aar
8cff870ec6fb31db48a52f4a792335b4bf8de07e03bd37823181526433ccd5cb androidx/resourceinspection/resourceinspection-annotation/1.0.1/resourceinspection-annotation-1.0.1.jar
21a7d4bcf6bdb94ad7b9283801529300b4fbb8808ca4f191e0cdce6fd8e4705a androidx/savedstate/savedstate/1.2.1/savedstate-1.2.1.aar
e0a6329a371262fe4c450372b70fdaf33b769ef6917094723787cfce896b1dd3 androidx/startup/startup-runtime/1.1.1/startup-runtime-1.1.1.aar
6faa90390d1fdbf0adb9a99bf99de67b94c6c6f35aea9510593a9d17973736a2 androidx/tracing/tracing/1.2.0/tracing-1.2.0.aar
46fd633ac01b49b7fcabc263bf098c5a8b9e9a69774d234edcca04fb02df8e26 androidx/vectordrawable/vectordrawable/1.1.0/vectordrawable-1.1.0.aar
76da2c502371d9c38054df5e2b248d00da87809ed058f3363eae87ce5e2403f8 androidx/vectordrawable/vectordrawable-animated/1.1.0/vectordrawable-animated-1.1.0.aar
57e8d93260d18d5b9007c9eed3c64ad159de90c8609ebfc74a347cbd514535a4 androidx/versionedparcelable/versionedparcelable/1.1.1/versionedparcelable-1.1.1.aar
147af4e14a1984010d8f155e5e19d781f03c1d70dfed02a8e0d18428b8fc8682 androidx/viewpager/viewpager/1.0.0/viewpager-1.0.0.aar
265604786ea1c9679e3f860f7f13072375c141f46db9092ed8ef5ecd599a516d androidx/webkit/webkit/1.14.0/webkit-1.14.0.aar
e4ad7607e5c0477c6f890ef26a49cb8d1bb4dffb650bab4502afee64644e3069 com/google/guava/listenablefuture/1.0/listenablefuture-1.0.jar
ec4176f4fc47f4cf1c3202df31cd77f81809dfcdfc22a5d2a3939cab14dbfe4f org/apache/cordova/framework/14.0.1/framework-14.0.1.aar
7b0f19724082cbfcbc66e5abea2b9bc92cf08a1ea11e191933ed43801eb3cd05 org/jetbrains/annotations/23.0.0/annotations-23.0.0.jar
d0c2365e2437ef70f34586d50f055743f79716bcfe65e4bc7239cdd2669ef7c5 org/jetbrains/kotlin/kotlin-stdlib-common/1.8.22/kotlin-stdlib-common-1.8.22.jar
3fdc0eed5bc4b83ee9622774520a2db25470370eacd1581cac1e37704f095b00 org/jetbrains/kotlinx/kotlinx-coroutines-android/1.6.4/kotlinx-coroutines-android-1.6.4.jar
f3d4f5de1c391bbcc20f3b3435ccbac013521e76b6902d7d59635ec15c1f797e org/jetbrains/kotlinx/kotlinx-coroutines-core-jvm/1.8.1/kotlinx-coroutines-core-jvm-1.8.1.jar
1fad6e6be7557781e4d33729d49ae1cdc8fdda6fe477bb0cc68ce351eafdfbab org/jspecify/jspecify/1.0.0/jspecify-1.0.0.jar
EOF
}
# Robolectric and JUnit
pins_test() { cat <<'EOF'
1dbb8f78966631f0483b7e625f279c3b33931de573660645fb2c41d130732a9b org/robolectric/android-all-instrumented/16-robolectric-13921718-2-i7/android-all-instrumented-16-robolectric-13921718-2-i7.jar
243a64470fda0e86a6fddeb0af4c7aa9426ce84e68cbfe18d75ee5da4b7e0b92 com/almworks/sqlite4java/sqlite4java/1.0.392/sqlite4java-1.0.392.jar
6c61a11420a5cddf3313888e9d335d5eedfbeb9a8da26591470fbfe61f5bf859 com/google/auto/value/auto-value-annotations/1.11.1/auto-value-annotations-1.11.1.jar
4667724877f1d37a689202da191e23efa7657c62eef93ccdac406eccfe5cdd0a com/google/errorprone/error_prone_annotations/2.50.0/error_prone_annotations-2.50.0.jar
cbfc3906b19b8f55dd7cfd6dfe0aa4532e834250d7f080bd8d211a3e246b59cb com/google/guava/failureaccess/1.0.3/failureaccess-1.0.3.jar
b530942257fb935f8b2cfaa5f8eb5bd59c555fd8e8d01b8ce98912e077ea606c com/google/guava/guava/33.7.2-jre/guava-33.7.2-jre.jar
b372a037d4230aa57fbeffdef30fd6123f9c0c2db85d0aced00c91b974f33f99 com/google/guava/listenablefuture/9999.0-empty-to-avoid-conflict-with-guava/listenablefuture-9999.0-empty-to-avoid-conflict-with-guava.jar
84d3a150518485f8140ea99b8a985656749629f6433c92b80c75b36aba3b099b com/google/j2objc/j2objc-annotations/3.1/j2objc-annotations-3.1.jar
28b292e60d0d00c496bae88a15b2615f89f781be13670aeac9dc90f189570e07 com/ibm/icu/icu4j/79.1/icu4j-79.1.jar
e04ba5195bcd555dc95650f7cc614d151e4bcd52d29a10b8aa2197f3ab89ab9b javax/annotation/javax.annotation-api/1.3.2/javax.annotation-api-1.3.2.jar
91c77044a50c481636c32d916fd89c9118a72195390452c81065080f957de7ff javax/inject/javax.inject/1/javax.inject-1.jar
8e495b634469d64fb8acfa3495a065cbacc8a0fff55ce1e31007be4c16dc57d3 junit/junit/4.13.2/junit-4.13.2.jar
2af190b300cbb0b35e248ccf5f4a06b6072030aeb3da7a98ec73abe5b4cb371f org/bouncycastle/bcprov-jdk18on/1.86/bcprov-jdk18on-1.86.jar
4022024808c54211275c7d58ed81e4e13ed8ba170351588cba19f6b947478668 org/conscrypt/conscrypt-openjdk-uber/2.8.0/conscrypt-openjdk-uber-2.8.0.jar
66fdef91e9739348df7a096aa384a5685f4e875584cce89386a7a47251c4d8e9 org/hamcrest/hamcrest-core/1.3/hamcrest-core-1.3.jar
070d75f261fe4c5b8202508366715f7f2d4660f88c8ef7e6d3575e48c9683b66 org/jspecify/jspecify/1.0.1/jspecify-1.0.1.jar
6a5095ec53726156a78b2cd2efd45bc4e877754eca7c234f61224a53d6bfa661 org/ow2/asm/asm-commons/9.11.1/asm-commons-9.11.1.jar
2b15c3c1b288a9fad3bb2cd6d988ba9521554914ed1f2a2029141fa3f483154a org/ow2/asm/asm-tree/9.11.1/asm-tree-9.11.1.jar
1ed14d1d099dd083042a70e70babc0f03874fd56167094e3f430527dc6035773 org/robolectric/annotations/4.18.1/annotations-4.18.1.jar
6a0914eee6f23c7eed95890c325a74ca79743f7abfa72f5b2051255158bbee0d org/robolectric/junit/4.18.1/junit-4.18.1.jar
fc65221504669f0f3de0c646da026d0108b49689045763bfb71a26d9daa5ba6c org/robolectric/nativeruntime/4.18.1/nativeruntime-4.18.1.jar
10b0c220c058458b52387d30f2790a66c597ad3e47e7bfbcff32993d5f3fa81c org/robolectric/pluginapi/4.18.1/pluginapi-4.18.1.jar
eab00f15e1a9215136590199ca103f867ff13c818b636da175c898b3772633af org/robolectric/plugins-maven-dependency-resolver/4.18.1/plugins-maven-dependency-resolver-4.18.1.jar
7e89f0eb99c24ca0ecdd22e8930f71e7f133205f7fab8a33908fcaadd02997aa org/robolectric/resources/4.18.1/resources-4.18.1.jar
218fcb25bc9629262c157ea44af196d33b963ef15966d28fc87513bcdd7fb8b4 org/robolectric/robolectric/4.18.1/robolectric-4.18.1.jar
5e883c877e04c48b155b2147ce1602e695c87be30b8e25d8687b9a3806f48bb5 org/robolectric/sandbox/4.18.1/sandbox-4.18.1.jar
80bb9d40a46676943718c59a2d66e6244b334259a051941c4e94c7ad98f6cab6 org/robolectric/shadowapi/4.18.1/shadowapi-4.18.1.jar
61ff68ef6a7d067538839cb0fb47fda18f3d7755312462ab33107bbc5c82ec33 org/robolectric/shadows-framework/4.18.1/shadows-framework-4.18.1.jar
88b0c34a5d1cd53fab538fd9c94208cf2361c960625a142726dfede05fea636b org/robolectric/utils/4.18.1/utils-4.18.1.jar
f80de68e0f8538b6204576af42eeea9e6806426dcf313558d7df16d4cabc4f41 org/robolectric/utils-reflector/4.18.1/utils-reflector-4.18.1.jar
2e194eba45a67dee19a4e272f4a04b18de8054e9f598b094382f6dae0b0e4b5e org/yaml/snakeyaml/2.7/snakeyaml-2.7.jar
56cb7496a06d9f2dca7d3ff76c50a8a30bd18e00a24a3b267d5a31437b278e67 androidx/test/monitor/1.8.0/monitor-1.8.0.aar
5ff62326b49c308c1d060466ae3cf4aa0e3deaf9295f077a6886048dda3e9b14 androidx/test/espresso/espresso-idling-resource/3.7.0/espresso-idling-resource-3.7.0.aar
EOF
}
# API signature files: level and sha256 of the decoded text
pins_api() { cat <<'EOF'
24 8ace7de7fb51919e5d3ef3c90e35333416220d7d50323c8ed55b5da6a42eb6c5
25 6967ddb19c252029dfced2bb958979a7acffac66ef227a555e58f961783d7118
26 86f8893d69eb09e1a880c2551b2e554867f8ecf1202f724226651e9dba79336b
27 a796a414778d874540c883a653d13e751824796256ac7d0f8aa124e1145bd20d
28 0b5b955ca79dedb7e4fcc4efc937188e866197b0d4d4943593c9b2a8af561fd7
29 2f889e659ac96e2a37de01ae8dd497995a8a599510993449bd0d5e2447534b63
30 0b3392ca959e5e230ceabfc66af360d1cd9dd2895fb723fe881d300228ab4860
31 e4c0068f3c356869adc8418ac083e2099ffc03d6038042fa144547f842b08855
32 a7a6e062b68acdb0a9faa09045bd06c38ca6f7ecb3a3c9aa6697394f51433355
33 51cccd84d6838f9178b6165944f2f605d8a9ab0bcaa42eeeec886ccd72536f6f
34 d2c8443f9f0153c8f931c89490040f2e99ec766f05b7296df964f0bf22e59470
35 c90c76f4aba36b78659643533aacb5028e3178258bb4a83f6de23d8b35a83f38
36 343e79ade62e51e8f8044b1443a7ea0a047e545ea3250a8c9db550b92b7f7ab2
EOF
}

main "$@"
