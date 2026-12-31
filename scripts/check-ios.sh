#!/usr/bin/env bash
# Checks the iOS code without a Mac: that the Xcode project lists every file, that the Swift type-checks in the project's
# language mode against stand-ins for Apple's frameworks (scripts/ios-stubs), and that our own logic works on top of them.
# No text of the app may name another phone system, and no code a place outside the app's own folders. Also that the page for the iPhone app can be made without the location lookup
# and the texts about Android, and that the copy in ios/App/App/public, if there is one, is that page and nothing else.
#
#   scripts/check-ios.sh               everything (about 40 s; needs python3, node and podman or docker)
#   scripts/check-ios.sh --selftest    also damages copies of the code in known ways and expects each one to be noticed
#
# The compiler runs in a container without network. Get the image once: podman pull docker.io/library/swift:latest
# SWIFT_IMAGE names another image. Every declaration in the stand-ins is compared with a stored copy of Apple's
# documentation; `python3 scripts/ios-stubs/check.py refresh-docs` fetches that again.
#
# What this cannot show: anything about the real SDK that its documentation does not say, storyboards and assets, signing,
# and how iOS behaves. The "ios-check" workflow in codemagic.yaml builds with the real Xcode.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="${SWIFT_IMAGE:-docker.io/library/swift:latest}"
ENGINE="$(command -v podman || command -v docker || true)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

mode="$(sed -n 's/^.*SWIFT_VERSION = \([0-9]*\).*$/\1/p' "$ROOT/ios/App/App.xcodeproj/project.pbxproj" | sort -u)"
[[ "$mode" =~ ^[0-9]+$ ]] || { echo "project.pbxproj does not set one SWIFT_VERSION: '$mode'"; exit 1; }

