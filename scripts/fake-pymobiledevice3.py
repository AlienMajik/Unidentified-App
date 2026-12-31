#!/usr/bin/env python3
"""fake-pymobiledevice3.py — a stand-in for the `pymobiledevice3` command, to test scripts/iphone-bridge.py without an iPhone.

It implements only the sub-commands the bridge runs and prints what pymobiledevice3 11.84.0 prints for them. The log
lines are mirrored from its cli/syslog.py; the messages, the streams they go to and the exit codes were recorded by
running that version against scripts/fake-iphone.py (what this could not show, `repair` and `devmode`, comes from its source):

    syslog live [--format json|text] [--process-name NAME] [--label] [--udid ID]
    syslog collect OUT [--start-time N] [--age-limit DAYS] [--size-limit BYTES]
    lockdown info
    crash ls [PATH]        crash pull OUT [REMOTE]        crash sysdiagnose OUT [--timeout S]
    developer core-device sysdiagnose OUT
    version

To check that the log lines still match the real tool, run this file with the Python of an environment that has
pymobiledevice3 installed:   <venv>/bin/python scripts/fake-pymobiledevice3.py --check-against-real
(it formats the same entries with the real formatter and compares the lines byte for byte).

Use it through the bridge (which honours UNIDENTIFIED_PMD3):

    UNIDENTIFIED_PMD3="python3 scripts/fake-pymobiledevice3.py" python3 scripts/iphone-bridge.py --no-record

Environment:
    FAKE_PMD3_REPLAY       what `syslog live` plays: `demo` (default: ari2cells.synthetic_session() plus lines of other
                           processes), a telephony CSV from scripts/sysdiagnose2csv.sh (<name>.commcenter.csv), a full
                           unifiedlog_iterator CSV, or a recording made by the bridge (.ndjson / .ndjson.gz)
    FAKE_PMD3_SPEED        replay speed factor; 0 = as fast as possible (default 0)
    FAKE_PMD3_KEEP_TIME    1 = keep the capture's own timestamps (default: shifted so that the first line is stamped
                           now; later lines keep their distance to it, so at speeds other than 1 they run ahead of or
                           behind the wall clock)
    FAKE_PMD3_CLOCK        seconds the "phone's clock" is ahead of this computer's (default 0; negative = behind)
    FAKE_PMD3_SORT         1 / 0 = play in time order / in file order (default: time order for files under 200 MB)
    FAKE_PMD3_HOLD         seconds to stay connected and silent once everything is played; default: for ever, like the
                           real stream of a quiet phone. 0 = exit at once (exit code 0)
    FAKE_PMD3_PLAN         what successive `syslog live` runs do, comma separated; the last step repeats. Steps:
                           ok | drop@N | stall@N | end@N (play N lines, then: cable pulled / silent for ever / exit 0)
                           or one of the FAKE_PMD3_FAIL words. Needs FAKE_PMD3_STATE.
    FAKE_PMD3_STATE        a file in which the runs and the replay position are counted, so that a "replugged" run
                           continues where the last one stopped
    FAKE_PMD3_FAIL         every command fails the way the real tool does:
                           usbmuxd | nodevice | udid | untrusted | denied | locked | repair | several | devmode | timeout | empty
                           | managed | noservice | prohibited | refused | unplug | nospace | old (no --format option)
    FAKE_PMD3_SYSDIAGNOSE  a .tar.gz to hand out as the phone's sysdiagnose (default: a tiny made-up archive)
    FAKE_PMD3_LOGARCHIVE   a .logarchive directory to hand out for `syslog collect` (default: a tiny made-up one)
    FAKE_PMD3_DELAY        seconds the slow commands take (sysdiagnose, collect); default 0.2
    FAKE_PMD3_PIDFILE      a file to which every run appends its process id (to check that none is left running)

Nothing here talks to a device or to the network. Standard library only; GPL-3.0 like the rest of the repository.
"""
import base64
import csv
import datetime as dt
import gzip
import io
import json
import os
import shutil
import socket
import sys
import tarfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
MIRRORS = "11.84.0"
COMMCENTER = "/System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter"
SYSDIAGNOSE_DIR = "DiagnosticLogs/sysdiagnose"
# made-up names: a finished archive, a newer one that is still being written, and the newest finished one
OLD_ARCHIVE = "sysdiagnose_2026.01.02_03-04-05+0000_iPhone-OS_iPhone_00A000.tar.gz"
IN_PROGRESS = "IN_PROGRESS_sysdiagnose_2026.01.02_09-00-00+0000_iPhone-OS_iPhone_00A000.tar.gz"
NEW_ARCHIVE = "sysdiagnose_2026.01.02_06-07-08+0000_iPhone-OS_iPhone_00A000.tar.gz"
FAIL_TEXT = {
    "usbmuxd": "Failed to connect to usbmuxd socket. Make sure it's running.",
    "nodevice": "Device is not connected.",
    "udid": "Device not found: usbmux has no device matching udid 00000000-0000000000000000",
    "denied": "The user refused to trust this computer.",
    "locked": "Device is password protected. Please unlock and retry.",
    "repair": "The device does not recognize this computer's pairing record. Pair it again.",
    "devmode": "Developer Mode is disabled. You can try to enable it using: pymobiledevice3 amfi enable-developer-mode",
    "dropped": "Connection was terminated abruptly.",
    "managed": "A configuration profile on the device prohibits this action.",
    "prohibited": "lockdownd failed StartService: ServiceProhibited",
    "unplug": "usbmuxd rejected the Connect request: {'MessageType': 'Result', 'Number': 2}",
    "nospace": "[Errno 28] No space left on device",
    "noservice": """Failed to start service. Possible reasons are:
- If you were trying to access a developer service (developer subcommand):
    - If your device iOS version >= 16.0:
        - Make sure you first enabled "Developer Mode" via:
          > pymobiledevice3 amfi enable-developer-mode

    - Make sure the DeveloperDiskImage/PersonalizedImage is mounted (always needed on iOS < 17
      and for `developer core-device`; `developer dvt` on iOS 17+ needs only Developer Mode) via:
      > pymobiledevice3 mounter auto-mount

    - If your device iOS version >= 17.0:
        - An RSD tunnel is established automatically; no flag is needed.
        - On Linux/Windows with iOS 17.0-17.3, a privileged tunneld must be running:
          > sudo pymobiledevice3 remote tunneld
          https://doronz88.github.io/pymobiledevice3/guides/ios17-tunnels/

- Apple removed this service, or your iOS version does not support it.

- A bug. Please file a bug report:
  https://github.com/doronz88/pymobiledevice3/issues/new?assignees=&labels=&projects=&template=bug_report.md&title=
""",
}
LEVELS = {"default": "NOTICE", "notice": "NOTICE", "info": "INFO", "debug": "DEBUG", "error": "ERROR", "fault": "FAULT"}

