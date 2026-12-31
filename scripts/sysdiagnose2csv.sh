#!/usr/bin/env bash
# Convert an iPhone sysdiagnose into files Unidentified can import (Linux / WSL / macOS).
#   ./scripts/sysdiagnose2csv.sh sysdiagnose_….tar.gz
# Outputs next to the archive:
#   <name>.cells.csv       modem packets (ARI, QMI) decoded by scripts/ari2cells.py (needs the Baseband for iOS profile; import this)
#   <name>.commcenter.log  one line per CommCenter / telephony unified-log message (cellMonitorUpdate etc.; import this too)
#                          (only of CommCenter's own user id: an app can write under the same names, but not as that user)
#   <name>.commcenter.csv  the same rows as CSV (Timestamp, Process, Subsystem, Category, Message), incl. the raw modem packets —
#                          re-run `scripts/ari2cells.py <name>.commcenter.csv -o <name>.cells.csv` on it to iterate on the decoder
# Needs: tar, git, python3, Rust (cargo; this script installs none). Uses mandiant/macos-UnifiedLogs (Apache-2.0) to decode
# system_logs.logarchive: the first run downloads its source and the crates it needs and compiles them on this computer, always
# at the revision that scripts/build-wasm.sh names, with the crate versions of scripts/unifiedlog-iterator.lock.
# Env: ARI_SAMPLES=30 prints 30 decoded packets per ARI category; ARI_DUMP=file writes every decoded packet;
#      UNIFIEDLOG_DIR overrides where macos-UnifiedLogs is fetched and built; SYSDIAG_WORKDIR overrides the work directory (default: next to the archive).
set -euo pipefail
ARCHIVE="${1:?usage: $0 <sysdiagnose.tar.gz>}"
BASE="$(printf "%s" "$ARCHIVE" | sed -E 's/([._]tar\.gz|\.tgz|\.tar)$//')"
SCRIPTDIR="$(cd "$(dirname "$0")" && pwd)"
TOOLDIR="${UNIFIEDLOG_DIR:-$HOME/.cache/macos-UnifiedLogs}"
UL_REV="$(sed -n 's/^UL_REV=\([0-9a-f]\{40\}\)$/\1/p' "$SCRIPTDIR/build-wasm.sh")"
[ -n "$UL_REV" ] || { echo "scripts/build-wasm.sh names no revision of macos-UnifiedLogs"; exit 1; }
command -v cargo >/dev/null || { echo "This needs Rust (cargo) to compile the log reader. Install it from your system's packages or from https://rustup.rs, then run this again."; exit 1; }
# The decoded unified log is several GB (4.8 GB for a 400 MB sysdiagnose), so the work directory lives next to the
# archive, not in /tmp or $TMPDIR (often a small tmpfs); SYSDIAG_WORKDIR overrides it.
WORK="$(mktemp -d "${SYSDIAG_WORKDIR:-$(dirname "$ARCHIVE")}/sysdiagnose2csv.XXXXXX")"; trap 'rm -rf "$WORK"' EXIT
WORK="$(cd "$WORK" && pwd)"

echo "[1/4] extracting logarchive from $ARCHIVE"
tar -xzf "$ARCHIVE" -C "$WORK" --wildcards '*system_logs.logarchive*' 2>/dev/null || tar -xzf "$ARCHIVE" -C "$WORK"
LOGARCHIVE="$(find "$WORK" -type d -name 'system_logs.logarchive' | head -1)"
[ -n "$LOGARCHIVE" ] || { echo "no system_logs.logarchive inside archive"; exit 1; }
PREFS="$(find "$WORK" -path '*LoggingPreferences/com.apple.telephony.bb.plist' | head -1)"
if [ -n "$PREFS" ] && ! grep -aq 'Public' "$PREFS" 2>/dev/null && ! python3 -c "import plistlib,sys;d=plistlib.load(open(sys.argv[1],'rb'));sys.exit(0 if 'Public' in str(d) else 1)" "$PREFS" 2>/dev/null; then
  echo "NOTE: logs/LoggingPreferences/com.apple.telephony.bb.plist does not set Default-Privacy-Setting: Public — the Baseband for iOS profile was probably not installed; ARI packets will be <private>."
fi

echo "[2/4] building unified-log parser (downloads and compiles once)"
HAVE=; if [ -e "$TOOLDIR/.git" ]; then HAVE="$(git -C "$TOOLDIR" rev-parse -q --verify HEAD || true)"; fi
if [ "$HAVE" != "$UL_REV" ]; then
  if [ -n "${UNIFIEDLOG_DIR:-}" ] && [ -n "$HAVE" ]; then echo "UNIFIEDLOG_DIR is at revision $HAVE, this script uses $UL_REV"; exit 1; fi
  echo "      fetching mandiant/macos-UnifiedLogs, revision $UL_REV"
  mkdir -p "$TOOLDIR"
  [ -n "$HAVE" ] || git -C "$TOOLDIR" init -q
  git -C "$TOOLDIR" fetch -q --depth 1 "${UNIFIEDLOG_GIT:-https://github.com/mandiant/macos-UnifiedLogs}" "$UL_REV"
  git -C "$TOOLDIR" checkout -q --detach "$UL_REV"