# compile <copy of the repository>...: type-checks and tests each one, in one container
cat > "$WORK/compile.sh" <<'IN'
set -u
build() { swiftc -swift-version "$MODE" -parse-as-library -emit-module -emit-object -module-name "$1" -I . -o "$1.o" -emit-module-path "$1.swiftmodule" "stubs/$1.swift"; }
for dir in "$@"; do
  cd "/w/$dir" || exit 1
  ok=0
  { build UIKit && build WebKit && build CoreLocation && build CoreTelephony && build AudioToolbox && build UserNotifications && build Capacitor; } > log 2>&1 || ok=1
  # TMPDIR: the app empties its temporary folder, and the tests let it
  # a warning counts: most of them are errors in the next language mode
  [ $ok = 0 ] && { swiftc -swift-version "$MODE" -warnings-as-errors -parse-as-library -typecheck -module-name App -I . src/*.swift stubs/FoundationApple.swift > log 2>&1 || ok=1; }
  [ $ok = 0 ] && echo "types: ok, Swift $MODE language mode, $(swiftc --version 2>/dev/null | grep -o 'Swift version [0-9.]*' | head -1)" >> log
  [ $ok = 0 ] && [ -n "${LOGIC:-}" ] && { { swiftc -swift-version "$MODE" -parse-as-library -module-name App -I . src/*.swift stubs/FoundationApple.swift stubs/tests.swift ./*.o -o run > log2 2>&1 || { cat log2; false; }; } && mkdir -p tmp && HOME="/w/$dir/home" TMPDIR="/w/$dir/tmp" ./run; } >> log 2>&1 || { [ -n "${LOGIC:-}" ] && ok=1; }
  echo $ok > result
done
IN
compile() { "$ENGINE" run --rm --network none -e MODE="$mode" -e LOGIC="${LOGIC:-}" -v "$WORK:/w:z" "$IMAGE" bash /w/compile.sh "$@"; }
prepare() { mkdir -p "$WORK/$2/home"; ROOT="$1" python3 -I "$ROOT/scripts/ios-stubs/check.py" prepare "$WORK/$2/src" >/dev/null; cp -r "$1/scripts/ios-stubs" "$WORK/$2/stubs"; }

fail=0
python3 -I "$ROOT/scripts/ios-stubs/check.py" project || fail=1
python3 -I "$ROOT/scripts/ios-stubs/check.py" stubs || fail=1
python3 -I "$ROOT/scripts/check-bridge.py" ios || fail=1
{ node "$ROOT/scripts/store-www.js" "$WORK/www" >/dev/null && node "$ROOT/scripts/store-www.js" --check "$WORK/www" >/dev/null && echo "page: ok, without the location lookup and the texts about Android"; } || fail=1
if [ -d "$ROOT/ios/App/App/public" ]; then node "$ROOT/scripts/store-www.js" --check "$ROOT/ios/App/App/public" || fail=1; fi
if [ -z "$ENGINE" ]; then echo "types: NOT CHECKED, neither podman nor docker is installed"; exit 2; fi
if ! "$ENGINE" image inspect "$IMAGE" >/dev/null 2>&1; then echo "types: NOT CHECKED, no image $IMAGE (about 4 GB): $(basename "$ENGINE") pull $IMAGE"; exit 2; fi
prepare "$ROOT" main
LOGIC=1 compile main
sed "s#/w/main/src/#ios/App/App/#; s#^src/#ios/App/App/#" "$WORK/main/log"
[ "$(cat "$WORK/main/result")" = 0 ] || fail=1

if [ "${1:-}" = --selftest ]; then
  if [ $fail != 0 ]; then echo "selftest: skipped, the code itself does not pass"; exit 1; fi
  # name | who must notice (project, stubs, bridge, types, logic) | file | what to replace | with what (\n: a new line; " . " for " | ")
  cases=(
    'misspelt method|types|ios/App/App/LocationTrackPlugin.swift|manager.startMonitoringSignificantLocationChanges()|manager.startMonitoringSignificantLocationChange()'
    'optional used as a value|types|ios/App/App/AlertPlugin.swift|call.getString("title") ?? "Unidentified"|call.getString("title")'
    'wrong delegate signature|types|ios/App/App/LocationTrackPlugin.swift|didUpdateLocations locs: [CLLocation]|didUpdateLocations locs: [CLLocation]?'
    'UIKit off the main actor|types|ios/App/App/SceneDelegate.swift|guard let script = SceneDelegate.script(detail) else|_ = self?.window; guard let script = SceneDelegate.script(detail) else'
    'writing a read-only property|types|ios/App/App/RadioWatchPlugin.swift|out["data"] = data|out["data"] = data; info.dataServiceIdentifier = nil'
    'missing import|types|ios/App/App/RadioWatchPlugin.swift|import CoreTelephony|'
    'call that may throw, unmarked|types|ios/App/App/PrivateFiles.swift|try handle.write(contentsOf: lines)|handle.write(contentsOf: lines)'
    'plugin method without @objc|project|ios/App/App/CaptureAssistPlugin.swift|@objc func releaseFile|func releaseFile'
    'plugin method not announced|project|ios/App/App/AlertPlugin.swift|CAPPluginMethod(name: "cancel", returnType: CAPPluginReturnPromise),|'
    'source missing from the build phase|project|ios/App/App.xcodeproj/project.pbxproj|9582B6912FE993A80072D4E8 /* SharedInbox.swift in Sources */,|'
    'manifest missing from the group|project|ios/App/App.xcodeproj/project.pbxproj|9582B6922FE993A80072D4E8 /* PrivacyInfo.xcprivacy */,|'
    'undeclared required-reason API|project|ios/App/App/PrivateFiles.swift|import Foundation|import Foundation; let upTime = ProcessInfo.processInfo.systemUptime'
    'reason of another category|project|ios/App/App/PrivacyInfo.xcprivacy|CA92.1|DDA9.1'
    'collected data finer than in the document|project|ios/App/App/PrivacyInfo.xcprivacy|DataTypeCoarseLocation|DataTypePreciseLocation'
    'collected data the document does not name|project|docs/privacy.md|Data not linked to you . Coarse location; purpose: app functionality|Data not linked to you . None'
    'collected data linked to the user in the document only|project|docs/privacy.md|Data linked to you . None|Data linked to you . User ID; purpose: app functionality'
    'purpose Apple does not list|project|ios/App/App/PrivacyInfo.xcprivacy|PurposeAppFunctionality|PurposeAppFunctions'
    'collected data without an answer on tracking|project|ios/App/App/PrivacyInfo.xcprivacy|<key>NSPrivacyCollectedDataTypeTracking</key>|<key>NSPrivacyTracked</key>'
    'another phone system in a permission text|project|ios/App/App/Info.plist|Unidentified itself never uses the camera.|As in the ANDROID app, the camera is never used.'
    'another phone system in an alert|project|ios/App/App/AlertPlugin.swift|call.getString("title") ?? "Unidentified"|call.getString("title") ?? "Unidentified for Android"'
    'another phone system on the first screen|project|ios/App/App/Base.lproj/LaunchScreen.storyboard|<scenes>|<scenes><label text="Also on Google Play"/>'
    'a look at a system file|project|ios/App/App/PrivateFiles.swift|excludeFromBackup(url("radio.jsonl"))|excludeFromBackup(URL(fileURLWithPath: "/private/var/preferences/x.plist"))'
    'the same, one folder after the other|project|ios/App/App/PrivateFiles.swift|excludeFromBackup(url("radio.jsonl"))|excludeFromBackup(URL(fileURLWithPath: "/").appendingPathComponent("private"))'
    'a way up out of the app|project|ios/App/App/PrivateFiles.swift|url("radio.jsonl")|url("../../../../x")'
    'no camera string|project|ios/App/App/Info.plist|NSCameraUsageDescription|NSCameraUsage'
    'stand-in that echoes a wrong optional|stubs|scripts/ios-stubs/CoreTelephony.swift|open var dataServiceIdentifier: String? {|open var dataServiceIdentifier: String! {'
    'stand-in without @MainActor|stubs|scripts/ios-stubs/UIKit.swift|@MainActor open class UIWindow:|open class UIWindow:'
    'stand-in nobody checked|stubs|scripts/ios-stubs/CoreLocation.swift|open func requestAlwaysAuthorization()|open func requestTemporary() {}\n    open func requestAlwaysAuthorization()'
    'late position stored after switching off|logic|ios/App/App/LocationTrackPlugin.swift|guard enabled else { return }   // an update|// an update'
    'second file deletes the first|logic|ios/App/App/SharedInbox.swift|let id = UUID().uuidString|try? FileManager.default.removeItem(at: folder); let id = UUID().uuidString'
    'last screen visible in the app switcher|logic|ios/App/App/SceneDelegate.swift|window.addSubview(view)|_ = view'
    'radio alert readable on the lock screen|logic|ios/App/App/RadioWatchPlugin.swift|if !hidden.isEmpty {|if false {'
    'Documents folder open to computers|project|ios/App/App/Info.plist|<key>LSSupportsOpeningDocumentsInPlace</key>|<key>UIFileSharingEnabled</key><true/><key>LSSupportsOpeningDocumentsInPlace</key>'
    'invented Capacitor method|stubs|scripts/ios-stubs/Capacitor.swift|//= CAPPlugin.h . -(void)load;|//= CAPPlugin.h . -(void)loadAll;'
    'answer the page does not know|bridge|ios/App/App/RadioWatchPlugin.swift|["entries": RadioWatcher|["log": RadioWatcher'
    'plugin under another name|bridge|ios/App/App/LocationTrackPlugin.swift|jsName = "LocationTrack"|jsName = "Track"'
    'event the page does not know|bridge|ios/App/App/SceneDelegate.swift|unidentified:file|unidentified:opened'
    'Capacitor updated without its pin|project|ios/App/CapApp-SPM/Package.swift|exact: "8.6.0"|exact: "8.7.0"'
    'pin without a revision|project|ios/App/App.xcodeproj/project.xcworkspace/xcshareddata/swiftpm/Package.resolved|"revision" : "e9e932f7748d3b948bc47f5791c761ac5221ec6a",|'
    'newer iOS than supported|stubs|ios/App/App.xcodeproj/project.pbxproj|IPHONEOS_DEPLOYMENT_TARGET = 15.0|IPHONEOS_DEPLOYMENT_TARGET = 13.0'
  )
  missed=0; n=0; compiled=(); tested=()
  for c in "${cases[@]}"; do
    IFS='|' read -r name who file from to <<< "$c"
    n=$((n + 1)); copy="$WORK/copy$n"
    mkdir -p "$copy/scripts" "$copy/ios/App" "$copy/www" "$copy/docs"; cp "$ROOT/www/index.html" "$copy/www/"; cp "$ROOT/docs/privacy.md" "$copy/docs/"
    cp -r "$ROOT/scripts/ios-stubs" "$copy/scripts/"; cp -r "$ROOT/ios/App/App" "$ROOT/ios/App/App.xcodeproj" "$ROOT/ios/App/CapApp-SPM" "$copy/ios/App/"
    if [ -d "$ROOT/node_modules" ]; then ln -s "$(readlink -f "$ROOT/node_modules")" "$copy/node_modules"; fi
    FROM="$from" TO="$to" python3 -I - "$copy/$file" <<'PY'
