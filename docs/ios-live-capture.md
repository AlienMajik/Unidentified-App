# iPhone live capture: cellular data without waiting for a sysdiagnose (2026-12-25, revised 2026-12-30)

This page describes `scripts/iphone-bridge.py` as it stood on 2026-12-30 (API version 2, checked against pymobiledevice3
11.84.0 and libimobiledevice 1.3) and the decisions around it. Five words are used with a fixed meaning:

- **tested** — run on a Linux computer without a phone: the built-in demo session, a
  replayed recording, or the messages you get with nothing plugged in;
- **simulated** — the real `pymobiledevice3` 11.84.0 or `idevicesyslog` 1.3 was run against `scripts/fake-iphone.py`, a made-up
  iPhone that speaks the USB protocols. It shows what the tools print and how they fail; it says nothing about a real phone;
- **measured** — counted on real captures (rounded, no identifiers);
- **from source** — read in the source of pymobiledevice3 11.84.0 or libimobiledevice, not run;
- **untested** — needs a real iPhone.

**What has run against a real iPhone so far:** one phone on iOS 27 with an Apple modem, paired before and with the Baseband
profile active, on Linux with pymobiledevice3 11.85.0, on 2026-12-30. `doctor`; the live stream for about 20 minutes, also while
the phone was locked and after the cable had been pulled and plugged in again; replaying that recording; `pull`, and importing
its file. Section 10 has the numbers. Read every other device-side statement as "implemented, expected to work, unverified";
[device-test-checklist.md](device-test-checklist.md) is the list to go through with a phone.

Terms, defined once. A *sysdiagnose* is the diagnostic archive an iPhone produces on request. The *unified log* is the
phone's rolling system log; a sysdiagnose contains a copy of it. *CommCenter* is the iOS process that talks to the
*baseband* (the cellular modem). On Apple and Intel modems the two exchange *ARI* packets; on Qualcomm modems, *QMI*
packets. The *Baseband profile* is Apple's logging profile ("Baseband for iOS/iPadOS", shown on the phone as "Baseband
and Telephony Logging") that makes CommCenter write those packets into the log in readable form for seven days.
*The bridge* is `scripts/iphone-bridge.py`, a program for a computer. *pymobiledevice3* is an open-source tool that
speaks the iPhone's USB service protocols; *usbmuxd* is the system service that carries them over the cable.

## 1. Why

On the phone itself, the app can only see cellular data that reaches it inside a sysdiagnose (section 9 explains
why). A sysdiagnose is about 400 MB and takes about ten minutes to produce (sources say three to
ten). With the Baseband profile active the telephony processes write more than 100 log lines per second
(measured), and the phone keeps only the most recent part of that: two captures held **about half an hour**
of baseband packets, and serving-cell text lines for the same time. Without the profile the text goes back more than an hour.

So a sysdiagnose answers "what happened in the last half hour", ten minutes after you ask. Watching a commute, or
catching something that happens while you are not looking at the phone, needs a stream.