csv.field_size_limit(1 << 30)


# ---------------------------------------------------------------- what the real tool prints

def log(level, message, logger="pymobiledevice3.__main__"):
    """One line of the tool's own logging on stderr: "<date> <time> <host> <logger>[<pid>] <LEVEL> <message>"."""
    sys.stderr.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {socket.gethostname()} {logger}[{os.getpid()}] {level} {message}\n")
    sys.stderr.flush()


def die(message, code=1):
    """A PyMobileDevice3Exception reaching __main__: the message at ERROR level, then the hint to rerun with -v (which a
    message that asks for a report already holds)."""
    log("ERROR", message)
    if "Please report it" in message:
        sys.exit(code)
    log("INFO", "Run again with -v for the full traceback (include it when reporting an issue)")
    sys.exit(code)


def json_line(epoch, message, subsystem=None, category=None, level="NOTICE", filename=COMMCENTER, image_name=None, pid=87,
              thread_id=None, image_offset=0, image_uuid=None, process_image_uuid=None, mach_timestamp=None, procid=None,
              activity_id=0, parent_activity_id=0, record_type="LOG_MESSAGE"):
    """cli/syslog.py format_json_line(): same keys in the same order, `timestamp` a naive local ISO time (microseconds
    left out when they are zero, as datetime.isoformat() does), `label` an object or null."""
    label = {"subsystem": subsystem, "category": category} if subsystem and category else None
    return json.dumps({
        "pid": pid, "procid": pid if procid is None else procid, "thread_id": thread_id,
        "timestamp": dt.datetime.fromtimestamp(epoch).isoformat(), "level": level,
        "image_name": image_name or filename, "image_offset": image_offset, "image_uuid": image_uuid,
        "process_image_uuid": process_image_uuid, "filename": filename, "mach_timestamp": mach_timestamp,
        "message": message, "label": label, "type": record_type, "activity_id": activity_id,
        "parent_activity_id": parent_activity_id}, ensure_ascii=False)