import os, sys
p, a, b = sys.argv[1], os.environ['FROM'].replace(' . ', ' | '), os.environ['TO'].replace(' . ', ' | ').replace('\\n', '\n')
s = open(p, encoding='utf-8').read()
if a not in s: sys.exit('selftest case is out of date, not found in %s: %s' % (p, a))
open(p, 'w', encoding='utf-8').write(s.replace(a, b))
PY
    if [ "$who" = types ]; then prepare "$copy" "case$n"; compiled+=("case$n"); continue; fi
    if [ "$who" = logic ]; then prepare "$copy" "case$n"; tested+=("case$n"); continue; fi
    check=("$ROOT/scripts/ios-stubs/check.py" "$who"); [ "$who" != bridge ] || check=("$ROOT/scripts/check-bridge.py" ios)
    if out="$(ROOT="$copy" python3 -I "${check[@]}")"; then echo "  MISSED  $name"; missed=1; else echo "  noticed $name: $(head -1 <<< "$out" | sed 's/^ *//' | cut -c1-110)"; fi
  done
  compile "${compiled[@]}"
  LOGIC=1 compile "${tested[@]}"
  n=0
  for c in "${cases[@]}"; do
    n=$((n + 1)); [ -f "$WORK/case$n/result" ] || continue
    if [ "$(cat "$WORK/case$n/result")" = 0 ]; then echo "  MISSED  ${c%%|*}"; missed=1; else echo "  noticed ${c%%|*}: $(grep -m1 -oE 'error: .*|FAIL  .*' "$WORK/case$n/log" | cut -c1-110)"; fi
  done
  if [ $missed = 0 ]; then echo "selftest: ok, ${#cases[@]} kinds of damage noticed"; else echo "selftest: FAIL"; fail=1; fi
fi
[ $fail = 0 ] && echo "check-ios: ok" || echo "check-ios: FAIL"
exit $fail