fi
if [ -n "$(git -C "$TOOLDIR" status --porcelain --untracked-files=no)" ]; then echo "$TOOLDIR has been changed by hand: delete it, the next run fetches it again"; exit 1; fi
# The example CLI is its own Cargo workspace under examples/ (not a `cargo --example` target);
# its binary lands in examples/target/release/. Cargo runs every time: it notices a program built from another revision.
BIN="$TOOLDIR/examples/target/release/unifiedlog_iterator"
cp "$SCRIPTDIR/unifiedlog-iterator.lock" "$TOOLDIR/examples/Cargo.lock"     # the project itself commits none
# The project's rust-toolchain.toml would make rustup download another compiler without asking.
if command -v rustup >/dev/null; then RUSTUP_TOOLCHAIN="${RUSTUP_TOOLCHAIN:-$(rustup show active-toolchain | cut -d' ' -f1)}"; export RUSTUP_TOOLCHAIN; fi
(cd "$TOOLDIR/examples/unifiedlog_iterator" && cargo build --release --locked 2>&1 | tail -3)
[ -x "$BIN" ] && BIN="$(cd "$(dirname "$BIN")" && pwd)/unifiedlog_iterator" || { echo "could not build parser; see https://github.com/mandiant/macos-UnifiedLogs/blob/main/BUILDING.md"; exit 1; }

echo "[3/4] decoding $LOGARCHIVE (a few minutes; the CSV is several GB)"
mkdir -p "$WORK/out"
CSV="$WORK/out/logs.csv"
# unifiedlog_iterator: --mode log-archive --input <logarchive dir> --output <file> --format csv|jsonl
# It writes a list of what it could not read, issues.jsonl, into the current folder: that is to be the work directory.
(cd "$WORK/out" && "$BIN" --mode log-archive --input "$LOGARCHIVE" --output "$CSV" --format csv 2>"$WORK/out/parser.err") || true
[ -s "$CSV" ] || { echo "parser produced no CSV"; tail -20 "$WORK/out/parser.err"; exit 1; }

echo "[4/4] decoding the modem packets (ARI, QMI) → $BASE.cells.csv (telephony rows → $BASE.commcenter.csv / .log)"
# One pass over the big CSV: ari2cells.py decodes the modem packets and writes the telephony rows to the filtered CSV;
# the text log for the app's AppleLog parser is then derived from that (small) file.
python3 "$SCRIPTDIR/ari2cells.py" "$CSV" -o "$BASE.cells.csv" --filtered "$BASE.commcenter.csv" --samples "${ARI_SAMPLES:-0}" ${ARI_DUMP:+--dump "$ARI_DUMP"}
python3 - "$BASE.commcenter.csv" "$BASE.commcenter.log" <<'PY'
import csv, sys, re
src, dst = sys.argv[1], sys.argv[2]
csv.field_size_limit(10**9)
cell = re.compile(r'mcc|mnc|cell ?id|\bci\b|tac|lac|pci|earfcn|arfcn|rsrp|rssi|reject|identity|cipher|registration|plmn|#cplane|scell|ncell|\bARI\b|\bQMI\b|0x[0-9a-f]{2}( 0x[0-9a-f]{2}){6,}', re.I)
n = 0
with open(src, newline='', encoding='utf-8', errors='replace') as f, open(dst, 'w', encoding='utf-8') as o:
    for row in csv.DictReader(f):
        msg = row.get('Message') or ''
        if not cell.search(msg): continue
        o.write(f"{row.get('Timestamp','')} {row.get('Process','')} [{row.get('Subsystem','')}] {msg.replace(chr(10), ' ')}\n"); n += 1
print(f"wrote {n} telephony text lines")
PY
echo "done. Import $BASE.cells.csv (decoded modem packets: cells, signal, rejects, silent SMS) and/or $BASE.commcenter.log (CommCenter text) in Unidentified (Import… → auto-detect)."
echo "NOTE: a stock sysdiagnose gives serving-cell identity, PCI, ARFCN and RSRP (CommCenter cellMonitorUpdate, in the .log); packet-level evidence (rejects, silent SMS) needs Apple's Baseband for iOS debug profile installed when the sysdiagnose is captured. Missing encryption does not show reliably, with or without it."
