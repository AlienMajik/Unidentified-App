# Security and privacy audit — 2026-11-08 (on-device sysdiagnose decoding)

Scope: the new untrusted-input path added today — a sysdiagnose tarball streamed in the browser, its `.tracev3` /
`.timesync` files handed to the embedded WebAssembly reader (`wasm/`), the NDJSON it returns, the JavaScript ARI
decoder (`ARI`) and the CommCenter text fed to `AppleLog`. The 2026-11-05 audit (identifier sanitising, no inline
handlers, HTML escaping, HTTPS-only community endpoint, Android backup/visibility, BSSID hashing) still stands; nothing
there changed. Native code (Swift/Kotlin), the Cloudflare worker and the build pipeline were not modified.

## Findings and fixes

| # | Severity | Finding | Fix |
|---|---|---|---|
| 1 | **High** (pre-existing, found while reviewing the new path) | `normTech()` returned any unknown radio-technology string upper-cased, and `tech` was interpolated into `innerHTML` unescaped in the Cells table, cell detail, Events table and community list. A CSV, CellGuard export, community report or sysdiagnose text line with `rat = <img src=x onerror=…>` would have reached the DOM (upper-casing breaks most JavaScript payloads but not markup such as `<IFRAME SRC=//…>`). | `normTech` is now a whitelist (`2G/3G/4G/5G/?`, CDMA/EVDO → 3G) and every `tech` interpolation is wrapped in `escapeHtml`. Smoke test has a regression case. |
| 2 | Medium | A hostile archive could contain millions of entries matching the telephony filter and exhaust memory while the reader collects them before decoding. | `UL.MAX_ENTRIES` (250 000) caps collection; each tracev3 buffer is already capped at `UL.MAX_FILE` (64 MB) and freed after parsing. *Update 2026-12-30: this was not enough. A chunk set could claim 1.5 GB in 40 bytes, and the memory was taken at once. A set may now unpack to 1 MB (real ones: 64 KB), one file may give 64 MB of output, and one archive 100 MB of entries. All sets of one file together may unpack to 256 MB and those of an archive to 4 GB (real ones: up to 48 MB and 1.2 GB), so that a file of 75 KB keeps the reader busy for half a minute on a computer at most, not for hours.* |
| 3 | Low | A Rust panic inside the parser (`panic = "abort"`) leaves the WebAssembly instance unusable. | Caught in `UL.parse`; a fresh instance is created and the timesync files are replayed, the offending file is skipped. Verified with the synthetic (garbage) tracev3 in the smoke test. |
| 4 | Low, accepted | The parser's oversize-chunk cache grows for the duration of one archive and cannot be bounded from JavaScript (no public size API in the crate). Worst case on a crafted archive is memory pressure in the tab, not code execution. | Documented; the engine is reset after every archive (`ul_reset`). *Update 2026-12-30: the patch now limits the cache to 128 MB (real captures: 23 MB), and an instance whose memory grew past 100 MB is dropped after the archive.* |
| 5 | Info | Decoded `reject` strings are built from constant tables plus hexadecimal codes (no bare digits, so the app's 3GPP-cause parser cannot be spoofed); `cipher` values are constants; MCC/MNC/TAC/cell id pass through `cleanId`; PCI/ARFCN/bandwidth/RSRP are numbers. Entry names from the tarball are only used in `console.warn`. | No change. *Update 2026-12-30: the text now also holds the 3GPP cause number that the packet gives ("#15 …"), on purpose; it is read as a number, and the words around it are constants.* |

## Memory safety of the WebAssembly reader
The parser is Rust (nom-based, bounds-checked) compiled with `panic = "abort"`; all reads from JavaScript-provided
buffers go through `std::slice::from_raw_parts` with lengths the JavaScript side owns. Out-of-bounds or malformed input
produces parse errors (warnings in the crate) or a trap, never memory corruption. The module imports nothing from the
host (no wasm-bindgen, no JavaScript callbacks), so it cannot touch the DOM, storage or the network.

What cannot be read is counted since 2026-12-30 (`ul_unread`, traps, files over a limit), and the import result says so:
a clean result does not cover a log that was read only in part.

## Privacy review of the new path
- The whole decode happens in the page; no bytes of the archive leave the device. The reader never loads the archive's
  `dsc`/`UUIDText` string files, and it returns only entries whose subsystem is `com.apple.telephony*` /
  `com.apple.CommCenter*` or whose category starts with `ARI`/`QMI`. Since 2026-12-30 the entry must also come from a
  process of user 25 (`_wireless`), as CommCenter does: subsystem and category are free text for any app, the user id is
  noted by the system, and an installed app runs as 501. `scripts/ari2cells.py` checks the EUID column in the same way.
- Of those, JavaScript keeps only entries carrying a baseband packet or one of three CommCenter message kinds
  (`cellMonitorUpdate`, `cellChanged:`, `getSignalStrengthMeasurementsAsync`). ARI groups that carry subscriber
  identity (sim_access, security/provisioning, IMS) are discarded unread, and the raw packet bytes are dropped after
  decoding (`UL.reset()` clears `entries` and `tsBuf` and calls `ul_reset`; since 2026-12-30 also after a damaged archive
  and when everything is erased).
- What persists is what persisted before: events in memory for the session, settings / trusted-cell baseline / evidence
  fingerprints in `localStorage`, reference cells in IndexedDB. Cell identities (tower IDs) are the product's data; no
  IMSI, IMEI, phone number or message content is ever extracted.
- The file name of the archive is shown in the header via `textContent` and in the Markdown/JSON report.
- Timestamps are validated in `finishImport` (2005 ≤ t ≤ now + 2 days) so a corrupt timesync table cannot inject
  1970 or far-future events.

## Supply chain
`wasm/` depends on mandiant/macos-UnifiedLogs at a pinned commit, fetched by `scripts/build-wasm.sh` and modified only
by the committed `wasm/unifiedlogs-wasm32.patch` (`usize` casts, chrono's `wasmbind` feature removed, and since
2026-12-30 the limits and the count of unread bytes named above).
`wasm/Cargo.lock` pins the transitive crates. The embedded module is regenerated from source by the script; the
base64 line in `www/index.html` is never hand-edited.

Until 2026-12-30 nobody else could rebuild the same module: it held folder names of the computer it was built on, and the
compiler version was not fixed. Now the script uses one Rust version (1.99.1 from rustup), the locked crates and no folder
names, and prints the sha256 of the module. To check the app, run `./scripts/build-wasm.sh` in a fresh clone: git must show
no change in `www/index.html`. Built in two folders on one computer (the module before it in three, with two separate cargo
homes), the module of 2026-12-30 has the sha256
`a2803eba3e49782fe8cd9b06d0e555b07a702f4cac13f6c06938f0e84fc75073`.

## Not covered
Runtime behaviour on a physical iPhone (memory ceiling of the WKWebView process with a 400 MB archive) — to be
measured on the first TestFlight build.
