# Security and privacy audit — 2026-12-30

Scope: the whole project after the work of 2026-12-30 (the web page with its WebAssembly log reader, both native apps,
the USB bridge, the community server, the build and release files, the documents). It follows the audits of 2026-11-05 and
2026-11-08; what those found and fixed was checked again where it mattered.

**In short:** 70 findings, 0 critical. 5 were first rated high; two reviewers tried to refute every finding, and for none
of the five did both keep that rating. Many findings are the same problem seen from two sides, so the tables below are shorter.
Everything that can be repaired in code is repaired, except the points under "Left open". The most serious problems were not
break-ins but promises the app did not keep: "Erase everything" left traces, and the evidence log showed a tick for files it
had never hashed.

**How it was done.** Seven auditors, one area each: page, hostile files, Android, iPhone, bridge and server, flow of personal
data, supply chain. Two reviewers then judged each finding, one by repeating the proof, one by asking what an attacker really
gains and whether the proposed fix is right. Six others repaired, and four more checked the repairs against the original proofs.
All of them were AI agents (Claude); no outside security company has looked at the app.

**What could not be tested here:** no iPhone, Android phone or Mac was available. Everything about the installed apps rests on
compiled code, unit tests with stand-ins and the platforms' documentation. `docs/device-test-checklist.md` lists what to try
on real phones.

## Findings and repairs

Severity is the one after review. The ids are those of the audit's working files.

### What the app promises about your data

| Severity | Finding | Repair |
|---|---|---|
| Medium–high | "Erase everything now" left database remains, map tiles, alerts on the phone, places looked up at Apple and trusted towers. On the iPhone the background recorder went on and started a new track (android-1, -6, -7, ios-1, -2, -5, page-8, dataflow-3, -4, -10) | Two actions: "Delete my history" (everything that shows where you were or what was found; settings stay) and "Erase everything" (the app is like new; on Android the system resets its data). Both stop all recording first |
| Medium | With "keep my history" off, the iPhone's track, radio log and evidence records were still stored (ios-3, dataflow-5) | Switching it off stops the recorders and offers to delete their files; evidence stays in memory only, and the tab says so |
| Medium | A page opened by double-click shares its storage with every other local HTML file in Chromium (page-1) | Such a page keeps no history unless you agree after a warning |
| Medium | Every log chosen with the iPhone's file button left a full copy in the app's temporary folder (ios-1) | Deleted after the import and at each cold start |
| Medium | After a damaged archive, its data came back with the next import, even after an erase (dataflow-6) | The reader's queue is emptied before and after every archive |
| Low | Restored phones could record while the app showed "off"; the OpenCelliD token could not be removed; an Apple lookup ran on after consent was withdrawn (ios-4, dataflow-11, -12) | The app asks the recorder for its state at the start; the field deletes the token; consent is checked before each query |

### Evidence and what files may change

| Severity | Finding | Repair |
|---|---|---|
| Medium | The evidence log showed "unchanged" with a tick for files that were never hashed: everything shared to the phone apps and files over 256 MB. Whoever controls the device could also rebuild it unnoticed (page-2) | Files are hashed while they are read, at any size. "No fingerprint" is shown when there is none. The app says that only a chain hash kept by somebody else proves anything |
| Medium | A shared file could add towers to the reference list without a question and so make a fake cell look known, for good (parsers-5); on Android any app could send one (android-2) | One question before a tower list is used, one before a file from another Android app is added |
| Medium | A legal bit in the message (TP-Reply-Path) hid silent SMS from both decoders (parsers-3) | Found with and without it; a calendar check keeps false alarms out |
| Low–medium | An iPhone app could write log lines that count as modem evidence (parsers-4) | Only entries of the system user that CommCenter runs as are read |
| Low | Stored values reached the page unescaped; imported text could carry Markdown into the full report; impossible dates stopped saving; a text log or table could put a subscriber number into a cause field (page-4, page-7, parsers-6, dataflow-7) | Escaped or converted at each place, dates checked, field lengths limited |

### Files made to break the app