| Way to get data | What you need | Time | What you get | Tested here? |
|---|---|---|---|---|
| Sysdiagnose on the phone, shared to the app ([how-to](capturing-a-sysdiagnose.md)) | The iPhone. Baseband profile for packets. | About 10 min to produce, then the import (about 20 s in desktop Chromium; 1–3 min expected on a phone). | With the profile: about the last half hour of packets. Without: serving cells only (1 h 50 min of them in one capture). | Decoding: yes, on real archives in desktop Chromium. Import on a physical iPhone: not measured. |
| Computer copies a sysdiagnose: `sysdiagnose` (newest finished one) or `sysdiagnose --wait` (one you trigger now) | USB cable, computer trusted by the phone, pymobiledevice3 (without it, `sysdiagnose` alone falls back to libimobiledevice's `idevicecrashreport`). | The same 10 min if it is not made yet, plus copying about 400 MB over USB (not measured). | The same archive as a file on the computer; import it in the app. | Untested. With no phone the commands fail with the intended messages (tested). |
| Computer starts the sysdiagnose: `sysdiagnose --trigger` | As above, plus Developer Mode on the phone and a mounted Developer Disk Image. The bridge's help says iOS 18+; pymobiledevice3's own help says iOS 17+ for this command group. | About 10 min. | The same archive, no button press. | Untested. Experimental. |
| Log pull, no sysdiagnose: `pull -m 45` | USB cable, trusted computer, pymobiledevice3. | Seconds: 30 minutes of log took less than 20 s (about 40 MB) from one iPhone. | The phone's stored log from the last N minutes as one `.tar`; the app reads it like a sysdiagnose. Expect the same half-hour packet horizon. | Yes, with one iPhone: fetched and imported (section 10). |
| Live stream: the bridge's default command | USB cable, trusted computer, pymobiledevice3 (or `idevicesyslog`, with the limits in section 4). | Seconds; continuous while connected. | Every serving-cell change as it is logged and, with the profile, signal samples, rejects and silent SMS; plus a recording. Missing encryption does not show reliably (section 8). | Yes, with one iPhone for about 20 minutes (section 10). Rejects, silent SMS and a Qualcomm modem: only made up. |

## 2. Quick start on Linux

Once:

```
sudo apt install usbmuxd                            # Debian, Ubuntu; it starts when an iPhone is plugged in
uv tool install --managed-python pymobiledevice3    # or: pipx install pymobiledevice3
```

`uv` (https://docs.astral.sh/uv/) and `pipx` are Python tool installers; the two install commands are the ones
pymobiledevice3's own README gives. On a Mac nothing else is needed; `brew install pipx` gets the installer. The bridge needs
pymobiledevice3 9.10 or later (the first version with `syslog live --format json`; from source). Optional: `sudo apt install libimobiledevice-utils` gives the bridge a fallback
(`idevicesyslog`) and a second way to copy a sysdiagnose (`idevicecrashreport`). The bridge itself needs only Python
3.9 or later and its standard library (self-test run with 3.9 and 3.13).

Then, from the repository root:

1. Plug the iPhone in with a data cable and unlock it. The iPhone asks whether the accessory may connect: tap
   **Allow**. When "Trust This Computer?" appears, tap **Trust** and enter the passcode; an iPhone that was paired with this
   computer before does not ask that again. The prompt should come with the first command that talks to the phone, which then waits for your answer
   (waiting: simulated; the prompt itself: untested).
2. Run the check:

   ```
   python3 scripts/iphone-bridge.py doctor
   ```

   It prints one line per requirement with ✓, ✗, ! or –: pymobiledevice3 found and new enough, `idevicesyslog` found
   (optional), usbmuxd running, iPhone paired and trusted. On Linux it also looks at the USB bus itself, so it can tell a
   cable that only charges from a service that is missing, and it asks usbmuxd for an answer: that service can hang and keep
   a processor core busy ([known fault](https://github.com/libimobiledevice/usbmuxd/issues/264), seen here on 2026-12-30).
   Then unplug the iPhone, run `sudo pkill -9 usbmuxd`, unlock the iPhone and plug it in again. If it finds the phone it then listens to the log for 8 seconds
   and reports how many CommCenter entries arrived, whether baseband packets were readable (profile active), redacted
   (profile missing or expired) or absent, and how many serving-cell updates it saw (none in 8 s is normal while parked).
   The last line is `Ready: run  python3 scripts/iphone-bridge.py` or `Fix the ✗ items above, then run this check again.`;
   the exit code is 0 or 1. With nothing installed and nothing plugged in it prints (tested):

   ```
   Unidentified iPhone bridge — checking this computer

     ✗ pymobiledevice3 not found — the full live stream, the log pull and a sysdiagnose on request need it
         pymobiledevice3 is not installed. Install it once with one of:
             uv tool install --managed-python pymobiledevice3
             pipx install pymobiledevice3
     ! idevicesyslog 1.3 (Default-level messages only): /usr/bin/idevicesyslog
     ✗ this computer sees no iPhone on USB at all — try another cable (some only charge), another port, and no hub in between

   Fix the ✗ items above, then run this check again.
   To ask somebody for help, send the output of  python3 scripts/iphone-bridge.py doctor --share  (it leaves out names, ids and numbers).
   ```

   `uv` and `pipx` put the tool into `~/.local/bin`, which is often on `PATH` only after the next login; the bridge looks
   there by itself. If the tool is somewhere else, point the bridge at it:
   `UNIDENTIFIED_PMD3=/path/to/pymobiledevice3 python3 scripts/iphone-bridge.py doctor` (tested).
3. Start the stream:

   ```
   python3 scripts/iphone-bridge.py
   ```

**In the terminal** the bridge prints a header and then a line whenever something changes. The header shown here
is what the code prints for a phone; the cell lines are ones the built-in demo session (made-up cells) printed when
this page was written, with the times changed:

```
Unidentified iPhone bridge
  source   pymobiledevice3 (all log levels)
  record   /home/you/Unidentified-live/live-20261225-091500.ndjson.gz  (cell identities and subscriber numbers inside: treat it like a sysdiagnose)
  open     http://127.0.0.1:8765/?k=<random key>
  stop     Ctrl+C

09:15:02 log stream is up
09:15:02 • Baseband packets are readable: the Baseband logging profile is active.
09:15:03 iPhone   <name> · <model> · iOS <version> (<build>)
09:15:03 serving  4G 262-01  area 9999  cell 55555  PCI 201  channel 1300  20 MHz  -80 dBm
09:15:04 CIPHER   EEA0 on 4G cell 55555  ← reported as not encrypted
09:15:05 REJECT   PS registration reject: forbidden PLMN (ARI FORB_PLMN, limited service)  (cell 55555)
09:15:10 SMS      silent (type 0) SMS  (cell 55555)
```

- `serving` — the serving cell changed: technology, MCC-MNC, area code (TAC/LAC), cell id and, when known, PCI,
  channel number (ARFCN), bandwidth in MHz and signal (RSRP). It is printed on a change of identity, not for every
  signal sample. Without the profile the line comes from CommCenter's text update and has no channel, bandwidth or
  signal.
- `REJECT` — the network refused a registration, or the phone refused the network because authentication or security failed; the
  text names the cause.
- `CIPHER` — what the modem said about encryption during a connection. `reported as not encrypted` with the name of an empty
  cipher, as above in the made-up session: we know of no real iPhone that has sent this. `the modem says "enciphered"` is no
  proof, as the line itself says. And that no such line appears does not mean that the connection is encrypted (section 8).
- `SMS` — a silent (type 0) SMS arrived. If no cell was named in the last five minutes, the line says `cell not known`.
- Lines starting with `•` are one-time notes: packets are readable; packets arrive redacted (printed after 20
  redacted packets with none readable: the profile is missing or has expired); the phone has a Qualcomm modem.
- `waiting for the iPhone: <reason>` — the stream ended or never started (cable unplugged, phone locked or not trusted,
  usbmuxd not running). The bridge tries again after 2, 3, 5 and then every 8 seconds, on Linux without usbmuxd as soon as
  it is there, and prints `log stream is up` when entries flow again. If the tool is silent for 90 seconds the bridge
  restarts it (`--stall`), except while the phone shows a question that you have not answered yet.

Control characters in text from the phone (a network name, an SMS) are removed before a line is printed, and a terminal
that is stopped with Ctrl+S or closed holds up neither the stream nor the recording (tested).

**In the browser** the bridge opens a link that works once and leads to the app; the address on the `open` line leads there
as well, as often as you like. The page is the normal Unidentified app, served from `www/` by the bridge. It connects by
itself, keeps the key out of the address bar, scores every cell as the phone
uses it and alerts like any other import (alerts tested with the demo source only). After a reload it picks up
where it was without counting entries twice.

**To stop**, press Ctrl+C. The bridge ends the tool it started, closes the recording, deletes its temporary files and
prints a summary such as `stopped — 16 CommCenter entries, 13 packets (12 sent to the app), 1 text updates;
recording: <path>` (tested).

## 3. Commands and options

Run `python3 scripts/iphone-bridge.py --help` for the full list. Without a command the bridge runs `live`; options
can stand before or after the command.

| Command or option | What it does | Example |
|---|---|---|
| `live` (default) | Stream, record, serve the app on `127.0.0.1`, open the browser. | `python3 scripts/iphone-bridge.py` |
| `doctor` | The check from section 2. | `python3 scripts/iphone-bridge.py doctor` |
| `doctor --share` | The same without the phone's name, your account name, device ids and long numbers, to send to somebody. | `python3 scripts/iphone-bridge.py doctor --share` |
| `pull -m MIN [-o DIR]` | Ask the phone for its stored log from the last MIN minutes (default 45) and save `iphone-logs_<date>_<time>.tar` in DIR (default `~/Unidentified-live`), readable only by you. Only the binary log files the app's reader needs are packed. Needs pymobiledevice3. | `python3 scripts/iphone-bridge.py pull -m 45 -o ~/captures` |
| `sysdiagnose [-o DIR]` | Copy the newest finished sysdiagnose from the phone into DIR (default `~/Unidentified-live`). Nothing is deleted on the phone. | `python3 scripts/iphone-bridge.py sysdiagnose -o ~/captures` |
| `sysdiagnose --wait` | Wait up to 25 minutes for a sysdiagnose you trigger on the phone now, then copy it. Needs pymobiledevice3. | `python3 scripts/iphone-bridge.py sysdiagnose --wait` |
| `sysdiagnose --trigger` | Start a sysdiagnose from the computer, then copy it. Experimental; see section 1 for what it needs. | `python3 scripts/iphone-bridge.py sysdiagnose --trigger` |
| `--source demo` | No phone: a short made-up session (an LTE cell, a null cipher, a reject, a move to a 5G cell, a silent SMS) to see what live looks like. Never recorded. | `python3 scripts/iphone-bridge.py --source demo` |
| `--source replay:FILE` | Replay a recording made by the bridge (`.ndjson`, `.ndjson.gz`) or a `<name>.commcenter.csv` from `scripts/sysdiagnose2csv.sh` as if it were happening now. `--speed N` sets the pace (default 20 times real time, 0 = as fast as possible), `--keep-time` keeps the original timestamps, `--exit-when-done` ends the bridge after the replay. Never recorded again. | `python3 scripts/iphone-bridge.py --source replay:~/Unidentified-live/live-20261225-091500.ndjson.gz` |
| `--no-record` | Do not write the session to disk. | `python3 scripts/iphone-bridge.py --no-record` |
| `--record-dir DIR` | Where recordings go (default `~/Unidentified-live`). | `python3 scripts/iphone-bridge.py --record-dir ~/captures/live` |
| `--record-all` | Record every CommCenter log line, not only packets and cell updates. Large (CommCenter wrote 77 and 107 lines per second in the measured captures); meant for research. | `python3 scripts/iphone-bridge.py --record-all` |
| `--lan` | Also accept connections from the local network, for example to open the page on the phone itself. Plain HTTP; read section 6 first. | `python3 scripts/iphone-bridge.py --lan` |
| `--udid ID` | Which iPhone, when several are connected (`idevice_id -l` or `pymobiledevice3 usbmux list` shows the ids). | `python3 scripts/iphone-bridge.py --udid <id> doctor` |
| `--port N` | Port of the local web server (default 8765). `0` picks a free one; the bridge prints the address either way. | `python3 scripts/iphone-bridge.py --port 0` |

Less common: `--no-browser` (do not open the browser), `--quiet` (do not print the cell feed), `--stall SECONDS`
(restart the stream after this much silence; default 90, 0 = never), `--source pymobiledevice3` or
`--source idevicesyslog` (force one tool instead of choosing automatically), `--source stdin` (read log lines piped in
from a tool you run yourself), `--source cmd:"<command>"` (run a command and read its output), `--selftest` (built-in
tests, no phone needed). For contributors: `scripts/fake-pymobiledevice3.py` imitates the tool's commands, and
`scripts/fake-iphone.py` imitates the phone, so that the real tools can be run without one; see their headers.

`pull` and `sysdiagnose` put their files together in `~/.cache/unidentified-bridge` (or `$XDG_CACHE_HOME`), an owner-only
folder on disk: a sysdiagnose is about 400 MB, and `/tmp` is often kept in memory. A pull needs room for the log archive
twice, because pymobiledevice3 writes a temporary copy (from source). A full disk is reported as such. The size of a pulled
archive has not been measured.

## 4. With and without the Baseband profile, and the fallback's limits

The stream is expected to carry what CommCenter logs, under the same privacy rules as the log itself (section 7).

| | No profile | Profile active |
|---|---|---|
| Serving cell: MCC/MNC, area code, cell id, PCI, neighbours | Yes, from CommCenter's plain-text updates (`cellMonitorUpdate`, `cellChanged`) | Yes, from text and from packets |
| Channel number, bandwidth | Yes, when the text update carries them | Yes |
| Signal strength (RSRP) | Only what the text lines carry | A sample about every 5 seconds |
| Registration rejects, silent SMS | No | Yes |
| Missing encryption | No | Not reliably (section 8) |
| Baseband packets in the stream | Arrive as `Bin=[<private>]`; the bridge counts and drops them | Readable: more than 99.9 % of the packet lines in two captures (measured) |

The profile lasts seven days and is removed automatically, so "it worked last week" usually means it has expired. The
bridge says which case it sees (`•` lines in the terminal, and `doctor`).

**The fallback.** Without pymobiledevice3 the bridge runs libimobiledevice's `idevicesyslog -p CommCenter`. The
version packaged by Debian (1.3.0) reads an older log service that delivers **Default-level messages only**
and no subsystem or category. What that costs follows from the levels CommCenter logs at (measured on a
sample of one capture):

| Message | Level | Reaches the fallback? |
|---|---|---|
| Every `ARI.09_net_cell` packet: signal samples, cell information, connection state | Info | No |
| Registration packets (`ARI.07_net_plmn`), packet-switched security status (`ARI.03_call_ps`), SMS (`ARI.04_sms`) | Default | Yes |
| `cellMonitorUpdate` text | mostly Default | Mostly |
| `cellChanged` text | Default | Yes |
| `getSignalStrengthMeasurementsAsync` text | Info | No |

So the fallback still shows serving-cell changes, registration rejects and silent SMS. The decoder learns the serving cell from
`net_cell` packets, which the fallback never delivers. That is why rejects and silent SMS mostly come with the network alone
(`cell not known`); if not even the network was named, a silent SMS is only counted. Packets on encryption arrive and are
recorded, but they are not shown without a cell. Of the demo session the reject and the silent SMS are left, both without a
cell (tested). Treat the fallback as "serving cells, rejects and silent SMS", and install pymobiledevice3 for everything else.

`idevicesyslog` 1.4 reads `os_trace_relay` as well and delivers every level (from source: 1.4.0 as text; the development
version adds `--style ndjson` with subsystem and category). The bridge recognises both by their `--help` text; neither has
been run with it.

When version 1.3 cannot start the log (phone not trusted, service refused) it prints the reason and then keeps running without
trying again. The bridge ends it, shows the reason and tries again itself (simulated).

## 5. Recordings

- **Where.** `~/Unidentified-live/live-<YYYYMMDD-HHMMSS>.ndjson.gz`, one file per run. The bridge creates the
  directory for the owner only (mode 0700) and the file for the owner only (0600) (tested). An existing directory is closed
  to other users if it is empty or holds only files of the bridge; otherwise it is left alone and the bridge says that others can
  look into it, or that it belongs to somebody else. Demo sessions and replays are not recorded.
- **What is inside.** Gzip-compressed text, one JSON object per line. The first line is a header
  (`{"unidentified":"live-recording","v":2,"started":"<UTC time>","source":"<tool>"}`). Then, in arrival order:
  - every readable baseband packet, of every kind, not only the kinds the app decodes:
    `{"t":<ms since 1970>,"c":"ARI.09_net_cell","m":"ind","d":["<base64 packet>"]}` (`m` is the direction: `ind`,
    `req` or `rsp`; for a Qualcomm phone the category is `qmux`, `qmux1`, … and `m` holds the start of the log line,
    `QMI: Svc=0x03(NAS) Ind MsgId=0x004e Sim=1`, because the SIM is named only there);
  - the CommCenter text messages the app understands (`cellMonitorUpdate`, `cellChanged` and the replies with the signal
    strength): `{"t":…,"c":"<category>","m":"<message>"}`;
  - with `--record-all`, every other CommCenter line as `{"t","c","s","l","m"}` (category, subsystem, level, message).

  Redacted packets and malformed packets are counted, not stored. The bridge adds no device name or identifier of
  its own to the file.
- **How sensitive.** As sensitive as a sysdiagnose. The packets include SIM-access and IMS traffic and incoming SMS in
  raw form, so a recording can contain subscriber identifiers, phone numbers and message text as well as the history
  of cells the phone used. Keep it out of the repository, backups you do not control and anything shared.
- **How big.** Small. Less than 1 MB per hour (measured; default mode, not `--record-all`).
- **When it reaches the disk.** Every 5 seconds. Ctrl+C, `kill` and a closed terminal complete the file (tested, also with two
  signals in a row). If the bridge is killed with `kill -9` or the power fails, the entries since the last write are lost and
  the file lacks its gzip end marker; it can still be replayed and imported. If the disk is full the recording stops and the terminal and
  the page say so; the stream goes on (tested).
- **Replay.** `python3 scripts/iphone-bridge.py --source replay:<file>` feeds a recording through the same code as a
  live stream: terminal feed, web server, everything except a new recording. A recording that was cut off is replayed up to
  where it ends (tested).
- **Import into the app.** Choose or drop the recording (`live-….ndjson.gz`) in the import dialog. It gives the same
  cells and events as the live session did (tested with a synthetic session). A recording without an end, because the bridge
  is still running or was killed, is imported up to its last save, and the app says so (tested).

## 6. Security model of the bridge

The bridge handles the phone's cell history and raw baseband traffic, so its web server is deliberately narrow. Each
statement below was checked in the code and, where marked, by a request against a running bridge.

- **Loopback only by default.** The server listens on `127.0.0.1`. Other computers cannot connect.
- **A random key.** Every start creates a new key (128 random bits) and puts it in the address it prints.
  Every `/api/` request needs it, as `?k=<key>` or as an `X-Bridge-Key` header; the comparison is constant-time. A
  missing or wrong key gets HTTP 403 (tested).
- **The key stays out of sight.** Other users of a computer can read the command lines of all programs. The browser is
  therefore started with a link that holds a ticket instead of the key: it works once, for two minutes, and its page hands
  the key to the app without showing it in an address, so it is not in the browser's history either (tested in Chromium). If
  you click the printed address in a terminal, the terminal may pass it, key included, to the browser on a command line.
- **The key protects the data, not the page.** The app's own files (`www/index.html` and the files next to it) are
  served without the key (tested). They contain no user data.
- **Host check.** A request is answered only if its `Host` header is `127.0.0.1:<port>`, `localhost:<port>` or
  `[::1]:<port>`; anything else gets 403 (tested). This stops a hostile web page from reaching the bridge under a
  name of its own (DNS rebinding).
- **No cross-origin access.** The bridge sends no CORS headers and does not answer `OPTIONS` (501, tested), so a page
  from another origin cannot read its responses. Such a page could still send a blind request, which fails without
  the key.
- **Nothing cached, nothing leaked by the browser.** Responses carry `Cache-Control: no-store`,
  `X-Content-Type-Options: nosniff` and `Referrer-Policy: no-referrer`, so the key in the address is not passed on in
  a `Referer` header.
- **Only `www/` is served.** A path that resolves outside `www/` gets 404, including `..` and encoded forms (tested).
- **Slow and many clients.** A request must arrive within 20 seconds, at most 64 connections are served at a time, and with
  `--lan` at most 16 from one other computer (tested).
- **Text from strangers.** Log messages can hold a network name or an SMS that somebody else chose. Control characters never
  reach the terminal; entries of installed apps are ignored even if the app calls itself CommCenter; long lines made to be
  slow cost milliseconds (tested). With pymobiledevice3 a message cannot pass itself off as a separate log entry, because the
  bridge asks for JSON. The text of the fallback `idevicesyslog` has two gaps: a line inside a message that looks like the
  start of a log entry is taken for one (tested), and an app that is named CommCenter cannot be told apart, because only the
  name of a process is printed, not its path.
- **After the bridge has stopped.** The port is free then, and any program on the computer can take it, also one of another
  user account. A page that is still open asks who answers before it connects again, and goes on only with the same run of
  the same bridge (tested); after a restart, open the new address. What it cannot prevent: the browser keeps the app's
  history for the address `127.0.0.1:<port>`, not for the bridge, so if you open that address while another program holds the
  port, that program's page can read the stored history. On a computer that others use too, switch off "keep my history on
  this device" (Settings) or press "Delete my history" there when you are done.
- **No shell.** The tools are started with argument lists. `--source cmd:` runs exactly the command you typed.
- **Files stay private.** Recordings: see section 5. Files fetched by `pull` and `sysdiagnose` are set to mode 0600.
  The working folder is owner-only and emptied when the next fetch starts, when a fetch fails and when the bridge stops; what
  a killed bridge left behind is removed at the next start. Links are followed neither there nor among the fetched files.
- **Nothing keeps running.** Every tool is started in a group of its own and ended with it, also what the tool itself
  started. After `kill -9` of the bridge the stream tool ended by itself when it printed the next line (simulated).
- **Nothing leaves the computer.** The bridge has no upload code and opens no outbound connection. It talks to the
  phone through the tools (over usbmuxd's local socket) and to your browser. The app it serves keeps its own network
  features (map tiles, OpenCelliD download, community sharing); none of them runs unless you switch it on or press
  its button.
- **The phone is read, not changed.** The bridge starts a log stream, lists and copies files from the phone's
  diagnostics folder, and with `--trigger` starts a sysdiagnose. It deletes nothing on the phone.

**What `--lan` exposes.** With `--lan` the server listens on every network interface of the computer (`0.0.0.0`), not
only the one facing your Wi-Fi, and accepts the one address it prints on the `on LAN` line (other host names for the
computer are refused, tested). The connection is plain HTTP. Anyone on those networks can load the app page. Anyone
who learns the key — it travels unencrypted in every request, so anyone able to watch the traffic — can read the
status (phone name, model, iOS version, recording path) and the live feed (cells and raw packets, including SMS
packets), and can ask the bridge for a log pull or the newest sysdiagnose and download it. Use `--lan` only on a
network you control, and stop the bridge when you are done; the key changes with every start.

## 7. How it works

```
iPhone: CommCenter → unified log → log relay
   │   lockdown service com.apple.os_trace_relay, over USB through usbmuxd
   ▼
pymobiledevice3 syslog live --format json --process-name CommCenter      one JSON object per log entry
   ▼
scripts/iphone-bridge.py
   ├─ keeps baseband packets (Bin=[…]) and a few CommCenter text messages; counts the redacted ones
   ├─ recording   ~/Unidentified-live/live-<time>.ndjson.gz    every readable packet + the text lines
   ├─ terminal    decoded with scripts/ari2cells.py
   └─ http://127.0.0.1:8765   www/index.html + /api/live (the packet kinds the decoder uses + the text lines)
```

- **The service.** `com.apple.os_trace_relay` is a lockdown service that streams the phone's log; it is what the
  macOS Console app uses for a connected device (pymobiledevice3 took its stream settings from Console). The tool
  reaches it over plain usbmux: no tunnel, no root, no Developer Mode (from source). The phone sends the log entries
  of *all* processes; pymobiledevice3 drops everything that is not CommCenter on the computer (from source). While a
  stream is open the phone's processes are told to emit Info- and Debug-level messages too (from source); what that
  costs in battery has not been measured.
- **Redaction still applies.** The phone formats each message itself and replaces private values with `<private>`
  before sending it; the tool receives finished text (from source). The stream is therefore expected to show nothing
  a sysdiagnose would not, and packets need the Baseband profile either way (untested).
- **How a packet looks.** The phone writes the bytes as hex pairs in quotes, `ind: Bin=['DE C0 7E AB …']`; base64 without
  quotes is what the decoders of a log archive make of the same field. The source for the hex form is aristoteles'
  `tools/watch_syslog.py`, which reads real iPhones that way, together with Apple's format string for the message; it has not
  been seen from a phone here. The bridge takes both forms and passes on base64.
- **Timestamps.** Each entry carries the phone's clock at the moment its relay sent the entry (from source), which
  for a live stream should be close to when it was logged (not measured). The tools print local time without its offset, so
  the bridge runs them in UTC: neither the repeated hour at the end of daylight saving time nor a journey to another time
  zone can shift an entry (tested). `idevicesyslog` 1.3 passes the phone's own local time through, to the second; the bridge
  asks the phone for its offset. A time more than 2 minutes ahead of or 12 hours behind the computer's clock is replaced by
  the arrival time. If the phone's clock is off by 2 minutes or more, the page and `doctor` say so.
- **What is forwarded to the page.** Only packets the decoder acts on: cell information, cell change, signal, connection
  state, radio rejects (`ARI.09_net_cell` and one message of group 8), registration (`ARI.07_net_plmn`), packet-switched
  security status (`ARI.03_call_ps`) and incoming SMS (`ARI.04_sms`); `used()` in `scripts/ari2cells.py` decides it, for
  the QMI messages of a Qualcomm phone as well. Replies in which the modem reports a failure are only counted. That leaves
  less than a fifth of the packets (measured; the text entries come on top). The recording keeps all packets.
- **Decoding.** The page receives the packets undecoded (base64) and the text lines as they are. The design is that
  the app decodes them with the same `ARI.Decoder` and `AppleLog` code it uses for a sysdiagnose, so a live reading
  and an imported one are scored identically. The terminal feed is decoded separately by the Python reference decoder,
  `scripts/ari2cells.py`. `scripts/decoder-parity.js` checks that the two agree.
- **Reconnecting.** The bridge restarts the tool when it exits or stalls. It keeps the last 30,000 forwarded entries
  in memory (roughly five to seven and a half hours at the measured rates) with sequence numbers, so a page that reloads or
  reconnects continues where it stopped. If it was away for longer, it says how many entries it has missed; the recording has
  them. An erase in the app (Settings > Your data) empties this memory as well, so nothing comes back with the next
  connection; the recordings stay. Entries logged while the tool was down are not in the live feed; a `pull`
  afterwards can fetch them. A bridge that was started again is a new one to the page: open the address it prints.

The local API (version 2). All routes need the key.

| Route | Method | Parameters | Answer |
|---|---|---|---|
| `/api/status` | GET | – | JSON: `state` (`starting`, `connecting`, `live`, `waiting`, `ended`), `error`, `source` (`kind`, `label`, `limited`), `device` (`name`, `product`, `ios`, `build`), `stream` (counters: `lines`, `commcenter`, `packets`, `forwarded`, `private`, `text`, `info`, `bad`, `qmi`, seconds since the `last` entry and `lastPacket`, `uptime`, `dup`, `baseband`, `skew`), `session`, `seq`, `first`, `job`, `can` (`pull`, `sysdiagnose`, `wait`, `trigger`), `notes` (`[{"id","text"}]`), `record` (path or null) |
| `/api/live` | GET | `since=<sequence number>` or a `Last-Event-ID` header | Server-Sent Events. One event per entry, `id:` = sequence number, `data:` = `{"i","t","c","m","d"?}` as in the recording; an `event: status` with the status object about every 2.5 seconds; an `event: gap` with `{"from","to"}` when entries are no longer buffered |
| `/api/pull` | POST | `minutes=<5–1440>` (default 45) | Starts a log pull. One job at a time: 409 if one is running |
| `/api/sysdiagnose` | POST | `mode=newest`, `wait` or `trigger` | Starts a sysdiagnose copy |
| `/api/job` | GET | – | `{"state": "idle"\|"running"\|"done"\|"error", "kind", "msg", "name", "size"}`, while running also `bytes` and `elapsed` |
| `/api/job/cancel` | POST | – | Ends the running fetch and removes its files; 409 if there is none |
| `/api/forget` | POST | – | Used by an erase in the app: drops the buffered entries, ends a running fetch and removes its files. Recordings stay |
| `/api/job/file` | GET | – | The finished file as a download; 404 until the job is done |

## 8. Limits and unknowns

- **Only tried with one real iPhone, for about 20 minutes** (see the top of this page). Unknown: whether it works on iOS 27
  with Developer Mode off, as the tool's source implies; what the tools say when the phone is locked at the start or does not
  trust the computer (simulated); how long the stream lasts on a locked phone beyond a few minutes; how long a pull of many
  hours takes; the effect on the phone's battery.
- **It needs a cable.** The tools can in principle reach a phone over Wi-Fi (`idevicesyslog` has a `--network`
  option), but the bridge passes no such option and this has not been tried.
- **The phone must have trusted the computer** (section 2).
- **Missing encryption** cannot be detected reliably on any iPhone. The two messages of an Apple modem that speak of it say
  "encrypted" also without a connection, or never say "connected"; those of a Qualcomm modem speak of 2G and 3G only, and
  their "none" is also what an idle phone says. If the modem ever reports "not encrypted" during a connection, the bridge and
  the page show it. That they show nothing proves nothing. Measurements:
  [ios-sysdiagnose-findings.md](ios-sysdiagnose-findings.md), last section.
- **Qualcomm (QMI) iPhones** are decoded since 2026-12-30: cells, signal, rejects and silent SMS. No Qualcomm phone and no
  capture of one was available, so this has only seen made-up packets. The packets name no channel width, only 16 bits of a 4G
  channel number, and a 5G cell id often only in part.
- **A stream starts when you connect.** It cannot show the past; use `pull` or a sysdiagnose for the last half hour.
- **The fallback** delivers serving cells, rejects and silent SMS, the last two mostly without the cell, and no signal (section 4).
- **`sysdiagnose --trigger`** is untested, and its stated requirements differ between the bridge (iOS 18+) and the
  tool's help (iOS 17+).
- **`sysdiagnose` through `idevicecrashreport`** (used when pymobiledevice3 is missing) filters by name only, so by its
  options it copies every sysdiagnose on the phone before the bridge keeps the newest (simulated).
- **Several iPhones.** pymobiledevice3 refuses to choose and the bridge asks for `--udid`; `idevicesyslog` silently takes the
  first one (simulated). The page shows which phone it is.

## 9. Why the phone cannot do this by itself (yet)

An iOS app cannot read the system log. `OSLogStore` gives an app the entries of its own process; the `system` scope
exists on macOS only (Apple's documentation lists `OSLogStore.Scope.system` for macOS 12.0+ and no other platform:
https://developer.apple.com/documentation/oslog/oslogstore/scope/system). There is no API for collecting a sysdiagnose
either (Apple DTS engineer: "There isn't an API for collecting the sysdiagnose",
https://developer.apple.com/forums/thread/775543). That is why the app has to ask the user for a sysdiagnose.

There is a known way around this, and it is deliberately **not** implemented here. The lockdown services the bridge
uses over USB can also be reached from the phone itself: an app loads a *pairing file* (the trust record a computer
receives when you tap Trust), runs a loopback VPN so the phone can open a network connection to its own lockdown
service, and then speaks the same protocols a computer would. jkcoxson's `idevice` library implements them
(https://github.com/jkcoxson/idevice). SideStore uses the technique to install and refresh apps, StikDebug for
on-device debugging and live console logs (https://github.com/StikDebug/StikDebug), and Protokolle is a log viewer
built this way whose README names `os_trace_relay`, the very service this bridge reads
(https://github.com/khcrysalis/Protokolle; archived by its owner in September 2026). So on-device reading of this
stream is technically proven.

Apple has acted against it:

- In iOS 26.4 Apple changed how lockdownd validates connections, which broke the phone-connects-to-itself step. The
  library's author describes it in "I Made Apple Mad" (https://jkcoxson.com/blog/i-made-apple-mad). Workarounds were
  published afterwards, so this is a contest, not a closed door.
- StikDebug was removed from the App Store in December 2025, and its developer reported that Apple had terminated
  his developer account (https://www.ubergizmo.com/2025/12/stikdebug-pulled-appstore/). Its README still says it "is
  no longer available on the App Store".
- LocalDevVPN, the loopback VPN these tools were built around, was removed from the App Store in December 2026
  (https://github.com/jkcoxson/LocalDevVPN: "Sadly, Apple has removed LocalDevVPN from the App Store"). StosVPN, a
  second VPN used the same way, is reported to be gone as well (not confirmed by us).

Building this into Unidentified would tie the app's distribution, and the project's developer account, to a technique
Apple removes apps for, and to a mechanism that can stop working with any iOS update. It is recorded as investigated
and rejected. If Apple offers a sanctioned way to read telephony logs on the device, this decision should be
revisited.

**What the phone can do alone: a radio watch.** CoreTelephony's public API tells an app which radio technology each
SIM is using (`CTTelephonyNetworkInfo.serviceCurrentRadioAccessTechnology`: LTE, NR, Edge and so on) and notifies it
when that changes. It gives no cell identity. A fall from LTE or 5G to 2G is the classic downgrade an IMSI catcher
forces, so the app can log every change and raise a local notification when a SIM drops to 2G or 3G. *Status:* the
Swift source for this (`ios/App/App/RadioWatchPlugin.swift`, plugin `RadioWatch`, off by default) was added in the
same change as this page. Since 2026-12-30 its logic is tested and its calls are type-checked against stand-ins for Apple's
frameworks (`scripts/check-ios.sh`), and Codemagic builds it with Xcode, but it has **never been tested on a phone**: its behaviour needs a test
on a device. The notification says only that something is urgent, unless the user wants the details in it. Its known limit is stated
in the source: iOS delivers the change only while the app's process is running, so this is not a guaranteed
background monitor, and a drop that comes and goes while the app is not running is never seen.

## 10. What was run for this page

**2026-12-30, second review, after Qualcomm support was added.**

- Packets as hex pairs (section 7) were not recognised for Apple modems: a real phone would have shown none, without a remark,
  because the made-up tool and the made-up phone printed base64. All three now use the form of the phone. The packets of the
  two real captures, turned into hex, give the same result as in base64.
- A made-up day through `--source cmd:` with a recording, a page that reads and twelve connections that do not (345,600 packets
  of both kinds, 17,280 text entries, 1.4 million lines in 100 seconds): the memory stays at 67 to 69 MB
  from the middle on, at most 11 threads and 11 open files in the samples, nothing missing at the reader or in the recording. The app imported
  that recording (127 MB, 68,442 readings) in 4 seconds.
- The self-test was interrupted at a dozen different moments with Ctrl+C, `kill` and a closed terminal: no program and no
  file was left. After `kill -9` everything it started ended by itself within a minute; its folder in the temporary directory
  stays.
- The commands of sections 2 and 3 and of the test checklist, as they are printed there, against the made-up phone; not
  `--lan`, `--trigger` and the installation commands.
- The answer of the made-up phone was one that `idevicesyslog` 1.4 (Homebrew) refuses, so the self-test would have failed on
  such a computer (from source; that version has still not been run).

**2026-12-30, the review of the bridge.**

- pymobiledevice3 11.84.0 from PyPI. Against 11.83.2 only its tunnel commands changed, nothing the bridge uses.
- Every command line of the bridge except `--trigger`, with the real pymobiledevice3 and the real `idevicesyslog`,
  `ideviceinfo` and `idevicecrashreport` 1.3, against `scripts/fake-iphone.py` (`--trigger` needs a developer tunnel, which it
  does not have): normal operation, no phone, not trusted, Trust declined, locked, managed, service refused, request refused,
  several phones, cable pulled. Nothing was deleted on the made-up phone.
- `scripts/fake-pymobiledevice3.py` now prints the same text as the real tool (eight failures compared line by line, and the log line formats).
- About 25 defects were shown with a failing check, fixed, and are covered by `--selftest`. The self-test runs the real tools as
  well when they are installed, always against the made-up phone, and takes about 25 seconds.
- A day of streaming in fast motion (345,600 packets and 43,200 text entries): memory stays at 58 MB, no errors.
- The commands of the test checklist, one after the other, against the made-up phone.

**2026-12-25, the first version.**

- `python3 -I scripts/iphone-bridge.py --selftest` and `python3 -I scripts/ari2cells.py --selftest`: both print
  `selftest PASS`.
- `--source demo --port 0 --no-browser`: header and feed as in section 2; `/api/status` 200 with the key (query and
  header), 403 without it, 403 with a foreign `Host`; the page 200 without the key; `..` paths 404; `OPTIONS` 501;
  `/api/live` resumes from `since=` and from `Last-Event-ID`; `POST /api/pull` and `/api/sysdiagnose` start a job
  and report a clear error with no phone; Ctrl+C prints the summary and removes the temporary directory.
- A made-up stream through `--source cmd:` with recording: directory 0700, file 0600, header plus 13 packet entries
  and 1 text entry; replaying that file gave the same counts; the child process was gone after Ctrl+C.
- `doctor`, `pull`, `sysdiagnose`, `sysdiagnose --wait`, `sysdiagnose --trigger` and `live` with no phone, both
  without pymobiledevice3 and with pymobiledevice3 11.83.2 from a private virtual environment (usbmuxd not running):
  each stops, or in the case of `live` keeps waiting, with a message that says what to fix. With the real tool,
  `pull` and `--trigger` also echo one of the tool's own log lines first, and `doctor` reports the missing usbmuxd
  twice in different words.
- `--lan` with the demo: listens on `0.0.0.0`, prints one LAN address, answers the API there only with the key,
  refuses other host names.
- With a real iPhone, on 2026-12-30 (see the top of this page): `doctor` in 8 seconds. The live stream for about 20 minutes, without
  a long pause also while the phone was locked; the pulled cable was noticed at once and the stream came back by itself; the
  recording replayed with the same counts. `pull -m 30` in less than 20 seconds; its file was imported in a few seconds, none of it
  damaged; iOS had redacted a part of the packets although the profile was active. Recording and pull gave the same cells.
- The telephony logs of two real captures through the bridge's replay and pipeline code, and the packing step of `pull` on the
  extracted log files of a third: the same cells as from the sysdiagnose itself, no malformed packets and no decoder errors.
- The demo session reduced to Default-level packets: one event (the reject) instead of eight. Since 2026-12-30 the silent SMS is
  reported as well, with the network alone.

See also: [capturing-a-sysdiagnose.md](capturing-a-sysdiagnose.md) (the on-phone route, step by step),
[ios-sysdiagnose-findings.md](ios-sysdiagnose-findings.md) (what a capture contains and how the decoder was validated),
[security-audit-2026-11-08.md](security-audit-2026-11-08.md) (the app's import path).