def text_line(epoch, message, subsystem=None, category=None, level="NOTICE", filename=COMMCENTER, image_name=None, pid=87, label=False, **_):
    """cli/syslog.py format_line(color=False): "<timestamp> <process>{<image>}[<pid>] <LEVEL>: <message>[ [sub][cat]]"."""
    line = (f"{dt.datetime.fromtimestamp(epoch)} {os.path.basename(filename)}{{{os.path.basename(image_name or filename)}}}[{pid}] "
            f"<{level}>: {message}")
    if label:
        line += " " + (f"[{subsystem}][{category}]" if subsystem and category else "")
    return line


# ---------------------------------------------------------------- the replay

def parse_iso(s):
    try:
        return dt.datetime.fromisoformat(s.strip().replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def uuid_text(s):
    s = (s or "").replace("-", "").lower()
    return f"{s[:8]}-{s[8:12]}-{s[12:16]}-{s[16:20]}-{s[20:]}" if len(s) == 32 else None


def as_phone(packet):
    """The bytes of a packet as the phone writes them into a log message (see scripts/fake-iphone.py); the CSVs of a decoded
    archive have base64 instead and are played as they are."""
    return "'" + packet.hex(" ").upper() + "'"


def demo_entries():
    """The session of `iphone-bridge.py --source demo`, as CommCenter would log it, between lines of other processes
    (which `--process-name CommCenter` must drop)."""
    sys.path.insert(0, HERE)
    sys.dont_write_bytecode = True
    import ari2cells as ARI
    for i, (ts, cat, p) in enumerate(ARI.synthetic_session()):
        t = parse_iso(ts)
        payload = p if isinstance(p, str) else as_phone(p)
        yield t - 0.5, dict(message=f"noise line {i}", subsystem="com.apple.SpringBoard", category="Common", level="INFO",
                            filename="/System/Library/CoreServices/SpringBoard.app/SpringBoard", pid=60)
        yield t, dict(message=f"ind: Bin=[{payload}]", subsystem="com.apple.telephony.bb", category=cat,
                      level="INFO" if cat == "ARI.09_net_cell" else "NOTICE", image_name="/usr/lib/libARI.dylib")


def recording_entries(path):
    """A bridge recording: {"t": ms, "c": category, "m": message or direction, "d": [base64]?, "s": subsystem?, "l": level?,
    "p": process path?}. Lines that are not entries (the header) are skipped."""
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                j = json.loads(line)
                t, m = float(j["t"]) / 1000, j["m"]
            except (ValueError, KeyError, TypeError):
                continue
            packet = bool(j.get("d"))
            msg = f"{m}: Bin=[{as_phone(base64.b64decode(j['d'][0]))}]" if packet else m
            cat = j.get("c") or ""
            yield t, dict(message=msg, subsystem=j.get("s") or ("com.apple.telephony.bb" if packet else "com.apple.CommCenter"),
                          category=cat or ("ct.server" if not packet else "ARI"), filename=j.get("p") or COMMCENTER,
                          level=LEVELS.get(str(j.get("l") or "").lower(), "INFO" if cat == "ARI.09_net_cell" else "NOTICE"),
                          image_name="/usr/lib/libARI.dylib" if packet else None)


def csv_entries(path):
    """A telephony CSV (Timestamp, Process, Subsystem, Category, Message) or a full unifiedlog_iterator CSV (which also has
    Log Type, PID, Thread ID, Library, Library UUID, Process UUID, Event Type). Only log messages are streamed by the
    real relay, so activity / signpost rows are left out."""
    with open(path, newline="", encoding="utf-8", errors="replace") as f:
        r = csv.DictReader(f)
        low = {(n or "").lower().strip(): n for n in r.fieldnames or []}
        c = {k: low.get(k) for k in ("timestamp", "process", "subsystem", "category", "message", "log type", "pid", "thread id",
                                     "library", "library uuid", "process uuid", "event type")}
        if not c["timestamp"] or not c["message"]:
            sys.exit(f"{path}: need Timestamp and Message columns")
        for row in r:
            if c["event type"] and (row.get(c["event type"]) or "Log") != "Log":
                continue
            t = parse_iso(row.get(c["timestamp"]) or "")
            if t is None:
                continue
            cat = (row.get(c["category"]) or "") if c["category"] else ""
            msg = row.get(c["message"]) or ""
            level = LEVELS.get((row.get(c["log type"]) or "").lower()) if c["log type"] else None
            if level is None:       # measured on real captures: net_cell packets and signal polls are Info, the rest Default
                level = "INFO" if cat == "ARI.09_net_cell" or "getSignalStrengthMeasurementsAsync" in msg else "NOTICE"

            def num(key, default=None):
                try:
                    return int(row.get(c[key]) or "") if c[key] else default
                except ValueError:
                    return default
            yield t, dict(message=msg, subsystem=(row.get(c["subsystem"]) or "") if c["subsystem"] else "", category=cat, level=level,
                          filename=((row.get(c["process"]) or "") if c["process"] else "") or COMMCENTER,
                          image_name=((row.get(c["library"]) or "") if c["library"] else "") or None, pid=num("pid", 87),
                          thread_id=num("thread id"), image_uuid=uuid_text(row.get(c["library uuid"])) if c["library uuid"] else None,
                          process_image_uuid=uuid_text(row.get(c["process uuid"])) if c["process uuid"] else None)


def replay_entries(spec, process_name):
    if spec == "demo":
        src, small = demo_entries(), True
    elif not os.path.isfile(spec):
        sys.exit(f"FAKE_PMD3_REPLAY: no such file: {spec}")
    else:
        src = recording_entries(spec) if spec.endswith((".ndjson", ".ndjson.gz", ".jsonl", ".jsonl.gz")) else csv_entries(spec)
        small = os.path.getsize(spec) < 200 << 20
    if process_name:        # the real tool filters on this side of the cable: basename of the process path
        src = ((t, e) for t, e in src if os.path.basename(e.get("filename") or COMMCENTER) == process_name)
    want_sorted = os.environ.get("FAKE_PMD3_SORT")
    if want_sorted == "1" or (want_sorted != "0" and small):
        src = iter(sorted(src, key=lambda te: te[0]))       # a live stream is in time order; a decoded archive is not
    return src


class State:
    """Run counter and replay position shared by successive runs (FAKE_PMD3_STATE)."""

    def __init__(self):
        self.path = os.environ.get("FAKE_PMD3_STATE")
        self.runs = self.pos = 0
        if self.path and os.path.exists(self.path):
            try:
                with open(self.path) as f:
                    j = json.load(f)
                self.runs, self.pos = int(j.get("runs", 0)), int(j.get("pos", 0))
            except (ValueError, OSError):
                pass

    def save(self):
        if self.path:
            with open(self.path + ".tmp", "w") as f:
                json.dump({"runs": self.runs, "pos": self.pos}, f)
            os.replace(self.path + ".tmp", self.path)


def hold(seconds=None):
    """Stay alive and silent (a connected, quiet phone) until killed or for `seconds`. (The real tool would stay for ever; this
    one goes when the test that started it was killed.)"""
    end, parent = None if seconds is None else time.time() + seconds, os.getppid()
    while (end is None or time.time() < end) and os.getppid() == parent:
        time.sleep(0.2 if end is None else max(0.0, min(0.2, end - time.time())))


def fail(kind, opts):
    """End the command the way the real tool does for this problem."""
    if kind == "untrusted":      # lockdown.py: pairing is attempted, the phone shows the Trust dialog, the tool waits
        log("INFO", "Creating host key & certificate", "pymobiledevice3.lockdown")
        log("INFO", "waiting user pairing dialog...", "pymobiledevice3.lockdown")
        hold()
    if kind == "several" and not opts.get("udid"):
        sys.stderr.write("Choose device: interactive selection requires a terminal. Candidates:\n"
                         "  <PlistUsbmuxLockdownClient ID:00000000-0000000000000001 VERSION:27.1 TYPE:iPhone18,4 PAIRED:True>\n"
                         "  <PlistUsbmuxLockdownClient ID:00000000-0000000000000002 VERSION:18.7 TYPE:iPad14,1 PAIRED:True>\n"
                         "  <PlistUsbmuxLockdownClient ID:00000000-0000000000000003 VERSION:26.1 TYPE:iPhone16,1 PAIRED:False>\n"
                         "Pass --udid or set PYMOBILEDEVICE3_UDID to choose a device non-interactively.\n")
        sys.exit(1)
    if kind == "refused":        # the service starts, then answers the request with an error
        die(("The device refused to create the log archive: RequestFailed." if "collect" in opts else
             "The device refused to start the log stream: {'Status': 'RequestFailed'}.")
            + "\nPlease report it at https://github.com/doronz88/pymobiledevice3/issues, with the output of the same command run with -v "
              "(`pymobiledevice3 -v ...`), so support for it can be added.")
    if kind == "old":            # before 9.10: no --format
        sys.stderr.write("Usage: pymobiledevice3 syslog live [OPTIONS]\nTry 'pymobiledevice3 syslog live -h' for help.\n"
                         "╭─ Error ──────────────────────────────────────────────────────────────────────╮\n"
                         "│ No such option: --format                                                     │\n"
                         "╰──────────────────────────────────────────────────────────────────────────────╯\n")
        sys.exit(2)
    if kind == "denied":
        log("INFO", "Creating host key & certificate", "pymobiledevice3.lockdown")
        log("INFO", "waiting user pairing dialog...", "pymobiledevice3.lockdown")
    if kind in FAIL_TEXT:
        die(FAIL_TEXT[kind])


def syslog_live(opts):
    state = State()
    plan = [s.strip() for s in os.environ.get("FAKE_PMD3_PLAN", "").split(",") if s.strip()]
    step = (plan[min(state.runs, len(plan) - 1)] if plan else "ok")
    state.runs += 1
    state.save()
    action, _, count = step.partition("@")
    limit = int(count) if count else None
    if action not in ("ok", "drop", "stall", "end"):
        fail(action, opts)
        sys.exit(f"FAKE_PMD3_PLAN: unknown step {step!r}")
    fmt = (opts.get("format") or "text").lower()
    speed = float(os.environ.get("FAKE_PMD3_SPEED") or 0)
    keep = os.environ.get("FAKE_PMD3_KEEP_TIME") == "1"
    entries = replay_entries(os.environ.get("FAKE_PMD3_REPLAY") or "demo", opts.get("process-name"))
    out = sys.stdout
    t0 = shift = None
    wall0 = time.time()
    n = 0
    for i, (t, e) in enumerate(entries):
        if i < state.pos:
            continue
        if limit is not None and n >= limit:
            break
        if t0 is None:
            t0, shift = t, (0.0 if keep else wall0 - t) + float(os.environ.get("FAKE_PMD3_CLOCK") or 0)
        if speed > 0:
            delay = (t - t0) / speed - (time.time() - wall0)
            if delay > 0:
                time.sleep(delay)
        line = json_line(t + shift, **e) if fmt == "json" else text_line(t + shift, label="label" in opts, **e)
        out.write(line + "\n")
        out.flush()                 # the real tool prints with flush=True
        n += 1
    state.pos += n
    state.save()
    if action == "drop":
        die(FAIL_TEXT["dropped"])
    if action == "end":
        sys.exit(0)
    if action == "stall":
        hold()
    h = os.environ.get("FAKE_PMD3_HOLD")
    hold(float(h) if h not in (None, "") else None)
    sys.exit(0)


# ---------------------------------------------------------------- the other commands

def made_up_tracev3(i):
    # not a parsable tracev3: only the marker strings the app counts, so nothing made up can turn into a cell
    return b"".join(bytes([0x10, 0, 0, 0, 0, 0, 0xA0, 0x60]) + b"com.apple.CommCenter\0ARI.09_net_cell\0" + bytes([i & 255]) * 40 for _ in range(20))


def write_logarchive(out):
    src = os.environ.get("FAKE_PMD3_LOGARCHIVE")
    if src:
        shutil.copytree(src, out, dirs_exist_ok=True)
        return
    files = {"Persist/0000000000000001.tracev3": made_up_tracev3(1), "Persist/0000000000000002.tracev3": made_up_tracev3(2),
             "Special/0000000000000003.tracev3": made_up_tracev3(3), "Signpost/0000000000000004.tracev3": made_up_tracev3(4),
             "HighVolume/0000000000000005.tracev3": made_up_tracev3(5), "logdata.LiveData.tracev3": made_up_tracev3(6),
             "timesync/0000000000000001.timesync": bytes(64), "dsc/0123456789ABCDEF0123456789ABCDEF": b"format strings " * 4096,
             "AB/CDEF0123456789ABCDEF0123456789": b"uuidtext " * 512, "Info.plist": b"<plist/>", "version.plist": b"<plist/>"}
    for rel, data in files.items():
        full = os.path.join(out, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data)


def sysdiagnose_bytes():
    src = os.environ.get("FAKE_PMD3_SYSDIAGNOSE")
    if src:
        with open(src, "rb") as f:
            return f.read()
    buf = io.BytesIO()
    top = NEW_ARCHIVE[:-len(".tar.gz")]
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for rel, data in ((f"{top}/sysdiagnose.log", b"made-up sysdiagnose for tests\n"),
                          (f"{top}/system_logs.logarchive/Persist/0000000000000001.tracev3", made_up_tracev3(1)),
                          (f"{top}/system_logs.logarchive/timesync/0000000000000001.timesync", bytes(64))):
            info = tarfile.TarInfo(rel)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def archive_name():
    src = os.environ.get("FAKE_PMD3_SYSDIAGNOSE")
    return os.path.basename(src) if src else NEW_ARCHIVE


def save_archive(out, name):
    """services/afc.py pull(): into the directory if `out` is one, else to that path."""
    dst = os.path.join(out, name) if os.path.isdir(out) else out
    with open(dst, "wb") as f:
        f.write(sysdiagnose_bytes())
    return dst


def delay():
    time.sleep(float(os.environ.get("FAKE_PMD3_DELAY") or 0.2))


def check_against_real():
    """Format the same entries with the real pymobiledevice3 (it must be importable) and with this file; they must be equal."""
    import uuid
    try:
        import importlib.metadata
        from pymobiledevice3.cli.syslog import format_json_line, format_line
        from pymobiledevice3.services.os_trace import SyslogEntry, SyslogLabel, SyslogLogLevel
    except ImportError as e:
        print(f"pymobiledevice3 is not importable here ({e}); run this with the Python of an environment that has it")
        return 2
    version = importlib.metadata.version("pymobiledevice3")
    multi = "Sent notification to 9 (of 68) clients: cellMonitorUpdate:<SubscriptionContext id=one> info:<CellInfo info=(\n        {\n        cellID = 5;\n        type = serving;\n    }\n)>"
    cases = [
        dict(epoch=1798092781.123456, message="ind: Bin=[3sB+qw==]", subsystem="com.apple.telephony.bb", category="ARI.09_net_cell", level="INFO",
             image_name="/usr/lib/libARI.dylib", pid=87, thread_id=1234, image_offset=4660, image_uuid="11111111-2222-3333-4444-555555555555",
             process_image_uuid="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", mach_timestamp=123456789),
        dict(epoch=1798092782.0, message=multi, subsystem="com.apple.CommCenter", category="5wi.cnf", level="NOTICE", pid=87),
        dict(epoch=1798092783.5, message="unrelated \u00e9 \u2014 \U0001f4f6", level="ERROR", filename="/System/Library/CoreServices/SpringBoard.app/SpringBoard",
             image_name="/x/UIKitCore", pid=60),
    ]
    bad = 0
    for c in cases:
        label = SyslogLabel(category=c["category"], subsystem=c["subsystem"]) if c.get("subsystem") else None
        entry = SyslogEntry(pid=c["pid"], timestamp=dt.datetime.fromtimestamp(c["epoch"]), level=SyslogLogLevel[c["level"]],
                            image_name=c.get("image_name") or c.get("filename", COMMCENTER), image_offset=c.get("image_offset", 0),
                            filename=c.get("filename", COMMCENTER), message=c["message"], label=label, procid=c["pid"], thread_id=c.get("thread_id"),
                            image_uuid=uuid.UUID(c["image_uuid"]) if c.get("image_uuid") else None,
                            process_image_uuid=uuid.UUID(c["process_image_uuid"]) if c.get("process_image_uuid") else None,
                            mach_timestamp=c.get("mach_timestamp"), activity_id=0, parent_activity_id=0)
        pairs = [("json", format_json_line(entry), json_line(**c))]
        for with_label in (False, True):
            pairs.append((f"text label={with_label}", format_line(entry, include_label=with_label, image_offset=False, color=False),
                          text_line(label=with_label, **c)))
        for name, real, mine in pairs:
            same = real == mine
            bad += not same
            print(("same  " if same else "DIFFER"), name, "|", c["message"][:30].replace("\n", " "))
            if not same:
                print("   real:", real[:300])
                print("   fake:", mine[:300])
    print(f"pymobiledevice3 {version}: {'all lines identical' if not bad else str(bad) + ' lines differ'} (this file mirrors {MIRRORS})")
    return 1 if bad else 0


def main(argv):
    if argv[:1] == ["--check-against-real"]:
        return check_against_real()
    if os.environ.get("FAKE_PMD3_PIDFILE"):
        with open(os.environ["FAKE_PMD3_PIDFILE"], "a") as f:
            f.write(f"{os.getpid()}\n")
    flags = {"--label": "label", "--erase": "erase", "-e": "erase", "--no-color": None, "--color": None, "-v": None, "--reconnect": None}
    valued = {"--format": "format", "--process-name": "process-name", "-pn": "process-name", "--udid": "udid", "--start-time": "start-time",
              "--age-limit": "age-limit", "--size-limit": "size-limit", "--timeout": "timeout", "-t": "timeout", "--depth": "depth",
              "-d": "depth", "--match": "match", "-m": "match", "--pid": "pid"}
    opts, pos = {}, []
    it = iter(argv)
    for a in it:
        key, eq, val = a.partition("=")
        if a in flags:
            if flags[a]:
                opts[flags[a]] = True
        elif key in valued:
            opts[valued[key]] = val if eq else next(it, "")
        elif a.startswith("-") and a != "-":
            sys.stderr.write(f"Usage: pymobiledevice3 [OPTIONS] COMMAND [ARGS]...\nError: No such option: {a}\n")
            return 2
        else:
            pos.append(a)
    cmd = tuple(pos[:2])
    kind = os.environ.get("FAKE_PMD3_FAIL") or ""
    if cmd[:1] == ("version",):
        print("9.9.1" if kind == "old" else MIRRORS + "+fake")
        return 0
    if cmd == ("syslog", "collect"):
        opts["collect"] = True
    if cmd == ("syslog", "live"):
        if kind:
            fail(kind, opts)
        syslog_live(opts)
        return 0
    if kind not in ("", "timeout", "empty") and not (kind == "refused" and cmd[0] != "syslog"):
        fail(kind, opts)
    if cmd == ("lockdown", "info"):
        # cli_common.print_json(): indent 4, sorted keys. Made-up values; the real answer also holds the identifiers.
        print(json.dumps({"BuildVersion": "24B100", "DeviceClass": "iPhone", "DeviceName": "Test iPhone", "ProductType": "iPhone18,4",
                          "ProductVersion": "27.1", "TimeIntervalSince1970": time.time(), "TimeZone": "Etc/UTC",
                          "TimeZoneOffsetFromUTC": 0.0, "UniqueDeviceID": "00000000-0000000000000001"}, sort_keys=True, indent=4))
        return 0
    if cmd == ("syslog", "collect") and len(pos) >= 3:
        os.makedirs(pos[2], exist_ok=True)
        if not pos[2].rstrip("/").endswith(".logarchive"):
            log("WARNING", "given out path doesn't end with a .logarchive - consider renaming to be able to view the file with the likes "
                "of the Console.app and the `log show` utilities", "pymobiledevice3.cli.syslog")
        delay()
        write_logarchive(pos[2])
        return 0
    if cmd == ("crash", "ls"):
        where = (pos[2] if len(pos) > 2 else "/").strip("/")
        if where == SYSDIAGNOSE_DIR and kind != "empty":     # services/afc.py dirlist(): the path as given, joined with each entry
            for name in (OLD_ARCHIVE, IN_PROGRESS, archive_name()):
                print(f"{SYSDIAGNOSE_DIR}/{name}")
        elif where == "":
            print("/DiagnosticLogs")
        return 0
    if cmd == ("crash", "pull") and len(pos) >= 3:
        remote = (pos[3] if len(pos) > 3 else "/").lstrip("/")
        if remote != f"{SYSDIAGNOSE_DIR}/{archive_name()}":
            die(f"Opcode: GET_FILE_INFO failed with status: 8 for file: {remote} (AFC status OBJECT_NOT_FOUND).")
        os.makedirs(pos[2], exist_ok=True)
        delay()
        dst = save_archive(pos[2], archive_name())
        sys.stderr.write(f"\r{archive_name()} ━━━  50% 1/2 MB 0:00:01\r{archive_name()} ━━━ 100% 2/2 MB 0:00:00\n")
        log("INFO", f"{remote} --> {dst}", "pymobiledevice3.services.crash_reports")
        return 0
    if cmd == ("crash", "sysdiagnose") and len(pos) >= 3:
        print("Press Power+VolUp+VolDown for 0.215 seconds", flush=True)
        wait = float(os.environ.get("FAKE_PMD3_DELAY") or 0.2)
        limit = float(opts["timeout"]) if opts.get("timeout") else None
        if kind == "timeout" or (limit is not None and limit < wait):
            time.sleep(min(wait, limit if limit is not None else wait))
            die("Timed out waiting for the device to start writing the sysdiagnose archive.")
        time.sleep(wait / 2)
        log("INFO", "sysdiagnose tarball creation has been started", "pymobiledevice3.services.crash_reports")
        time.sleep(wait / 2)
        dst = save_archive(pos[2], archive_name())
        log("INFO", f"{SYSDIAGNOSE_DIR}/{archive_name()} --> {dst}", "pymobiledevice3.services.crash_reports")
        return 0
    if tuple(pos[:3]) == ("developer", "core-device", "sysdiagnose") and len(pos) >= 4:
        if not os.path.exists(pos[3]):
            sys.stderr.write(f"Usage: pymobiledevice3 developer core-device sysdiagnose [OPTIONS] OUTPUT\n"
                             f"Error: Invalid value for 'OUTPUT': Path '{pos[3]}' does not exist.\n")
            return 2
        log("INFO", "Trying again over a no-root userspace tunnel since it is a developer command on an iOS 17+ device "
            "(override with PYMOBILEDEVICE3_DEFAULT_FALLBACK, or --tunnel/--userspace/--native)")
        delay()
        log("INFO", f"Operation response: preferred_filename={archive_name()!r}", "pymobiledevice3.cli.developer.core_device")
        dst = os.path.join(pos[3], archive_name()) if os.path.isdir(pos[3]) else pos[3]
        log("INFO", f"Downloading sysdiagnose to: {dst}", "pymobiledevice3.cli.developer.core_device")
        save_archive(pos[3], archive_name())
        return 0
    sys.stderr.write(f"Usage: pymobiledevice3 [OPTIONS] COMMAND [ARGS]...\nError: fake-pymobiledevice3 does not implement: {' '.join(argv)}\n")
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except BrokenPipeError:             # the reader went away (the bridge stopped): leave quietly, as a killed stream would
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except OSError:
            pass
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
