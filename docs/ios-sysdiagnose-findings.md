# iOS sysdiagnose findings

Analyzed: real sysdiagnoses of an iPhone on iOS 26 and 27 (about 400 MB compressed, 1 GB unpacked) with Apple's own modem, which exchanges ARI packets with iOS. Rounded numbers only.

This page keeps what the recordings showed, in the order in which it was found; what turned out wrong later is marked. How the
packets are laid out is in the fact sheets [decoder-facts-ari.md](decoder-facts-ari.md) and
[decoder-facts-qmi.md](decoder-facts-qmi.md), where the decoder comes from in [decoder-provenance.md](decoder-provenance.md).

## What is inside
| Part | Size | Content | Usable? |
|---|---|---|---|
| `system_logs.logarchive` | more than half | Apple unified log, binary (`.tracev3`, shared-cache strings, uuidtext) | Only with a tracev3 parser (mandiant/macos-UnifiedLogs) — and see masking below |
| `logs/Baseband/*.acp` | large | Proprietary Apple baseband trace, "SettingsSelected: Customer" (default, no debug profile) | No — undocumented format |
| `logs/BatteryBDC`, `WiFi`, `summaries`, `Networking`… | rest | Plists / text | No cell identities |

## Update (2026-11-05, verified on this machine): a stock sysdiagnose DOES yield serving-cell data
Running `scripts/sysdiagnose2csv.sh` on this archive and importing the result gives **hundreds of cell events** (nearly all with a signal value, most with the PCI). The redaction analysis below is correct for locationd / wirelessinsightsd and for CommCenter's `#ctcl`/`#AML` lines, but CommCenter also logs three message types with plain `%@` dictionaries that are **not** redacted:

| Message | Count here | Fields |
|---|---|---|
| `cellMonitorUpdate:<…> info:<CellInfo info=( {…serving…}, {…neighbor…}, {…detected…} )>` | 400 | rat, mcc, mnc, tac, cellID, pid (PCI), nrarfcn / uarfcn (ARFCN), band, bandwidth (NR: MHz, LTE: resource blocks), serving rsrp (often 0 = unknown); neighbours with pci, rsrp, rsrq (3GPP indices, not dBm: see "signal scales", 2026-12-30) |
| `cellChanged:<…> cell:{ kCTRegistrationGsmCellId = …; kCTRegistrationGsmLac = …; …RadioAccessTechnology… }` | 120 | cell ID, LAC/TAC, RAT (no MCC/MNC — taken from the last cellMonitorUpdate) |
| `getSignalStrengthMeasurementsAsync: result=<CTSignalStrengthMeasurements …, rsrp=-102, snr=20>` | 650 | serving RSRP, SNR |

Lines such as `Index: 0, MCC: 262, MNC: 2, Band info: 1, Area code: 78, Cell ID: 2620001, EARFCN: <private>, …` (made-up values: network 262-01, band 78, area 2620001) are **argument-shifted**: once one `%{private}` argument is redacted, the decoder's remaining values land under the wrong labels. Any line containing `<private>` is therefore ignored by the generic parser. `www/index.html` has an `AppleLog` parser for the three message types (rules 1–7 and 10–12 work on this data); no location is logged (`sectorLat/Lon = 0`), so tag the import with a position manually or rely on the reference DB.

What still needs the Baseband profile: packet-level evidence, that is registration rejects and silent SMS. Neither is in a stock sysdiagnose. (Identity requests and missing encryption were expected in the packets as well. The first are not there, the second does not show reliably: see the sections of 2026-12-30.)