| Severity | Finding | Repair |
|---|---|---|
| Medium–high | A 107 KB file blocked every later start; only erasing the history helped (parsers-1) | The rule uses sorted lists and a binary search: same results, seconds instead of minutes |
| Medium | Files of a few KB unpacked to gigabytes and ended the page, on Android also the running capture (parsers-2, supply-4, android-3) | One budget per file for everything it unpacks, a limit inside the WebAssembly reader, and the Android capture survives a crash of the page |
| Low–medium | An 80-byte file caused an endless loop, some texts blocked the page for seconds, tables over 125,000 rows failed (parsers-7, -8, -10, -11) | Number fields checked, slow expressions replaced, loops instead of spreads |
| Low | A log that could be read only in part looked like a clean result (parsers-9) | The result says how many files were not read completely |
| Medium | In Lockdown Mode an iPhone has no WebAssembly. The app blamed a missing profile, which cannot be installed in that mode (found by a reviewer) | The app names the cause and says to read the capture on another device |

### Phone apps

| Severity | Finding | Repair |
|---|---|---|
| Medium | The notice of a running capture named the app on the lock screen; alerts showed verdict and cell there (android-4, ios-7) | Neutral texts; details only if you switch them on |
| Medium | With notifications refused, the capture ran on after the app was closed and alerts were lost, without a word (android-5) | The Live tab says so and leads to the setting |
| Low | App switcher pictures of the map, a task trick on Android 7–10, WebView statistics, an unused file-sharing switch, a system file read at every start (ios-8, -10, -13, android-8, -10) | Covered, closed, switched off or removed. The system file was first read on the Capture tab only; since the end of the audit the app does not read it at all |

### Community server (optional; nobody is known to run it)

| Severity | Finding | Repair |
|---|---|---|
| Medium | One report could turn a rogue cell into "trusted" or move it; about 100 reports hid all others; everybody could read everything, even with a token set (computer-1, -2, and two found by reviewers) | New storage by place and day; a report cannot change another one; the token is needed for reading and writing, and without one the server refuses to work |
| Low | "Load" sent the position without the opt-in; reports carried exact times and the list of trusted towers; repeated sharing counted as new reports; a query without a position reported "0" (page-3, dataflow-1, -2, -8, computer-3, and two found by reviewers) | Opt-in checked at each request, days instead of times, trusted towers never sent, only new cells are shared, after showing the list |

### Build, release and repository

| Severity | Finding | Repair |
|---|---|---|
| Medium–high | Nothing documented keeps a stranger's pull request away from the signing keys in Codemagic (supply-1; not tried) | Pull request triggers removed. The apps are built from a private repository; one that strangers can see must never be connected with Codemagic (top of `codemagic.yaml`) |
| Medium | Test data and documents must hold nothing from real captures (supply-2) | They were checked and cleaned; `scripts/check-private.py` looks for identifiers before each push |
| Medium | Logs fetched by the bridge landed in the repository folder, not ignored by git (supply-3) | Saved in `~/Unidentified-live`; `.gitignore` extended |
| Low | The embedded reader could not be rebuilt and compared; the desktop converter built the newest foreign code; Gradle and the Swift package were not pinned by checksum; no licence texts in the apps (supply-5 to -8, computer-5, android-11) | Reproducible build with a published sha256, one pinned revision, checksums, `licences.txt` in the app |

## Left open

