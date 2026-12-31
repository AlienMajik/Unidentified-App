#!/usr/bin/env bash
# Build wasm/ (the in-browser unified-log reader) to WebAssembly and embed it into www/index.html.
#   ./scripts/build-wasm.sh            # build + embed
#   ./scripts/build-wasm.sh --native   # also build the native `logdump` test driver (target/release/logdump)
# The build is reproducible, so that anyone can check the embedded binary against this source: run this script, and git shows
# no change in www/index.html. For that it uses one compiler version, the locked dependencies, no folder names in the output
# and no further optimizer (wasm-opt). It needs exactly this Rust from rustup, because the package of a distribution brings
# other libraries, and installs it *user-locally* (no root, PATH untouched) when it is missing.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RUST=1.99.1 RUST_ID="rustc 1.99.1 (58cf8f9c3 2026-10-13)"
[ -x "$HOME/.cargo/bin/rustup" ] && export PATH="$HOME/.cargo/bin:$PATH"
if ! command -v rustup >/dev/null; then
  echo "[toolchain] installing rustup under \$HOME (no root) for the wasm32 target"
  curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --no-modify-path --profile minimal --default-toolchain "$RUST"
  export PATH="$HOME/.cargo/bin:$PATH"
fi
# an installed "stable" of this very version will do; otherwise fetch the version by name
fits() { local r; r="$(RUSTUP_TOOLCHAIN="$1" RUSTUP_AUTO_INSTALL=0 rustc -V 2>/dev/null)" && [ "$r" = "$RUST_ID" ]; }
if fits stable; then export RUSTUP_TOOLCHAIN=stable; else
  fits "$RUST" || rustup toolchain install "$RUST" --profile minimal
  export RUSTUP_TOOLCHAIN="$RUST"
fi
[ -d "$(rustc --print sysroot)/lib/rustlib/wasm32-unknown-unknown/lib" ] || rustup target add wasm32-unknown-unknown
[ "$(rustc -V)" = "$RUST_ID" ] || { echo "this build needs $RUST_ID, found $(rustc -V)"; exit 1; }
echo "[toolchain] $(rustc -V) at $(rustc --print sysroot)"
cd "$ROOT/wasm"
UL_REV=3d5b27a1e2632e6ddca44b25e1d7e37d709114f9
# fetched again when the revision or the patch changed: an old copy would build an old reader without a word
STAMP="$UL_REV $(sha256sum unifiedlogs-wasm32.patch | cut -d' ' -f1)"
if [ "$(cat vendor/macos-UnifiedLogs.stamp 2>/dev/null)" != "$STAMP" ]; then
  echo "[vendor] fetching mandiant/macos-UnifiedLogs @ $UL_REV"
  rm -rf vendor/macos-UnifiedLogs; mkdir -p vendor/macos-UnifiedLogs
  ( cd vendor/macos-UnifiedLogs && git init -q && git remote add origin "${UNIFIEDLOG_GIT:-https://github.com/mandiant/macos-UnifiedLogs}" \
    && git fetch -q --depth 1 origin "$UL_REV" && git checkout -q FETCH_HEAD && [ "$(git rev-parse HEAD)" = "$UL_REV" ] \
    && git apply ../../unifiedlogs-wasm32.patch )
  echo "$STAMP" > vendor/macos-UnifiedLogs.stamp
fi
# folder names end up in the messages of panics: replace those of this computer
SEP=$'\x1f'; unset RUSTFLAGS
export CARGO_ENCODED_RUSTFLAGS="--remap-path-prefix=${CARGO_HOME:-$HOME/.cargo}/registry/src=/crates${SEP}--remap-path-prefix=$ROOT/wasm=/wasm${SEP}--remap-path-prefix=$(rustc --print sysroot)=/rust"
echo "[build] cargo build --release --locked --lib --target wasm32-unknown-unknown"
cargo build --release --locked --lib --target wasm32-unknown-unknown
# every crate that goes into the module has to be named, with its version, in NOTICE (its licence asks for that)
cargo tree --locked -e normal,no-proc-macro --target wasm32-unknown-unknown --prefix none -f '{p}' | sed 's/ (.*//; s/ v/ /' | sort -u | while read -r name version; do
  case "$name" in unidentified-unifiedlog|macos-unifiedlogs) continue;; esac
  grep -Eq "(^|[ ,])$name\\*?[ ,].*[ ,]?$version([ ,]|$)" "$ROOT/NOTICE" || { echo "NOTICE does not name $name $version: add it, then run scripts/make-licences.py"; exit 1; }
done
WASM="target/wasm32-unknown-unknown/release/unidentified_unifiedlog.wasm"
ls -la "$WASM"
echo "[sha256] $(sha256sum "$WASM" | cut -d' ' -f1)  unidentified_unifiedlog.wasm"
if [ "${1:-}" = "--native" ]; then cargo build --release --locked --bin logdump; ls -la target/release/logdump; fi
python3 "$ROOT/scripts/embed-wasm.py" "$WASM" "$ROOT/www/index.html"