## Why a stock sysdiagnose yields no *packet-level* data
The log *format strings* (recoverable in plaintext from the logarchive's dsc/uuidtext files) show that every cell-identity field logged by CommCenter, locationd and wirelessinsightsd is marked `%{private}` or `%{private, mask.hash}`, e.g.:
- `#AML current Camped PLMN %{private}s`
- `#ctcl,queryServingMccAndMnc,context,%{private}@,…`
- wirelessinsightsd FederatedMobility: `Fetching ServingCell with predicate %@` (dynamic `%@` is private by default)
- the only fully public serving-cell line is locationd's `#cplane,scell,…,pci,%d,cell_id,%llu,mcc,%d,mnc,%d,rsrp,%d,rsrq,%d`, emitted only during control-plane (emergency/LPP) positioning.

Without a logging profile iOS writes `<private>` in place of those values. So the problem is not the parser: the data is redacted at log time.

## The way around it: Apple's logging profile
The documentation of CellGuard, the research project this way was learned from, says: "Detailed baseband information is only contained in logs after installing a baseband profile." Steps:
1. Install Apple's **"Baseband for iOS"** debug profile (developer.apple.com → Bug Reporting → Profiles and Logs → Baseband). Apple reduced its lifetime to **7 days**; reinstall as needed. With Lockdown Mode: download on another device, copy via Files, disable Lockdown, install, re-enable.
2. With the profile active, CommCenter logs raw **ARI** (Apple/Intel basebands) or **QMI** (Qualcomm) packets as hex in log entries whose category starts with ARI/QMI. (QMI: corrected below, 2026-12-30: the categories are `qmux…`.)
3. Capture a sysdiagnose (Vol+ & Vol- & Side button 1.5 s; wait ~10 min; Settings → Privacy & Security → Analytics & Improvements → Analytics Data → share the sysdiagnose file). (Timing wording and the iOS 27 menu name: corrected below, 2026-12-24.)
4. Decode the logarchive, then the ARI/QMI packets in it. The app does both; `scripts/sysdiagnose2csv.sh` does it on a computer.

## Consequences for the product
- App change shipped: streaming archive import (no more memory crash), progress, explicit message when only binary unified logs are found, sysdiagnose help text in the Import dialog.
- A stock sysdiagnose produces serving-cell data (see Update above); packet-level rules need a new capture **after** installing the Baseband profile.
- Next engineering step for iOS: a decoder for the packets (done: ARI on 2026-11-07, QMI on 2026-12-30). Rules 1–7 and 10–12 need only cell identity, PCI/ARFCN, bandwidth and signal.
- Android remains the only platform with live, unmasked cell identities without any profile.

## Update (2026-11-07): ARI decoder
Another capture was taken with the Baseband profile installed (`logs/LoggingPreferences/com.apple.CommCenter.plist` has `Default-Privacy-Setting: Public`); the app's streaming importer finds `ARI.09_net_cell` blocks in its tracev3 files. `scripts/ari2cells.py` decodes those packets; `scripts/sysdiagnose2csv.sh` chains it. (In this first version the packet reading was ported from CellGuard. It was written anew on 2026-12-30, see [decoder-provenance.md](decoder-provenance.md).) Log-line format with the profile: `… ind: Bin=[<base64 ARI packet>]` under subsystem `com.apple.telephony.bb`; without it `Bin=[<private>]`.

## Update (2026-11-08): decoder validated on a real Baseband-profile capture
With the profile installed only a part of the `ARI.*` rows had a plaintext `Bin=[…]`; the others stayed `Bin=[<private>]`, from the same process. It looked as if the profile exposed a subset of the ARI traffic. **(Corrected below, 2026-12-24: the profile had expired during this capture.)**

Pipeline (`scripts/sysdiagnose2csv.sh`, ~5 min; the unified-log CSV takes about 5 GB): a few cells, NR and LTE, one of them seen only through the signal indication and so without a TAC. RSRP on nearly all rows, no rejects (all registration indications carried the baseband's NO_CAUSE), no silent SMS. Every decoded serving cell matches CommCenter's own plaintext `cellMonitorUpdate` lines (cell id, TAC, PCI, ARFCN, bandwidth). Imported into `www/index.html`: the same cells, all score 0 / trusted, no rules fired (no reference DB loaded).

What this capture taught about the packets (layouts: [decoder-facts-ari.md](decoder-facts-ari.md)):

- The indication of a cell change (9/769) has the cell id and the area code twice. The shorter fields cannot hold 5G values and are cut or empty there; the long ones count.
- The signal indication (9/772) gives an index on the 3GPP scale, and a second field, the highest possible index, tells which scale. It also names the serving cell, but neither network nor area.
- The registration message (7/769) carries a reason with every ordinary change of state. "No cause" is not a reject.
- Three replies were cut at 1,000 bytes by the log and could be read only in part.

The byte positions that stood here were partly wrong. What was corrected, and why, is in the last section.

## Update (2026-11-08, later): the app decodes the archive on-device
`www/index.html` now embeds a WebAssembly build of mandiant/macos-UnifiedLogs (`wasm/`, ~230 KB, ~80 KB gzipped) that reads the tracev3 files as the tarball streams by and emits only the telephony entries' raw items — strings and the ARI packet blobs — so none of the 190 MB shared-cache strings or 160 MB UUIDText files are needed. Wall-clock time is computed in JavaScript from the timesync table because those files come after the tracev3 files in the tar. On the archive of the third capture this gives, in about 20 s in desktop Chromium the same cells as the desktop decoder, plus rows from CommCenter's plaintext `cellMonitorUpdate`/`cellChanged`. CommCenter's `getSignalStrengthMeasurementsAsync` replies lose their static text without format strings and are not used (RSRP comes from `IBINetRadioSignalIndCb`). (Corrected below, 2026-12-30: the object they return is still recognisable, and they are used now.) The desktop pipeline (`scripts/sysdiagnose2csv.sh`) remains as the reference implementation and debugging aid.

## Update (2026-12-24): what a capture really covers, and a correction

Basis: four later sysdiagnoses (iOS 27, Baseband profile active, 400–420 MB each), two
of them decoded to telephony CSVs with `scripts/sysdiagnose2csv.sh`; the metadata files of one of them; and the
third capture discussed above. The counts were run again on 2026-12-25. Aggregate numbers only.

### The correction

The 2026-11-08 section above concluded that the profile "exposes a subset of the ARI traffic". **That was wrong.**
The profile had *expired* during that capture and was installed again later: it removes itself after seven days. In between
everything was `Bin=[<private>]`, because no profile was installed. The profile records in the archive show it (see "Where a
sysdiagnose records the profile" below).

With the profile active throughout, practically every packet line is plaintext (more than 99.9 %). It follows that:

- "The yield varies a lot between captures" (same section) was the state of the profile, not selective logging.
- A capture without packets can be explained to the user from the archive itself: the profile records say whether
  the profile was installed, and since when.

### What a capture covers

| Capture | Profile | Baseband packets | Serving-cell text (`cellMonitorUpdate`, `cellChanged`) |
|---|---|---|---|
| Two captures with the profile | active | thousands, spanning about half an hour | hundreds, spanning the same half hour |
| One without | none | none | longer than an hour |

The log is a ring, and the profile makes it turn fast: inside those packet windows the telephony processes wrote more than 100
lines per second. Of the hours before the window hardly a telephony line survived, none of them a packet or a serving-cell update.

Practical rule: **trigger the capture within about half an hour of the place or event to be checked.** Continuous
coverage needs a live stream; see [ios-live-capture.md](ios-live-capture.md).

### Where a sysdiagnose records the profile

`<top>` is the archive's top folder, `sysdiagnose_YYYY.MM.DD_HH-MM-SS±ZZZZ_iPhone-OS_iPhone_<build>` (local time and
UTC offset of the capture).

| File | Format | Content |
|---|---|---|
| `<top>/logs/MCState/Shared/profile-<sha256 hex>.stub` | XML plist | A stub per profile. The Baseband one has `PayloadIdentifier` = `com.apple.basebandlogging`, `PayloadDisplayName` = "Baseband and Telephony Logging", and `InstallDate` and `RemovalDate` as `<date>` (UTC). `RemovalDate` is the expiry: `InstallDate` plus seven days. |
| `<top>/logs/MCState/Shared/MCProfileEvents.plist` | XML plist | `ProfileEvents`: an array of dictionaries, each `{ "<PayloadIdentifier>-<PayloadUUID>": { Operation: "install" or "remove", Process: "com.apple.Preferences" (the Settings app) or "Expired Profile Removal" (the automatic expiry), Timestamp: <date> } }`. Newest first in the file examined; do not rely on that. |
| `<top>/logs/LoggingPreferences/com.apple.CommCenter.plist` and `com.apple.telephony.bb.plist` | binary plist (`bplist00`, 184 bytes) | `{ Locked: true, DEFAULT-OPTIONS: { Level: { Enable: "Info", Persist: "Info" }, Default-Privacy-Setting: "Public", Enable-Oversize-Messages: true } }`. This is what the profile switches on: Info level, private data logged as public, oversize messages. Where they lie on the phone: `system_logs.logarchive/Extra/logd.0.log` has "Successfully wrote preferences plist: /Library/Preferences/Logging/Subsystems/com.apple.CommCenter.plist" from `logd`, and the copy in the archive is as old as the last such message (iOS keeps that folder under `/private/var/preferences`). |

The profile's lifetime is therefore seven days, not the 21 days older material gives.

Device and OS facts in the same archive:

- `<top>/sysdiagnose.log` (text). Its lines start with a local timestamp. Near the top: `sysdiagnose version 3.0`, `iPhone OS <version> (Build <build>)`, `Sysdiagnose mode: Customer`,
  `Request source: Keychord` (a capture started with the buttons).
- `<top>/remotectl_dumpstate.txt` (text) has lines of the form `ProductType => iPhoneNN,N`,
  `OSVersion => <version>`, `BuildVersion => <build>`.

For a reader that streams the tar: AppleDouble companions named `._<file>` sit next to many files and must be ignored. In the
archives examined the profile records came before the tracev3 files, and the timesync files, `sysdiagnose.log` and
`remotectl_dumpstate.txt` after them. So the profile state is known before the log is read and the device facts only afterwards;
the order must not be relied on.

### Log levels, and what they mean for a live stream

A sample of plaintext packets from one capture, with the level each line was logged at:

| Message | Level |
|---|---|
| `ARI.09_net_cell` packets: signal indication (9/772), cell information (9/519, 9/775, 9/769, 9/520), connection state (9/809, 9/770) | Info |
| `ARI.07_net_plmn` packets (registration) | Default |
| `ARI.03_call_ps` packets (packet-switched security status among them) | Default |
| `ARI.04_sms` packets | Default |
| All other ARI groups | nearly all Default |
| `cellMonitorUpdate` text | mostly Default |
| `cellChanged` text | Default |
| `getSignalStrengthMeasurementsAsync` text | Info |

A stream that delivers every level (pymobiledevice3's `syslog live`) should therefore carry the same lines a
sysdiagnose would hold; a short run with one real iPhone agreed with that. A Default-only stream (libimobiledevice's
`idevicesyslog` 1.3.0) still carries serving-cell changes and the registration, security and SMS packets, but none
of the `net_cell` packets: no RSRP samples and no cell information. The decoder learns the serving cell from those, so a
Default-only stream yields serving cells from the text lines, and rejects and silent SMS mostly with the network alone;
encryption is not reported (tested with a made-up session, last on 2026-12-30).

Three more numbers that matter to anything reading these lines as a stream. The packets the decoder acts on
(`used()` in `scripts/ari2cells.py`) are less than a fifth of all. The longest packet message had more than 11,000 characters. Every
`cellMonitorUpdate` and `cellChanged` message spans several lines.

### Triggering and finding the capture: current wording

- **How long to press.** Apple's current guide (published 2026-10-21): "Press and hold both volume buttons and the
  side or top button on iPhone or iPad for 1 to 1.5 seconds, then release them", and "A short vibration indicates
  that sysdiagnose started"
  (https://support.apple.com/guide/platform-support/use-diagnostics-to-research-device-issues-supd3f43814e/web).
  Apple's 2023 instructions: "simultaneously pressing and releasing both volume buttons + the Side (or Top) button
  for 250 milliseconds. Holding too long (>1s) will lock the device instead", plus "A screenshot will also be taken"
  and "The sysdiagnose is triggered upon button release"
  (https://podcasters.apple.com/assets/iOS-sysdiagnose-logging-instructions.pdf). The two disagree on the duration.
  Wording that satisfies both: press all three together for about a second, then let go. Holding the side button
  and a volume button for several seconds brings up the power-off and Emergency SOS sliders
  (https://support.apple.com/guide/iphone/contact-emergency-services-iph3c99374c/ios).
- **The menu was renamed in iOS 27.** Settings > Privacy & Security > Analytics & Improvements > **View Analytics
  Logs** (Apple's current guide, link above). Up to iOS 26 the last item is **Analytics Data**, which is what the
  earlier sections of this file and the app's import dialog say. The list has a search bar: type "sys".
- **One-tap alternative.** AssistiveTouch has an "Analytics" action that starts a sysdiagnose; "AssistiveTouch
  Gathering analytics" appears (same guide; it can also be assigned to a custom action:
  https://support.apple.com/en-us/111794). Other guides say it shows a second message when the sysdiagnose has
  finished; the exact wording is not confirmed. The button method reports nothing at the end.
- **No programmatic trigger on the phone.** Apple DTS: "There isn't an API for collecting the sysdiagnose"
  (https://developer.apple.com/forums/thread/775543).
- **Duration.** "Wait 10 minutes" (Apple's 2023 instructions); CellGuard's documentation says it usually finishes
  within 3 minutes. Hence "usually 3 to 10 minutes" in user-facing text.

The user-facing steps are in [capturing-a-sysdiagnose.md](capturing-a-sysdiagnose.md).

## Update (2026-12-30): QMI packets, the handover defect, 2G and 3G

### Qualcomm iPhones: QMI is decoded, but untested on a real capture

Most iPhones in use have a Qualcomm modem and log QMI packets instead of ARI. `scripts/ari2cells.py` and
`www/index.html` now decode them into the same events. **No log of a Qualcomm iPhone was available: this decoder has
never seen a real capture.** It was checked with packets that `scripts/make-decoder-vectors.py` writes from the
published definitions without using any code of the decoders, and with the 76 made-up packets of the fact sheet
[decoder-facts-qmi.md](decoder-facts-qmi.md). The import summary in the app says so too.

How the packets appear in the log. The format strings are in the shared-cache strings of a later archive, so
they are Apple's own even though that phone never uses them:

- `QMI: Svc=0x%02x(%s) %s MsgId=0x%04x Sim=%d Bin=[%.*P]`, and the same without `Sim=%d`; the word before `MsgId` is
  `Req`, `Resp` or `Ind`. Subsystem `com.apple.telephony.bb`.
- The log **categories are `qmux`, `qmux1`, `qmux2`, …**, not `QMI…`. The app, `ari2cells.py` and the live bridge
  looked for `QMI…`, so a Qualcomm iPhone would have been reported as having no packets at all.

| Message | Used for | Definition |
|---|---|---|
| NAS 0x004D / 0x004E System Info | serving cell, reject cause, 2G/3G encryption on | libqmi |
| NAS 0x0024 Serving System | registration, serving cell | libqmi |
| NAS 0x0043 Cell Location Info | serving cell with power, number of neighbours | libqmi |
| NAS 0x004F / 0x0051 Signal Info, 0x0020 Signal Strength | received power | libqmi |
| NAS 0x0068 Network Reject | reject with the 3GPP cause number | libqmi |
| NAS 0x0002 Event Report | reject cause, without technology and network | libqmi |
| WMS 0x0001 Event Report | silent SMS (TP-PID 0x40) | libqmi, 3GPP TS 23.040 |

A reject that the phone itself gives because authentication or security failed (causes 20, 21, 23, 24 and 26) is reported with the
words "by the phone", for example "PS reject by the phone: #20 MAC failure": a false cell can fail in just this way. Cause 71
(key number in use) is only counted. Event Report, Network Reject and System Info can tell the same reject; within 10 seconds they
are counted as one ([detection.md](detection.md), "What counts as one reject").

What it does not do, because no definition supports it:

- **Missing encryption is not detected on Qualcomm iPhones.** The only field is the "cipher domain" of 2G and 3G in
  System Info. A value above zero gives "enciphered". Zero is counted but not reported: an idle phone has it too, and
  no message says whether there is a connection. For 4G and 5G there is no field, nor in the voice service.
- Several messages carry only 32 bits of the 36-bit 5G cell id. They are used only for a cell whose whole id is
  already known from Cell Location Info, otherwise dropped and counted.
- No message gives the channel width. Cell Location Info has room for 16 bits of a 4G channel number, so the channels of
  band 65 and up (65536 and more) come out too low by 65536.
- Messages that libqmi does not describe are not read. Among them is 0x5556, which only iPhones have: its content is known only
  from CellGuard's code, and this decoder does not build on that. All are counted by service and number (`qmi:3/0x5556 ind` in the
  output of `scripts/ari2cells.py`), so a capture shows which of them matter.
- Messages read from the SIM (WMS Raw Read) are left alone.

A capture from any Qualcomm iPhone would settle most of this. `scripts/ari2cells.py <csv> --dump packets.txt` writes every packet with its TLVs for comparison.

### The handover defect: found and fixed

Around handovers some rows had the new radio technology with the old cell id, which made a phantom cell. The cause was
not the signal indication, as assumed, but the reply `IBINetGetCurrCellInfoRspCb` (9/520): the decoder took the radio
technology from the last known serving cell, and the packet's own field is no better, because the baseband updates it
first while cell id, area and band are still the old cell's (rarely). Cipher rows that followed inherited it.

The packet itself helps in part: the band and the kind of area code beside the technology still belong to the old cell, and
the packet readers go by them when they agree. Beyond that, both decoders remember under which technology a cell id
appeared in a message whose layout ties the two together,
and use that for messages where they are separate fields. An id of more than 28 bits can only be 5G. Two real cells
with the same id under both technologies stay apart. No row is dropped; corrections are counted (`corrected:rat`) and
the import summary mentions them.

In two real captures a few rows had carried the wrong technology; afterwards none did, and the number of rows stayed the same.

Every other field of every row is unchanged. The live path (`drain()`) gives the same rows. One limit remains there: a
live row that was handed out before the cell was ever named properly cannot be corrected afterwards.

### Other defects found on the way

- Cells with MNC 00 (460-00, China Mobile, among them) and networks outside MCC 200–799 were ignored. That included
  001-01, the test network that base station software is configured with out of the box.
- A second, identical registration reject was lost for as long as the app or script ran, even after a normal
  registration in between; a reject that names another area was paired with the old cell id.
- A network guessed from the registration was treated as known and could not be corrected by a later cell message.
- The page dropped rows without a network silently. Both decoders now count everything they leave out.

### 2G and 3G

The layouts are those of aristoteles, and the public example packets of that project fit them; TD-SCDMA, a kind of 3G, rests on the
documents alone. A signal indication on 2G or 3G gives a row for the serving cell, if that was named within 5 minutes.
All of it is **unverified**: neither capture has a 2G or 3G cell. Where the signal indication keeps a 2G or 3G cell is not
published anywhere, so those bytes stay unread.

### Two decoders, one result

`node scripts/decoder-parity.js [<commcenter.csv> …]` runs the same packets through `ari2cells.py` and the page's
decoder, in one go and live, and compares every record, event and counter: the packets of `scripts/decoder-vectors.json` (made-up
sessions with the rows they must give, written by hand) and of `scripts/reader-vectors.json` (single packets, each with the meaning
it must have, from the fact sheets) as they are, cut at every length and changed at random, about 130,000 in all, and any captures
given. It prints counts only. Both later captures gave equal results (thousands of packets). Equal does not mean right: both
decoders follow the same sheets.

## Update (2026-12-30, review): signal scales in the text lines, neighbour counts

Basis: several real sysdiagnoses, with thousands of different packets and hundreds of `cellMonitorUpdate` texts.
Aggregate numbers only.

### The neighbours' `rsrp` in `cellMonitorUpdate` is an index

The app read it as a positive magnitude (70 = -70 dBm). It is the index the baseband sends in its neighbour lists
(9/519 and 9/775, see [decoder-facts-ari.md](decoder-facts-ari.md)), larger = stronger:

| | 5G | LTE |
|---|---|---|
| Text value | the index itself | the index divided by 10, without the rest |
| Equal to the packet with the same channel and PCI within 3 s | 98 % (`rsrp` and `rsrq` both) | 99 % |
| dBm | value - 157 (TS 38.133) | 10 x value - 135, about the middle of ten steps (TS 36.133) |

Why the index is on the 3GPP scale:

- The same 5G cell, listed as a neighbour and within 10 s named as serving cell by the signal indication (9/772, whose
  scale is known from CommCenter's own dBm text), differs by one step in 3 of 3 cases. A neighbour that became the serving
  cell within 30 s was 5 dB weaker in the median (14 cases); read as a magnitude it would have been 35 dB stronger.
- Two 5G cells on one channel in one list: the one with the higher index also has the better RSRQ in nine of ten pairs
  that are at least 4 steps apart. As a magnitude it would have to be the other way round.
- LTE neighbours are 2 dB weaker than the serving LTE cell in the median (30 cases, counted when the serving cell's index was
  still read as index - 140). As magnitudes they would be 99 dB stronger.
  No LTE neighbour became the serving cell soon enough for a direct comparison.

Zero means "not measured". The serving block's own `rsrp` was 0 in all 531 cases.

### The serving cell's signal without the profile

`getSignalStrengthMeasurementsAsync: result=<CTSignalStrengthMeasurements ..., rsrp=-102, snr=20>` reaches the app's archive
reader as `30 214206 <CTSignalStrengthMeasurements ..., rsrp=-102, snr=20>`: the method name belongs to the format string,
which the reader does not have. The app looked for the method name and so found none of the replies. A capture without the Baseband profile therefore had no signal at all. It now looks for the object's name:
nearly all text events have a signal. The reply names neither cell nor SIM. Compared with the packets of the same cell
the median difference is 0 dB, but about one reading in four is more than 6 dB off, half of them because they fit another cell, such
as the one the phone had just left. Tying a reply to the cell that was serving when it came was tried: 25 instead of 28 % off,
for the price of every eighth signal, and no score changed. It was not adopted.

### Neighbour lists come in several versions

The cell information messages carry each neighbour list once per struct version: twice for 5G, three times for LTE. They were identical in all 414 lists checked (two captures), but the decoders added them up, which doubled the
5G neighbours and tripled the LTE ones. They count once now.

### A signal belongs to the cell it names

9/772 names the cell it measured. After a handover between two cells of the same technology, the next rows of the new cell
took over the old cell's signal: about 4 % of the rows, up to 21 dB off. The decoders now compare the cell id.

## Update (2026-12-30, later): new packet readers, and what was measured differently

The part of the decoder that reads the bytes of a packet was written anew from fact sheets
([decoder-provenance.md](decoder-provenance.md)). For the ARI sheet real recordings
were measured again: thousands of different packets of an iPhone with Apple's modem and iOS 27, 4G and 5G standalone.
Rounded numbers only.

### What this modem sends

| Message | Use |
|---|---|
| Cell information, 9/519 (on request) and 9/775 (by itself) | Serving cell with network, area, id, channel, width, PCI, and the neighbours. Nearly half of the replies report a failure and hold no cell; they are counted, not used |
| Signal, 9/772 | Signal index and serving cell, every few seconds: most rows come from here |
| Cell change, 9/769 | The new cell, but not at every change |
| Current cell, 9/520 | A reply; a SIM slot without service answers, too |
| Connection state, 9/809 | Whether there is a radio connection |
| Registration, 7/769 and 7/539 | State, reason of the modem, 3GPP cause number |
| Encryption, 9/770 and 3/569 | See below |
| Radio rejects 9/808 and 8/774, encryption 3/786, SMS 4/769 | Never seen; read as documented |

No 2G, 3G, SMS or reject by a network occurs in the captures, so nothing about these is confirmed by them.

### What was wrong

| Earlier note | Now | Remark |
|---|---|---|
| The 5G serving cell is one structure of 104 bytes | A list with room for two entries of 52 bytes; newer versions have entries of 60, 68 and 84 | The second entry was empty in all 214 cases, so the list looked like one long structure |
| Subcarrier spacing at byte 42, GSCN at 44 | At 44 and 48; the channel width before them has four bytes, not two | The app uses neither, so nothing showed the error |
| 9/769 comes at every cell change | Of the changes that the cell information shows, 7 of 24 and 4 of 30 had none within 5 seconds | New cells are taken from every message that names one |
| 4G signal = index - 140 dBm | Index - 141, the lower edge of a step of 1 dB, as for 5G | Before, the upper edge was taken. 4G values are 1 dB lower now |
| ARI has no 3GPP cause number | 7/769 and 7/539 have a field for it, by the public definitions and one public example (cause 15). It was empty in all of our messages | Our captures hold no reject by a network, so the field was never filled |
| "Internal failure" can be a reject by the network | No source says so; it counts as the phone's own | It had been taken over from CellGuard with the first decoder |

The list of reasons that count as "from the network" no longer decides alone. The message's own mark "given by the phone
itself" decides first, then a 3GPP cause number (only a network gives one), then the name of the reason. A failed
authentication is reported whoever gave up, because a false 3G, 4G or 5G cell cannot pass it. If the 3GPP number is there, the
text shows it: "PS registration reject: #15 no suitable cells in area (limited service)".

The lesson from the table: a layout that fits every capture can still be wrong where the bytes were always zero or always the same.

No packet was cut in these captures: some are longer than 1,000 bytes, the longest has more than 8,000, and all are whole.
The profile asks for that (`Enable-Oversize-Messages`). A cut reply without a cell still means "not known", not "no cell".

### Missing encryption does not show reliably

No message we know proves that encryption is off.

- **9/770** has "connected" and "enciphered". "Connected" was 0 in all 12 messages, also during connections. "Enciphered" goes to 0
  a moment before a connection ends, which is normal. A warning needs "connected" together with "not enciphered" and so could
  not have come once on this phone.
- **3/569** says whether data traffic is enciphered. It said 1 in every reply, also for a SIM slot without service, which has
  no connection at all. So 1 proves nothing. That 0 means "not encrypted" is only documented; it has never been seen. 3/786 is
  the same message sent by the modem itself, also never seen.
- **QMI** (Qualcomm modems): only System Info speaks of encryption, for 2G and 3G. Its "none" is also what an idle phone says, so
  it is counted and not reported. For 4G and 5G no message read here says anything.

If an Apple modem ever reports "not encrypted" during a connection, the app shows it. An "enciphered" is shown as "no proof".
That no report came proves nothing.