| What | Why |
|---|---|
| GPL code in an App Store app (supply-9) | Needs a written additional permission from the authors of CellGuard and BaseTrace. *Note of 2026-12-30, after the audit: the code was replaced instead. The packet readers were written anew from published sources and own measurements, the location lookup was rewritten from two projects under the MIT licence and is left out of the iPhone app ([decoder-provenance.md](decoder-provenance.md)). This is not legal advice, and nobody with legal training has looked at it* |
| Track and history on the iPhone can be copied from a locked phone after its first unlock (ios-6) | Stricter protection could silently stop the background recording; must be tried on a phone first |
| Background mode "location" may not be needed (ios-9) | Same: must be tried on a phone before it is removed |
| No Content-Security-Policy (page-5) | The policy that works in today's browsers stops the log reader on iOS 15. The one injection it would have stopped is repaired |
| Traces after "Delete my history" | A browser may keep deleted records and map tiles in its own files for a while. The app says so |
| Large files need much memory (rest of parsers-2) | A file just under the limit of 400 MB unpacked (computer; 200 MB on a phone) can take 1.2 to 1.6 GB while it is read. A lower limit would refuse real captures. Not measured on a phone |
| A phone number that a text log labels as a cell id (rest of dataflow-7) | 5G cell ids have up to 11 digits, so the two cannot be told apart |
| Street tiles (dataflow-9) | openstreetmap.org sees which area is viewed and that this app asks. Off by default, described in `docs/privacy.md`; the offline map avoids it |

## Checked and found in order

- **No traffic by default.** With default settings the page makes no outside request, over all tabs, imports, reports and
  languages. Each optional feature sends only what is described in `docs/privacy.md`. *Note of 2026-12-30,
  after the audit: the iPhone app is now built without the location lookup at Apple, so the privacy answers for the two stores
  differ; both are in `docs/privacy.md`.*
- **No code from files.** 2,387 marked values in every import format and in received data: none ran and none became markup.
- **Subscriber data stays out.** Made-up IMSI, IMEI, phone numbers and SMS texts planted in a sysdiagnose appeared in no
  event, store, report or console line; a count over one real capture found none either. The two exceptions, damaged
  archives and plain text logs, are findings above.
- **Shortened report.** None of the planted cell ids, places, times, file names or notes appeared in any format or language.
- **USB bridge.** Attacked while running: key, host names, foreign origins, paths, one-time link and slow clients held.
- **Decoders under random damage.** 1.8 million damaged packets and 195,000 rounds on the log reader, without a crash of the page.
- **Android and iPhone.** No secrets in logs, no backup of the history on Android, no exported component besides the main
  activity, no private frameworks.

## Check of the repairs

Four agents who had not written the repairs ran the original proofs again on the merged code and looked for new faults.
Of the 70 findings, 59 were repaired then, 6 partly (parsers-2, dataflow-4, -7, -9, -10, supply-1) and 5 were left open
(page-5, ios-6, ios-9, supply-2, supply-9; the last two have been dealt with since); the reasons are in the table above. Repairs in the phone apps were checked in
the code and with stand-ins only.

They also found faults that the audit had missed or that the repairs had caused. The important ones, all repaired:

| Severity | Finding | Repair |
|---|---|---|
| Medium | After an erase the USB bridge sent its buffered readings again | Both erase actions empty the bridge's buffer. Recordings you saved on the computer stay, and the question says so |
| Medium | A second open tab went on storing after the history was switched off, and switched withdrawn permissions on again | Tabs take over each other's settings at once |
| Medium | Two open tabs overwrote each other's stored history | Each tab reads what the other one saved before it writes |
| Medium | Sharing with the community server went on after an erase; an erase during a slow start was undone | Running requests end; the erase waits for the start |
| Medium | Small files could still take more than 1.7 GB or block the page for minutes | More limits, also inside the log reader (its new sha256 is in `docs/security-audit-2026-11-08.md`) |
| Medium | Caused by the repairs: one oversized table made a whole archive fail; evidence was lost when the history was switched on inside the demo | The rest of the archive is imported and the table is named; storing waits until the demo closes |
| Medium | Android: only the alerts switched off in the phone's settings went unnoticed | The Live tab says so |
| Low | A holder of the community token could move a report by up to 11 km and set its score to 0 | Place and score belong to the key |

Damaged JSON files still get the unhelpful answer "check column names"; nothing wrong is imported.

Tests on the final code: smoke.js, smoke-ui.js, smoke-map.js, smoke-iphone.js, decoder-parity.js, the self-tests of the
decoder, the bridge and check-private.py, test-community-worker.mjs, check-bridge.py, check-android.sh and check-ios.sh all
pass. The log reader was rebuilt from source and is identical to the embedded one. The new rules and all others were never
tested against a real rogue base station.
