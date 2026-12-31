#!/usr/bin/env python3
"""iphone-bridge.py — live cellular data from a connected iPhone for Unidentified (Linux / macOS / WSL).

A sysdiagnose holds only about half an hour of baseband packets and takes ten minutes to make. This bridge reads
CommCenter's log lines from the phone *as they are written*, over USB, and hands them to the app:

    python3 scripts/iphone-bridge.py                  # live: opens the app in your browser, scoring every cell as it is used
    python3 scripts/iphone-bridge.py doctor           # check the cable, pairing and tools; says what to fix
    python3 scripts/iphone-bridge.py pull -m 45       # no sysdiagnose: fetch the last 45 minutes of logs (about a minute)
    python3 scripts/iphone-bridge.py sysdiagnose      # copy the newest sysdiagnose off the phone (--wait / --trigger)
                                                      # (both save to ~/Unidentified-live; -o names another folder)
    python3 scripts/iphone-bridge.py --source demo    # no iPhone: a made-up session, to see what live looks like

What it reads: the phone's own log stream, through the same service Xcode's console uses (com.apple.os_trace_relay),
via the `pymobiledevice3` command line tool (https://github.com/doronz88/pymobiledevice3, `uv tool install --managed-python
pymobiledevice3` or `pipx install pymobiledevice3`). Without it the bridge falls back to libimobiledevice's
`idevicesyslog`. Version 1.3 of that tool (what most distributions ship) shows only Default-level messages: the serving
cell, registration rejects and silent SMS. The signal and cell-info packets are logged at Info level and never arrive;
without them the decoder mostly cannot say on which cell a reject or a silent SMS happened and names the network alone.
Version 1.4 and later reads the same service as pymobiledevice3. The bridge says at start which one it uses.

What you get: always CommCenter's plaintext serving-cell updates (identity, PCI, channel, bandwidth, neighbours); with
Apple's "Baseband" logging profile installed also the raw modem packets (ARI or QMI), exactly as in a sysdiagnose. Nothing
leaves this computer: the bridge listens on 127.0.0.1 only (unless you pass --lan), and everything that comes from the
phone is handed out only for the random key that is part of the address it prints. The browser is started with a link
that works once, so the key is neither in the list of running programs nor in the browser's history.

Recording: every relevant log entry is appended to ~/Unidentified-live/live-<time>.ndjson.gz (owner-only), so a session
can be re-imported later or kept as evidence. It contains cell identities and may contain subscriber identifiers:
treat it like a sysdiagnose. --no-record turns it off.

Fetched archives (pull, sysdiagnose) are put together in ~/.cache/unidentified-bridge (owner-only, on disk rather than
in /tmp: a sysdiagnose is about 400 MB) and removed when the bridge stops, when the next one is fetched or when a fetch
fails.

--selftest needs no iPhone: it also drives the whole bridge through scripts/fake-pymobiledevice3.py.

Standard library only. GPL-3.0 like the rest of the repository; the decoding of the packets is scripts/ari2cells.py.
"""
import argparse
import atexit
import base64
import calendar
import collections
import csv
import datetime as dt
import errno
import gzip
import http.server
import itertools
import json
import math
import os
import plistlib
import re
import secrets
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.parse
import webbrowser
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
WWW = os.path.join(os.path.dirname(HERE), "www")
sys.dont_write_bytecode = True              # do not leave scripts/__pycache__ in the repository
sys.path.insert(0, HERE)
import ari2cells as ARI  # noqa: E402  (the reference decoder lives next to this file)

csv.field_size_limit(1 << 30)
VERSION = 2                                 # of the HTTP API and of the recording format; /api/status reports it as "v"
# CommCenter text messages the app's AppleLog parser understands (see www/index.html)
TEXT_RE = re.compile(r"cellMonitorUpdate|cellChanged:|getSignalStrengthMeasurements(?:Async)?[^\n]*\brsrp=")
TELEPHONY_SUBSYSTEMS = ("com.apple.telephony", "com.apple.CommCenter")
SYSDIAGNOSE_DIR = "DiagnosticLogs/sysdiagnose"
MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".json": "application/json",
        ".webmanifest": "application/manifest+json", ".png": "image/png", ".svg": "image/svg+xml", ".css": "text/css; charset=utf-8",
        ".txt": "text/plain; charset=utf-8"}
MAX_LINE = 1 << 20                          # characters; the longest log line in a real capture was about 20,000
MAX_MESSAGE = 65536                         # characters kept of a multi-line message assembled from text lines
USBMUXD_SOCKET = "/var/run/usbmuxd"         # where usbmuxd listens on Linux and macOS
USBMUXD_PATIENCE = 3.0                      # seconds usbmuxd gets for an answer; a working one needs a few thousandths
USB_DEVICES = "/sys/bus/usb/devices"        # Linux: what is plugged in, readable without any tool
STATUS_EVERY = 2.5                          # seconds between `status` events on /api/live
LOG_SINK = None                             # the self-test collects the console lines in a list instead of printing them


# Text from the phone (network names, SMS, app strings) and from the tools ends up on the console. Control characters could
# move the cursor, rename the window or answer for the user; the invisible Unicode ones could reorder or hide text.
UNPRINTABLE_RE = re.compile("[\x00-\x1f\x7f-\x9f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff\ufff9-\ufffb]")
CONSOLE = collections.deque(maxlen=2000)    # lines waiting to be printed; when nobody reads the terminal the oldest are dropped
CONSOLE_CV = threading.Condition()
CONSOLE_STATE = {"thread": None, "busy": False}


def printable(s):
    return UNPRINTABLE_RE.sub("", str(s).replace("\n", " ").replace("\t", " "))


def write_console(text):
    """Straight to the file descriptor: a thread that is stuck in print() holds a lock that aborts Python at exit."""
    out = sys.stdout
    try:
        fd = out.fileno()
    except (AttributeError, OSError, ValueError):       # captured output (the tests), or no console at all
        try:
            out.write(text)
            out.flush()
        except (AttributeError, OSError, ValueError):
            pass
        return
    data = text.replace("\n", os.linesep).encode(getattr(out, "encoding", None) or "utf-8", "replace")
    try:
        while data:
            data = data[os.write(fd, data):]
    except OSError:                         # the terminal is gone; keep working until we are told to stop
        pass


def console_writer():
    while True:
        with CONSOLE_CV:
            CONSOLE_STATE["busy"] = False
            CONSOLE_CV.notify_all()
            while not CONSOLE:
                CONSOLE_CV.wait()
            text = "".join(CONSOLE)
            CONSOLE.clear()
            CONSOLE_STATE["busy"] = True
        write_console(text)


def say(text=""):
    """Print lines of ours (they may hold a phone's or a tool's text). Never blocks and never fails: a thread of its own does
    the writing, so a terminal that is stopped (Ctrl+S, a paused pager) or gone cannot hold up the stream or the recording."""
    text = "\n".join(printable(x) for x in str(text).split("\n"))
    with CONSOLE_CV:
        if CONSOLE_STATE["thread"] is None:
            CONSOLE_STATE["thread"] = threading.Thread(target=console_writer, daemon=True)
            CONSOLE_STATE["thread"].start()
        CONSOLE.append(text + "\n")
        CONSOLE_CV.notify_all()


def flush_console(timeout=2.0):
    with CONSOLE_CV:
        CONSOLE_CV.wait_for(lambda: not CONSOLE and not CONSOLE_STATE["busy"], timeout)


atexit.register(flush_console)


def log(*a):
    line = printable(" ".join(str(x) for x in a))
    if LOG_SINK is not None:
        LOG_SINK.append(line)
    else:
        say(time.strftime("%H:%M:%S") + " " + line)


def iso_ms(ms):
    return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def human(n):
    for unit in ("bytes", "KB", "MB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.2f} GB"


def clean_text(s):
    """A string that can always be written as UTF-8 (a lone surrogate from a JSON escape cannot)."""
    return s if s.isascii() else s.encode("utf-8", "replace").decode("utf-8")


# ---------------------------------------------------------------- child processes

CHILDREN = set()
CHILDREN_LOCK = threading.Lock()
CHILDREN_CLOSED = []                        # not empty once the bridge exits: nothing may be started any more


def spawn(cmd, merge_stderr=False, env=None):
    """Start a tool: no shell, nothing on stdin (it must never stop to ask a question), files it creates owner-only, and
    in a process group of its own so that stop_child() also ends whatever the tool started. Python tools print UTF-8
    whatever the terminal uses: one emoji in a log line ends pymobiledevice3 when its output is Latin-1."""
    full_env = dict(os.environ, NO_COLOR="1", PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8:backslashreplace")
    full_env.update(env or {})
    extra = {"start_new_session": True, "umask": 0o077} if os.name == "posix" else {}
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT if merge_stderr else subprocess.PIPE,
                         text=True, encoding="utf-8", errors="replace", bufsize=1, env=full_env, **extra)
    with CHILDREN_LOCK:
        CHILDREN.add(p)
        closing = CHILDREN_CLOSED
    if closing:                             # started by a thread while the bridge is already on its way out
        stop_child(p, grace=0.5)
    return p


def group_alive(p):
    """Is anything left of the child's process group? (A tool can end and leave a helper behind that holds its output open.)"""
    if os.name != "posix":
        return False
    try:
        os.killpg(p.pid, 0)
    except OSError:                         # none left (macOS answers EPERM when only zombies are)
        return False
    return True


def stop_child(p, grace=3.0):
    """End a child and its process group: SIGTERM, then SIGKILL if something is still there after `grace` seconds; reap it.
    Safe to call more than once and from any thread: once the group is gone it is never signalled again, because its
    number may by then belong to somebody else."""
    if p is None or getattr(p, "group_gone", False):
        return
    for sig, wait in ((signal.SIGTERM, grace), (getattr(signal, "SIGKILL", signal.SIGTERM), 3.0)):
        if p.poll() is not None and not group_alive(p):
            break
        try:
            if os.name == "posix":
                os.killpg(p.pid, sig)
            else:
                p.terminate()
        except OSError:
            pass
        end = time.monotonic() + wait
        try:
            p.wait(wait)
        except subprocess.TimeoutExpired:
            pass
        while group_alive(p) and time.monotonic() < end:
            time.sleep(0.02)
    p.group_gone = True
    with CHILDREN_LOCK:
        CHILDREN.discard(p)


def stop_all_children():
    with CHILDREN_LOCK:
        todo = list(CHILDREN)
    for p in todo:
        stop_child(p, grace=1.5)


atexit.register(stop_all_children)          # whatever way the bridge ends (short of kill -9), no tool is left running
atexit.register(CHILDREN_CLOSED.append, True)       # (runs before the line above)


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def read_lines(stream, limit=MAX_LINE):
    """The lines of a text stream. A "line" longer than `limit` characters is no log entry: it is skipped instead of being
    collected in memory."""
    while True:
        line = stream.readline(limit)
        if not line:
            return
        if len(line) >= limit and not line.endswith("\n"):
            while line and not line.endswith("\n"):
                line = stream.readline(limit)
            continue
        yield line


# ---------------------------------------------------------------- tools on this computer

def find_pmd3():
    """Command prefix for pymobiledevice3, or None. UNIDENTIFIED_PMD3 overrides: a command line to use instead, or
    `none` to behave as if it were not installed (both used by the tests)."""
    env = os.environ.get("UNIDENTIFIED_PMD3")
    if env:
        return None if env.strip().lower() == "none" else shlex.split(env) or None
    exe = find_tool("pymobiledevice3")
    if exe:
        return [exe]
    try:
        import importlib.util
        if importlib.util.find_spec("pymobiledevice3"):     # -P: do not import modules from the current directory
            return [sys.executable] + (["-P"] if sys.version_info >= (3, 11) else []) + ["-m", "pymobiledevice3"]
    except Exception:  # noqa: BLE001
        pass
    return None


def find_tool(name):
    """The path of an installed command, or None. `uv tool install` and pipx put commands into ~/.local/bin, which a shell
    often has on its PATH only after the next login: a tool that was installed a minute ago is found there as well."""
    exe = shutil.which(name)
    if exe:
        return exe
    dirs = [os.environ.get("UV_TOOL_BIN_DIR"), os.environ.get("PIPX_BIN_DIR"), os.path.join(os.path.expanduser("~"), ".local", "bin")]
    if sys.platform == "darwin":
        dirs += ["/opt/homebrew/bin", "/usr/local/bin"]
    for d in dirs:
        if d and os.path.isabs(d):
            full = shutil.which(name, path=d)
            if full:
                return full
    return None


def find_idevicesyslog():
    """Command prefix for idevicesyslog, or None. UNIDENTIFIED_IDEVICESYSLOG overrides (used by the tests)."""
    env = os.environ.get("UNIDENTIFIED_IDEVICESYSLOG")
    if env:
        return shlex.split(env) or None
    exe = find_tool("idevicesyslog")
    return [exe] if exe else None


def run(cmd, timeout=20, job=None):
    """Run a short command; returns (exit code, stdout, stderr) and never raises. 127 = not installed, 124 = timed out
    (what it printed until then is still returned). With `job`, cancelling that job ends the command."""
    try:
        p = spawn(cmd)
        if job is not None:
            job.proc = p
            if job.cancelled:                          # cancel() ran while the command was being started
                stop_child(p)
    except FileNotFoundError:
        return 127, "", f"{cmd[0]}: not installed"
    except (OSError, IndexError) as e:
        return 126, "", f"cannot start {' '.join(cmd[:1])}: {getattr(e, 'strerror', None) or e}"
    try:
        out, err = p.communicate(timeout=timeout)
        return p.returncode, out, err
    except subprocess.TimeoutExpired:
        stop_child(p, grace=1.0)
        try:
            out, err = p.communicate(timeout=3)
        except Exception:  # noqa: BLE001
            out, err = "", ""
        return 124, out or "", ((err or "") + "\ntimed out").strip()
    finally:
        stop_child(p)                                  # it has ended; this is for anything it left behind


INSTALL_HINT = ("pymobiledevice3 is not installed. Install it once with one of:\n"
                "    uv tool install --managed-python pymobiledevice3\n    pipx install pymobiledevice3")
INSTALL_LINE = "pymobiledevice3 is not installed — install it with: uv tool install --managed-python pymobiledevice3  (or: pipx install pymobiledevice3)"
OLDEST_PMD3 = (9, 10)                       # the first version whose `syslog live` has --format json


def install_help():
    """INSTALL_HINT for this computer: with the command that gets uv or pipx when neither is there yet."""
    if shutil.which("uv") or shutil.which("pipx") or os.name != "posix":
        return INSTALL_HINT
    first = ("brew install pipx" if sys.platform == "darwin" else "sudo apt install pipx" if shutil.which("apt")
             else "sudo dnf install pipx" if shutil.which("dnf") else "sudo pacman -S python-pipx" if shutil.which("pacman") else None)
    if sys.platform == "darwin" and not shutil.which("brew"):
        first = "python3 -m pip install --user pipx"
    if not first:
        return INSTALL_HINT + "\n(neither uv nor pipx is installed: https://docs.astral.sh/uv/ or your package manager's pipx)"
    pipx = "python3 -m pipx" if "pip install" in first else "pipx"
    return f"pymobiledevice3 is not installed. Install it once with:\n    {first}\n    {pipx} install pymobiledevice3"


# One sentence per problem a user can run into: what is wrong and what to do about it.
MSG = {
    "usbmuxd": "usbmuxd is not running — plug the iPhone in with a data cable; on Linux it starts by itself when a device is attached (if it does not: sudo systemctl start usbmuxd)",
    "stuck": "usbmuxd is running but stuck: it answers no program, so nothing reaches the iPhone — unplug the iPhone, run  sudo pkill -9 usbmuxd , unlock the iPhone, plug it in again and tap Allow or Trust if it asks (usbmuxd starts again by itself)",
    "nodevice": "no iPhone found — plug it in with a data cable (not a charge-only one) and unlock it",
    "udid": "the iPhone selected with --udid is not connected — plug it in, or start the bridge without --udid",
    "several": "several devices are connected — unplug the others, or pass --udid <id> (list the ids with: idevice_id -l  or  pymobiledevice3 usbmux list)",
    "trust": "the iPhone has not trusted this computer yet — unlock it and tap Trust, then enter its passcode",
    "denied": "Trust was declined on the iPhone — unplug it, plug it in again and tap Trust",
    "repair": "the iPhone no longer accepts this computer's pairing — unplug it, plug it in again and tap Trust",
    "locked": "the iPhone is locked — unlock it",
    "gone": "the iPhone was disconnected — plug it back in",
    "managed": "a configuration profile on the iPhone (device management) does not allow this",
    "service": "the iPhone refused to start its log service — unlock it; if that does not help, restart the iPhone",
    "nosysdiagnose": "there is no finished sysdiagnose on the iPhone — start one first: press both volume buttons and the side button together for about a second, then release (a short vibration confirms it), and give it 3 to 10 minutes",
    "nobuttons": "no sysdiagnose was started in time — press both volume buttons and the side button together for about a second, then release (a short vibration confirms it), then try again",
    "slow": "the sysdiagnose did not finish in time — it usually takes 3 to 10 minutes; try again and keep the iPhone connected",
    "developer": "starting a sysdiagnose from the computer needs iOS 18 or later with Developer Mode switched on and the Developer Disk Image mounted (pymobiledevice3 mounter auto-mount); without that, wait for one instead and press the buttons on the iPhone",
    "old": "the installed pymobiledevice3 is too old for this — update it with: uv tool upgrade pymobiledevice3  (or: pipx upgrade pymobiledevice3)",
    "disk": "the disk is full — free some space on this computer and try again (a sysdiagnose is about 400 MB, a log archive up to 1 GB)",
}
# what the live stream does about it by itself; for a fetch or the doctor it would be a wrong promise
LIVE_TAIL = {"locked": "; the bridge carries on by itself", "gone": "; the bridge reconnects by itself"}
# Text the tools print for each problem, lower case, most specific first. pymobiledevice3 11.x: exceptions.py, lockdown.py,
# cli_common.py; libimobiledevice 1.3 / 1.4: idevicesyslog, ideviceinfo, idevicepair, idevicecrashreport.
EXPLAIN = (
    ("disk", ("no space left on device", "disk quota exceeded")),
    ("old", ("no such option", "no such command")),
    ("usbmuxd", ("failed to connect to usbmuxd socket", "unable to retrieve device list")),
    ("stuck", ("transport endpoint is not connected",)),              # pymobiledevice3 when nobody takes its connection
    ("several", ("interactive selection requires a terminal",)),
    ("udid", ("device not found:", "no device with the requested udid", "waiting for device with udid", "no device found with udid",
              "no device with udid", "device with udid", "not found!")),
    ("nodevice", ("device is not connected", "no device found", "usbmuxd does not know the device")),
    ("denied", ("refused to trust", "user denied pairing", "denied the trust dialog")),
    ("locked", ("password protected", "protected with a passcode", "passcode and retry", "passcode is set", "passcode protected")),
    ("trust", ("trust dialog", "pairing dialog", "does not trust this computer", "is not paired", "pairing prohibited")),
    ("repair", ("pairing record", "invalid hostid", "pairing with the device failed", "pairing failed", "missing pair record")),
    ("gone", ("connection was terminated abruptly", "the device closed the stream", "connection interrupted",
              "connection no longer valid", "[disconnected", "usbmuxd rejected the connect request", "usbmuxd could not connect")),
    ("nobuttons", ("timed out waiting for the device to start writing the sysdiagnose",)),
    ("slow", ("timed out waiting for the sysdiagnose to complete", "timed out collecting the sysdiagnose")),
    ("nosysdiagnose", ("afc status object_not_found", "no such file on the device")),
    ("developer", ("developer mode", "developerdiskimage", "developer disk image", "disallowed client", "needs an rsd", "rsd is required",
                   "tunneld", "userspace tunnel cannot", "failed to start service. possible reasons")),
    ("managed", ("configuration profile on the device prohibits", "mc protected")),
)
# checked last: libimobiledevice prints these after the line that holds the real reason
SERVICE_TEXT = ("failed to start com.apple", "could not start service", "could not start com.apple", "unable to start capturing",
                "unable tot start capturing", "could not start logger", "failed startservice", "refused to start the log stream",
                "refused to create the log archive")
# libimobiledevice prints lockdownd's error as a number ("Could not connect to lockdownd: -17"); the meanings are those of
# lockdownd_strerror() in libimobiledevice 1.3.
LOCKDOWN_CODE_RE = re.compile(r"lockdownd(?:: |, error code )(-\d+)|\((-\d+)\)\s*$", re.M)
LOCKDOWN_CODES = {-17: "locked", -35: "locked", -18: "denied", -19: "trust", -4: "trust", -36: "trust", -5: "repair", -20: "repair",
                  -21: "repair", -29: "repair", -31: "repair", -8: "gone", -38: "managed", -27: "service", -34: "service"}
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
# pymobiledevice3 logs as "<date> <time> <host> <logger>[<pid>] <LEVEL> <message>"
TOOL_LOG_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:[.,]\d+)? \S+ [\w.\-]+\[\d+\] (DEBUG|INFO|WARNING|ERROR|CRITICAL) ")
# not worth showing: "Run again with -v …", "Please report it at https://github.com/…", our own mark, the frame of a usage error
TOOL_CHATTER_RE = re.compile(r"^(?:Run again with -v|Please report it at |Usage: |Try '|timed out$|[╭╰─ ]+(?:Error)?[ ─╮╯]*$)")


def clean_tool_line(line):
    """A line a tool printed, without colour codes and without pymobiledevice3's log prefix."""
    return TOOL_LOG_RE.sub("", ANSI_RE.sub("", line).strip())


def error_part(lines):
    """The lines of the tool's last ERROR message when it logged one. What it said before that explains nothing any more: a
    stream that began with "waiting user pairing dialog..." and ran for an hour did not end because of the dialog."""
    last = None
    for i, line in enumerate(lines):
        m = TOOL_LOG_RE.match(ANSI_RE.sub("", line).strip())
        if m and m.group(1) in ("ERROR", "CRITICAL"):
            last = i
    return lines if last is None else lines[last:]


def explain_tool_error(lines, rc=None, about=None):
    """What a tool printed when it failed (a list of lines, or one string) → one sentence that says what to do.
    `about`: "live" for the stream, which is started again by itself; "trigger" for a sysdiagnose started from here."""
    if isinstance(lines, str):
        lines = lines.split(" | ")
    lines = [clean_tool_line(x).strip("│ ") for x in error_part(list(lines))]
    lines = [x for x in lines if x and not TOOL_CHATTER_RE.match(x)]
    text = "\n".join(lines)
    low = text.lower()

    def answer(key):
        return MSG[key] + (LIVE_TAIL.get(key, "") if about == "live" else "")
    if about != "trigger" and "failed to start service. possible reasons" in low:
        return MSG["service"]                          # twenty lines about developer services; the phone only said "invalid service"
    for key, needles in EXPLAIN:
        if any(n in low for n in needles):
            if key == "usbmuxd" and usbmuxd_state() == "stuck":       # libimobiledevice says the same whether it is stuck or not there
                key = "stuck"
            return answer(key) + (" (the tool said: " + lines[-1][:160] + ")" if key == "developer" else "")
    for m in LOCKDOWN_CODE_RE.finditer(text):
        key = LOCKDOWN_CODES.get(int(m.group(1) or m.group(2)))
        if key:
            return answer(key)
    if any(n in low for n in SERVICE_TEXT):
        return MSG["service"]
    if not lines:
        return "the tool stopped without saying why" + (f" (exit code {rc})" if rc not in (None, 0) else "")
    return "the tool reported: " + printable(" | ".join(lines[-2:]))[:300]


def usbmuxd_socket():
    """Where usbmuxd's socket is when it is a file we can look for (Linux, macOS, default address), else None."""
    if os.name != "posix" or not USBMUXD_SOCKET or os.environ.get("USBMUXD_SOCKET_ADDRESS") or os.environ.get("PYMOBILEDEVICE3_USBMUX"):
        return None
    return USBMUXD_SOCKET


def usbmuxd_state():
    """"up", "down" or "stuck"; None where we cannot tell. That its socket is there says little: a killed usbmuxd leaves it behind,
    and one that spins (github.com/libimobiledevice/usbmuxd/issues/264) takes no connection or answers none. So it is asked for
    its own id, which it knows without any iPhone."""
    path = usbmuxd_socket()
    if not path or not hasattr(socket, "AF_UNIX"):
        return None
    ask = plistlib.dumps({"MessageType": "ReadBUID", "ClientVersionString": "unidentified", "ProgName": "unidentified"})
    end = time.monotonic() + USBMUXD_PATIENCE
    while True:
        left = end - time.monotonic()
        if left <= 0:
            return "stuck"
        try:
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(left)
                s.connect(path)
                s.sendall(struct.pack("<IIII", 16 + len(ask), 1, 8, 1) + ask)
                if s.recv(16):
                    return "up"
        except (FileNotFoundError, ConnectionRefusedError):
            return "down"
        except (BlockingIOError, socket.timeout, ConnectionError):      # its queue is full, no answer, hung up
            pass
        except OSError:                                                 # not allowed to ask, a path that is too long
            return None
        time.sleep(0.1)


def device_info(udid=None, timeout=25):
    """What is plugged in: {"name", "product", "ios", "build", "via"} (the phone's name, nothing else that identifies
    it), {"error": sentence} when a tool says why not, {} when there is no tool to ask."""
    def short(v):
        return printable(v)[:80] if v is not None else None
    pmd3 = find_pmd3()
    if pmd3:
        rc, out, err = run(pmd3 + ["lockdown", "info"] + (["--udid", udid] if udid else []), timeout)
        if rc == 0:
            try:
                j = json.loads(out[out.index("{"):])
                if isinstance(j, dict) and j.get("ProductType"):
                    return {"name": short(j.get("DeviceName")), "product": short(j.get("ProductType")), "ios": short(j.get("ProductVersion")),
                            "build": short(j.get("BuildVersion")), "via": "pymobiledevice3"}
            except ValueError:
                pass
            return {"error": "pymobiledevice3 answered, but not with the phone's details"}
        return {"error": INSTALL_LINE if rc == 127 else explain_tool_error((out + "\n" + err).splitlines(), rc)}
    exe = find_tool("ideviceinfo")
    if exe:
        rc, out, err = run([exe] + (["-u", udid] if udid else []), 15)
        vals = dict(re.findall(r"^(DeviceName|ProductType|ProductVersion|BuildVersion): (.*)$", out, re.M)) if rc == 0 else {}
        if vals.get("ProductType"):
            return {"name": short(vals.get("DeviceName")), "product": short(vals["ProductType"]), "ios": short(vals.get("ProductVersion")),
                    "build": short(vals.get("BuildVersion")), "via": "libimobiledevice"}
        return {"error": explain_tool_error((out + "\n" + err).splitlines(), rc)}
    return {}


def phone_tz_offset(udid=None):
    """Seconds east of UTC of the phone's own time zone (lockdown value TimeZoneOffsetFromUTC), or None if it cannot be read."""
    exe = find_tool("ideviceinfo")
    if not exe:
        return None
    rc, out, _err = run([exe] + (["-u", udid] if udid else []) + ["-k", "TimeZoneOffsetFromUTC"], 10)
    try:
        v = float(out.strip())
        return v if rc == 0 and abs(v) <= 16 * 3600 else None
    except ValueError:
        return None


def idevicesyslog_command(exe, udid=None, help_text=None):
    """The idevicesyslog command line for the build that is installed: (command, label, limited, legacy).

    libimobiledevice 1.3.x reads com.apple.syslog_relay: Default-level messages only, no subsystem or category, the
    phone's own local time to the second (`legacy`). 1.4 and later read com.apple.os_trace_relay like pymobiledevice3:
    every level, microseconds, and with `--style ndjson` also subsystem and category. They are told apart by their
    --help text, not by the version number (distributions ship snapshots). `-x` makes the tool exit when the phone is
    unplugged, so the bridge notices. A single `-p NAME` makes 1.4+ ask the phone for that one process id, and a
    restarted CommCenter would then go silent: two names keep the filtering on this side of the cable."""
    if help_text is None:
        rc, out, err = run(exe + ["--help"], 5)
        help_text = out + err
    cmd = exe + ["--no-colors", "-x"] + (["-u", udid] if udid else [])
    if "--syslog-relay" not in help_text:
        return cmd + ["-p", "CommCenter"], "idevicesyslog 1.3 (Default-level messages only)", True, True
    cmd += ["-p", "CommCenter|CommCenterMobileHelper"]
    if "ndjson" in help_text:
        return cmd + ["--style", "ndjson"], "idevicesyslog 1.4+ (all log levels)", False, False
    return cmd, "idevicesyslog 1.4+ (all log levels, without subsystem and category)", False, False


# ---------------------------------------------------------------- log line parsing

MAX_HEADER = 400                            # characters searched for the start of an entry: on longer text these patterns get slow
MAX_TEXT = 20000                            # characters of a message that are searched, stored and forwarded
PMD3_TEXT_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d+)?) (\S+?)\{([^}]*)\}\[(\d+)\] <(\w+)>: ?")
# idevicesyslog: "Mmm dd HH:MM:SS[.ffffff] process(image)[pid] <Level>: message" — the tool strips the device name
# (lines it cannot parse keep it, so an optional name is allowed before the process). No year, no subsystem.
IDEV_RE = re.compile(r"^([A-Z][a-z]{2}) +(\d{1,2}) (\d{2}:\d{2}:\d{2})(\.\d+)? +(?:.*? )??([^\s\[\]()]+)(?:\(([^)]*)\))?\[(\d+)\] +"
                     r"<(Notice|Info|Debug|Error|Fault|Warning|Critical|Alert|Emergency|Unknown)>: ?")
MARKER_RE = re.compile(r"^\[(connected|disconnected)(?::[^\]]*)?\]\s*$")          # idevicesyslog's own status lines
LABEL_RE = re.compile(r" \[([\w.\-]+)\]\[([\w.\-]+)\]$")
MONTHS = {m: i + 1 for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())}


def process_name(path):
    """The name of the process an entry came from. Any app may call its executable "CommCenter" and log under Apple's
    subsystem names; installed apps live under /private/var, the modem's process in /System. Theirs keep a "/"."""
    name = os.path.basename(path)
    return "app/" + name if path.startswith(("/private/var/", "/var/")) else name


def local_epoch(naive, now, utc=False):
    """Epoch seconds of a naive datetime: UTC for a tool the bridge started itself (see CommandSource), else this computer's
    time zone. In the hour that happens twice when the clocks go back, the reading nearer to `now` is taken (the entries
    are live)."""
    if utc:
        return naive.replace(tzinfo=dt.timezone.utc).timestamp()
    a = naive.timestamp()
    b = naive.replace(fold=1).timestamp()
    return a if a == b or abs(a - now) <= abs(b - now) else b


def parse_json_entry(line, now=None, utc=False):
    """One JSON log line → (t_ms, process, subsystem, category, level, message), or None when the line is not a log entry.
    Understands `pymobiledevice3 syslog live --format json` (timestamp: naive local time of this computer) and
    `idevicesyslog --style ndjson` of libimobiledevice 1.4+ (timestamp with UTC offset)."""
    try:
        j = json.loads(line)
    except (ValueError, RecursionError):               # RecursionError: thousands of nested brackets
        return None
    if not isinstance(j, dict):
        return None
    now = time.time() if now is None else now
    t = None
    if isinstance(j.get("eventMessage"), str):
        msg, proc, sub, cat, level = j["eventMessage"], j.get("processImagePath"), j.get("subsystem"), j.get("category"), j.get("messageType")
        try:
            t = dt.datetime.strptime(j.get("timestamp"), "%Y-%m-%d %H:%M:%S.%f%z").timestamp()
        except (ValueError, TypeError, OverflowError):
            pass
    else:
        msg = j.get("message")
        if not isinstance(msg, str):
            return None
        lab = j.get("label") if isinstance(j.get("label"), dict) else {}
        proc, sub, cat, level = j.get("filename"), lab.get("subsystem"), lab.get("category"), j.get("level")
        try:
            d = dt.datetime.fromisoformat(j.get("timestamp"))
            t = d.timestamp() if d.tzinfo else local_epoch(d, now, utc)
        except (ValueError, TypeError, OverflowError, OSError):
            pass

    def text(v):
        return v if isinstance(v, str) else ""
    return ((now if t is None else t) * 1000, process_name(text(proc)), text(sub), text(cat), text(level), msg)


def parse_text_header(line, now=None, tzoff=None, utc=False):
    """A syslog text line → (t_ms, process, subsystem, category, level, message) if it starts a new entry, else None.
    Understands `pymobiledevice3 syslog live` text output (with or without --label) and `idevicesyslog`.

    idevicesyslog prints no year. 1.4+ prints this computer's local time with microseconds; 1.3 passes the phone's own
    local time through, to the second: `tzoff` (the phone's seconds east of UTC, if known) converts that, otherwise it
    is read as this computer's time zone. A time more than 12 hours before or 2 minutes after `now` is implausible for
    a live stream and replaced by the arrival time."""
    now = now if now is not None else time.time()
    head = line[:MAX_HEADER]
    m = PMD3_TEXT_RE.match(head)
    if m:
        try:
            t = local_epoch(dt.datetime.fromisoformat(m.group(1)), now, utc) * 1000
        except (ValueError, OverflowError, OSError):
            t = now * 1000
        return (t, m.group(2), "", "", m.group(5).capitalize(), line[m.end():])
    m = IDEV_RE.match(head)
    if m and m.group(1) in MONTHS:
        t = now * 1000
        frac = m.group(4)
        try:
            hh, mm, ss = (int(x) for x in m.group(3).split(":"))
            year = time.localtime(now).tm_year
            best = None
            for y in (year - 1, year, year + 1):                 # printed in December, read in January (or the reverse)
                try:
                    d = dt.datetime(y, MONTHS[m.group(1)], int(m.group(2)), hh, mm, ss)
                except ValueError:
                    continue
                e = local_epoch(d, now, utc and bool(frac)) if frac or tzoff is None else calendar.timegm(d.timetuple()) - tzoff
                if best is None or abs(e - now) < abs(best - now):
                    best = e
            if best is not None and -12 * 3600 <= best - now <= 120:
                t = (best + (float(frac) if frac else 0.0)) * 1000
        except (ValueError, OverflowError, OSError):
            pass
        return (t, m.group(5), "", "", m.group(8), line[m.end():])
    return None


class LineAssembler:
    """Turns a stream of lines into log entries. JSON lines are entries by themselves. In text output a message may span
    several lines (CommCenter prints dictionaries that way): lines that do not start a new entry are appended to the
    current one, which is handed on when the next entry starts or after `idle` seconds of silence.

    A stream is read as one format only, `json` or `text`; None = the format of its first entry. Messages hold text of
    strangers (a network name, an SMS), and one with a line that looks like the other format would add an entry of its own."""

    def __init__(self, sink, idle=0.3, tzoff=None, fmt=None, utc=False):
        self.sink, self.idle, self.tzoff, self.fmt, self.utc = sink, idle, tzoff, fmt, utc
        self.cur = None
        self.lock = threading.Lock()
        self.last = 0.0

    def line(self, raw):
        """Take one line. Returns False when it is not part of a log entry (a message of the tool itself)."""
        line = raw.rstrip("\r\n")
        if self.fmt != "text" and line.startswith("{") and line.endswith("}"):
            e = parse_json_entry(line, utc=self.utc)
            if e:
                self.fmt = "json"
                with self.lock:
                    self._emit()
                    self.sink(*e)
                return True
        if self.fmt == "json":
            return False
        head = parse_text_header(line, tzoff=self.tzoff, utc=self.utc) if line else None
        with self.lock:
            if head:
                self.fmt = "text"
                self._emit()
                self.cur = list(head)
            elif self.cur is None:
                return False
            elif len(self.cur[5]) < MAX_MESSAGE:
                self.cur[5] += "\n" + line
            self.last = time.monotonic()
        return True

    def _emit(self):
        e, self.cur = self.cur, None
        if e is None:
            return
        if not e[2]:                                   # `pymobiledevice3 syslog live --label` puts [subsystem][category] last
            lab = LABEL_RE.search(e[5])
            if lab:
                e[2], e[3], e[5] = lab.group(1), lab.group(2), e[5][:lab.start()]
        self.sink(*e)

    def flush(self, force=False):
        with self.lock:                                # entries are handed on under the lock: they stay in order
            if self.cur is not None and (force or time.monotonic() - self.last >= self.idle):
                self._emit()


# ---------------------------------------------------------------- the stream: classify, record, forward

class Hub:
    """Entries waiting for the browser(s): a bounded buffer with sequence numbers, so a page can reconnect and resume."""

    def __init__(self, maxlen=30000, maxbytes=64 << 20):
        self.buf = collections.deque()
        self.sizes = collections.deque()
        self.maxlen, self.maxbytes = maxlen, maxbytes
        self.seq = 0
        self.floor = 0                                  # entries up to here were erased by the user
        self.bytes = 0
        self.cv = threading.Condition()

    @property
    def first(self):
        """Sequence number of the oldest entry still buffered (seq + 1 when there is none)."""
        with self.cv:
            return self.buf[0]["i"] if self.buf else self.seq + 1

    def push(self, e):
        size = 96 + len(e.get("m") or "") + sum(len(x) for x in e.get("d") or ())
        with self.cv:
            self.seq += 1
            self.buf.append(dict(e, i=self.seq))
            self.sizes.append(size)
            self.bytes += size
            while len(self.buf) > 1 and (len(self.buf) > self.maxlen or self.bytes > self.maxbytes):
                self.buf.popleft()
                self.bytes -= self.sizes.popleft()
            self.cv.notify_all()

    def read(self, n, timeout=10.0, limit=500):
        """Entries after sequence number `n`, at most `limit`, waiting up to `timeout` seconds for the first one.
        Returns (entries, lost): `lost` entries between `n` and the first one returned are no longer buffered."""
        with self.cv:
            n = max(n, self.floor)                      # erased is not lost: no gap is reported for it
            if self.seq <= n and timeout > 0:
                self.cv.wait(timeout)
                n = max(n, self.floor)
            if self.seq <= n or not self.buf:
                return [], 0
            first = self.buf[0]["i"]
            start = max(n + 1, first)
            count = self.seq - start + 1
            if limit is not None and count > limit:
                out = list(itertools.islice(self.buf, start - first, start - first + limit))
            else:
                out = list(itertools.islice(reversed(self.buf), count))
                out.reverse()
            return out, start - (n + 1)

    def since(self, n, timeout=10.0):
        return self.read(n, timeout, None)[0]

    def forget(self):
        """The user erased the history in the app: a page that connects from now on must not get it all back."""
        with self.cv:
            self.buf.clear()
            self.sizes.clear()
            self.bytes, self.floor = 0, self.seq


def private_dir(path):
    """Create `path` for the owner only. An existing directory that other users can enter is tightened when it holds
    nothing but files of the bridge; any other directory is left as it is and a remark is returned for the console."""
    os.makedirs(path, mode=0o700, exist_ok=True)
    if os.name != "posix":
        return None
    try:
        st = os.stat(path)
        if st.st_uid != os.getuid():
            return f"{path} belongs to another user of this computer, who can delete or replace the recordings in it (not read them)"
        if not st.st_mode & 0o077:
            return None
        if all(re.match(r"^(live-.*\.ndjson\.gz|iphone-logs_.*\.tar|sysdiagnose_.*\.tar\.gz)$", n) for n in os.listdir(path)):
            os.chmod(path, 0o700)
            return None
        return f"{path} is open to other users of this computer (mode {st.st_mode & 0o777:o}); the recording itself is owner-only"
    except OSError:
        return None


class Recorder:
    """The session on disk: one JSON object per line, gzip-compressed, readable by the owner only. The first line
    describes the recording, every later line is an entry as it is sent to the app."""

    def __init__(self, path, meta):
        self.warning = private_dir(os.path.dirname(os.path.abspath(path)))
        stem, ext = (path[:-len(".ndjson.gz")], ".ndjson.gz") if path.endswith(".ndjson.gz") else (path, "")
        fd = None
        for n in range(1000):                          # never write into an existing recording (two bridges, same second)
            self.path = path if n == 0 else f"{stem}-{n}{ext}"
            try:
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
                break
            except FileExistsError:
                continue
        if fd is None:
            raise OSError(f"cannot create a new recording next to {path}")
        self.raw = os.fdopen(fd, "wb")
        self.f = gzip.open(self.raw, "wt", encoding="utf-8", errors="replace")
        self.lock = threading.Lock()
        self.n = 0
        self.error = None
        self.dirty = False
        self.last_flush = time.monotonic()
        self.write(dict({"unidentified": "live-recording", "v": VERSION, "started": iso_ms(time.time() * 1000)}, **meta))

    def write(self, obj):
        with self.lock:
            if self.f is None:
                return
            try:
                self.f.write(json.dumps(obj, separators=(",", ":"), ensure_ascii=False) + "\n")
                self.n += 1
                self.dirty = True
                if time.monotonic() - self.last_flush > 5:
                    self._flush()
            except (OSError, ValueError) as e:
                self._failed(e)

    def _flush(self):
        """What is on disk is readable up to here, even if the bridge is killed (replay accepts a missing gzip trailer)."""
        self.f.flush()
        self.dirty, self.last_flush = False, time.monotonic()

    def _failed(self, e):
        """Disk full, file system gone: keep streaming, stop recording, and say so: on the console and in the app."""
        self.error = f"recording stopped, its last seconds may be missing: {getattr(e, 'strerror', None) or e} ({self.path})"
        self._close()
        log("•", self.error)

    def tick(self, now=False):
        """Called every moment by the main loop: what was written more than 5 s ago reaches the disk even if nothing follows."""
        with self.lock:
            if self.f is not None and self.dirty and (now or time.monotonic() - self.last_flush > 5):
                try:
                    self._flush()
                except (OSError, ValueError) as e:
                    self._failed(e)

    def _close(self):
        """Returns the first error: closing writes the last block and the gzip trailer."""
        f, raw, self.f = self.f, self.raw, None
        failed = None
        for x in (f, raw):
            try:
                if x is not None:
                    x.close()
            except (OSError, ValueError) as e:
                failed = failed or e
        return failed

    def close(self):
        with self.lock:
            if self.f is not None:
                e = self._close()
                if e:
                    self._failed(e)


class Pipeline:
    """Takes every CommCenter log entry, keeps the ones that matter, forwards them to the app and prints what changes."""

    def __init__(self, hub, recorder=None, quiet=False, record_all=False, hints=True):
        self.hub, self.rec, self.quiet, self.record_all, self.hints = hub, recorder, quiet, record_all, hints
        self.stats = collections.Counter()
        self.dec = ARI.Decoder(None)
        self.started = time.monotonic()                # intervals never use the wall clock: it can be set while we run
        self.last_entry = 0.0
        self.last_packet = 0.0
        self.last_private = 0.0
        self.private_run = 0        # redacted packets since the last readable one
        self.baseband = "none"      # "readable" | "redacted" | "none": are baseband packets arriving in plaintext?
        self.skews = collections.deque(maxlen=64)   # entry time minus arrival time (seconds) of the latest entries
        self.shown = {}             # what the console last printed per kind, to print only changes
        self.lock = threading.Lock()
        self.recent = collections.deque()
        self.recent_set = set()
        self.fresh = False          # set by the bridge before each (re)connection
        self.on_up = None           # called once per connection, on its first CommCenter entry

    def feed(self, t, proc, sub, cat, level, msg):
        with self.lock:
            try:
                self._feed(t, proc, sub, cat, level, msg)
            except Exception:  # noqa: BLE001 - one odd entry must never stop the stream
                self.stats["errors"] += 1

    def connected(self):
        """The tool reports that the phone is attached, before any log line arrived."""
        with self.lock:
            self._up()

    def skew(self):
        """Seconds the entries' clock (the phone's) is ahead of this computer's, or None before the first entry. An entry
        can only arrive late, never early, so the largest difference among the latest entries is the best reading:
        older ones are backlog or were held up on the way."""
        with self.lock:
            return max(self.skews) if self.skews else None

    def _up(self):
        if self.fresh:
            self.fresh = False
            if self.on_up:
                self.on_up()

    def _duplicate(self, t, text):
        """True if this very entry (same millisecond, same text) was seen a moment ago. The legacy syslog relay repeats
        its backlog every time the tool is restarted, and a log archive can hold the same entry twice."""
        key = (t, hash(text))
        if key in self.recent_set:
            return True
        self.recent.append(key)
        self.recent_set.add(key)
        if len(self.recent) > 4096:
            self.recent_set.discard(self.recent.popleft())
        return False

    def _feed(self, t, proc, sub, cat, level, msg):
        st = self.stats
        st["lines"] += 1
        if "/" in proc:                                 # an installed app (see process_name), whatever it calls itself
            return
        if proc and proc != "CommCenter" and not sub.startswith(TELEPHONY_SUBSYSTEMS) and not cat.startswith(("ARI", "QMI")):
            return
        st["commcenter"] += 1
        now, tick = time.time(), time.monotonic()
        self.last_entry = tick
        self._up()
        t = int(round(t))
        if not 946684800000 <= t <= 4102444800000:      # outside 2000..2100: not a usable clock reading
            t = int(now * 1000)
        self.skews.append(t / 1000 - now)
        if level.lower() == "info":
            st["info"] += 1
        msg, cat = clean_text(msg), clean_text(cat)
        if "Bin=" in msg:
            qmi = ARI.is_qmi(cat, msg)                  # a Qualcomm modem: categories qmux, qmux1, …; idevicesyslog has none
            if qmi:
                st["qmi"] += 1
                self.hint("qmi", NOTE_QMI)
            if "<private>" in msg:
                st["private"] += 1
                self.last_private = tick
                self.private_run += 1
                if self.private_run == 20 and self.baseband != "redacted":
                    self.baseband = "redacted"
                    self.hint(None, NOTE_EXPIRED if st["packets"] else NOTE_REDACTED)
                return
            # A phone writes the bytes of a packet as hex pairs ('DE C0 7E AB …'), whatever tool reads its log; base64 comes from
            # decoded archives and our own recordings. The app and the recording always get base64.
            direction, payload = ARI.bin_text(msg, qmi)
            if not payload:
                return
            try:
                raw = ARI.bin_bytes(payload)
                rec, b64 = ARI.read_packet(raw, qmi, direction), base64.b64encode(raw).decode()
            except Exception:  # noqa: BLE001 - a malformed packet is counted, never fatal
                rec = {"kind": "error"}
            if rec["kind"] == "error":
                st["bad"] += 1
                return
            if self._duplicate(t, f"{rec['sim']} {b64}" if qmi else b64):      # only the text says which SIM a QMI packet is about
                st["dup"] += 1
                return
            st["packets"] += 1
            self.last_packet = tick
            self.private_run = 0
            if self.baseband != "readable":
                self.baseband = "readable"
                self.hint(None, "Baseband packets are readable: the Baseband logging profile is active.")
            e = {"t": t, "c": cat or ("qmux" if qmi else "ARI"), "m": direction, "d": [b64]}
            if self.rec:
                self.rec.write(e)
            if ARI.used(rec):
                st["forwarded"] += 1
                self.hub.push(e)
                try:
                    self.dec.packet(iso_ms(t), e["c"], direction, rec)
                    for r in self.dec.drain():
                        self.show(r)
                except Exception:  # noqa: BLE001 - the console feed must not stop the stream
                    st["decode_errors"] += 1
        elif TEXT_RE.search(msg, 0, MAX_TEXT):
            if self._duplicate(t, msg):
                st["dup"] += 1
                return
            st["text"] += 1
            msg = msg[:MAX_TEXT]
            e = {"t": t, "c": cat, "m": msg}
            if self.rec:
                self.rec.write(e)
            self.hub.push(e)
            if "cellMonitorUpdate" in msg and self.baseband != "readable":
                self.show_text(msg)
        elif self.record_all and self.rec:
            self.rec.write({"t": t, "c": cat, "s": clean_text(sub), "l": level, "m": msg[:MAX_TEXT]})

    def hint(self, key, text):
        """Print a remark; with a key, only the first time."""
        if not self.hints or (key is not None and key in self.shown):
            return
        if key is not None:
            self.shown[key] = True
        log("•", text)

    def show(self, r):
        if self.quiet:
            return
        ev = r["event"]
        if ev == "cell":
            ident = (r["tech"], r["mcc"], r["mnc"], r["tac"], r["cell"], r["pci"], r["earfcn"], r["bandwidth"])
            if self.shown.get("cell") == ident:
                return
            self.shown["cell"] = ident
            log(f"serving  {r['tech']} {r['mcc']}-{r['mnc']}  area {r['tac'] if r['tac'] != '' else '?'}  cell {r['cell']}"
                + (f"  PCI {r['pci']}" if r["pci"] != "" else "") + (f"  channel {r['earfcn']}" if r["earfcn"] != "" else "")
                + (f"  {r['bandwidth']} MHz" if r["bandwidth"] != "" else "") + (f"  {r['rsrp']} dBm" if r["rsrp"] != "" else ""))
        elif ev == "reject":
            log(f"REJECT   {r['reject']}  (cell {r['cell'] or 'not known'})")
        elif ev == "cipher":
            if self.shown.get("cipher") != (r["cell"], r["cipher"]):
                self.shown["cipher"] = (r["cell"], r["cipher"])
                on = r["cipher"] == "enciphered"
                log(("CIPHER   the modem says \"enciphered\"" if on else f"CIPHER   {r['cipher']}") + f" on {r['tech']} cell {r['cell']}"
                    + ("  (no proof: an iPhone does not reliably report missing encryption)" if on else "  ← reported as not encrypted"))
        elif ev == "silent_sms":
            log(f"SMS      silent (type 0) SMS  (cell {r['cell'] or 'not known'})")

    def show_text(self, msg):
        """Without packets the console still shows the serving cell from CommCenter's plaintext update."""
        if self.quiet:
            return
        at = msg.find("type = serving;")
        start = msg.rfind("{", 0, at) if at >= 0 else -1
        end = msg.find("}", at)
        if start < 0 or end < 0 or "}" in msg[start:at]:
            return
        # split, not matched: the obvious pattern took 36 s for one hostile message of 60 KB
        kv = {k.strip(): v.strip()[:40] for k, eq, v in (x.partition("=") for x in msg[start + 1:end].split(";")) if eq}
        ident = (kv.get("rat"), kv.get("mcc"), kv.get("mnc"), kv.get("tac"), kv.get("cellID"), kv.get("pid"))
        if not kv.get("cellID") or self.shown.get("cell_text") == ident:
            return
        self.shown["cell_text"] = ident
        log(f"serving  {kv.get('rat', '?')} {kv.get('mcc', '?')}-{kv.get('mnc', '?')}  area {kv.get('tac', '?')}  cell {kv.get('cellID')}"
            + (f"  PCI {kv['pid']}" if kv.get("pid") else ""))

    def snapshot(self):
        st, now = self.stats, time.monotonic()
        return {"lines": st["lines"], "commcenter": st["commcenter"], "packets": st["packets"], "forwarded": st["forwarded"],
                "private": st["private"], "text": st["text"], "info": st["info"], "bad": st["bad"], "qmi": st["qmi"], "dup": st["dup"],
                "baseband": self.baseband,
                "last": round(now - self.last_entry, 1) if self.last_entry else None,
                "lastPacket": round(now - self.last_packet, 1) if self.last_packet else None,
                "uptime": round(now - self.started)}


NOTE_REDACTED = ("Baseband packets arrive redacted (<private>): Apple's Baseband logging profile is not installed, or it has expired "
                 "(it lasts 7 days). Serving-cell updates still work; rejects and silent SMS need the profile.")
NOTE_EXPIRED = ("Baseband packets were readable and now arrive redacted (<private>): the Baseband logging profile has expired or was "
                "removed (it lasts 7 days). Install it again to keep rejects and silent SMS.")
NOTE_QMI = ("This iPhone has a Qualcomm modem (QMI packets). Decoding them is new and untested on a real "
            "iPhone: check important findings against another source. Missing encryption is not visible in these packets. "
            "They do not give the channel width either, and 5G cell IDs are often incomplete.")
NOTE_LIMITED = ("idevicesyslog 1.3 delivers Default-level messages only: you see the serving cell, registration rejects and silent SMS, the last "
                "two mostly without the cell, but no signal strength. Install pymobiledevice3 for the full stream.")


# ---------------------------------------------------------------- sources

class Source:
    """Where the log entries come from. run() blocks until the source ends; `error` then says why (None = clean end)."""
    kind = "?"
    label = "?"
    limited = False        # True when Info-level entries cannot arrive (idevicesyslog 1.3)

    def __init__(self):
        self.error = None
        self.proc = None
        self.stopping = False
        self.on_notice = None   # called with a sentence while the tool waits for the user (Trust dialog, passcode)

    def stop(self):
        self.stopping = True
        stop_child(self.proc)


ON_PHONE = ("pymobiledevice3", "idevicesyslog")          # source kinds that read a phone (not a replay, not a command of the user's)
# idevicesyslog prints one of these when it cannot read the log, and then keeps running without ever trying again
GAVE_UP = ("could not start logger", "could not connect to lockdownd", "could not start service", "unable to start capturing", "unable tot start capturing")
NOTICES = (("pairing dialog", "trust"), ("trust dialog", "trust"), ("waiting for device with udid", "udid"), ("passcode protected", "locked"))


class CommandSource(Source):
    """A child process that prints log lines (JSON or text) on stdout."""

    def __init__(self, cmd, kind, label, limited=False, stall=0.0, tz=None, fmt=None):
        super().__init__()
        self.cmd, self.kind, self.label, self.limited, self.stall, self.tz, self.fmt = cmd, kind, label, limited, stall, tz, fmt
        self.err_tail = collections.deque(maxlen=60)    # pymobiledevice3's longest message has 20 lines, the reason in the first
        self.notice = None
        self.gave_up = False

    def note(self, line):
        """A line of the tool itself (not a log entry): remembered for the error message, shown at once if it asks for the user."""
        if not clean_tool_line(line):
            return
        self.err_tail.append(line)
        low = line.lower()
        for needle, key in NOTICES:
            text = MSG[key] + LIVE_TAIL.get(key, "")
            if needle in low and self.notice != text:
                self.notice = text
                if self.on_notice:
                    self.on_notice(text)
        if self.kind == "idevicesyslog" and any(x in low for x in GAVE_UP):
            self.gave_up = True

    def run(self, pipeline):
        self.error = self.notice = None
        self.gave_up = False
        self.err_tail.clear()
        if not self.cmd:
            self.error = "no command given"
            self.stopping = True
            return
        tzoff = self.tz() if self.tz else None
        # The tools print this computer's local time without its offset. Run in UTC there is nothing to misread: not in the hour
        # that happens twice, and not after a journey to another time zone (this process would still use the old one).
        utc = self.kind in ON_PHONE
        try:
            proc = self.proc = spawn(self.cmd, env={"TZ": "UTC0"} if utc else None)
        except FileNotFoundError:
            self.error = f"{self.cmd[0]} is not installed"
            return
        except OSError as e:
            self.error = f"cannot start {self.cmd[0]}: {e.strerror or e}"
            return
        if self.stopping:                             # stop() ran while the tool was being started and did not see it
            stop_child(proc)
        seen = [time.monotonic()]
        stalled = []

        def entry(*e):
            self.notice = None                        # the user has answered the phone's question
            pipeline.feed(*e)
        asm = LineAssembler(entry, tzoff=tzoff, fmt=self.fmt, utc=utc)

        def drain_err():
            for line in read_lines(proc.stderr):
                self.note(line)

        def ticker():
            while proc.poll() is None:
                time.sleep(0.15)
                asm.flush()
                if self.gave_up:
                    time.sleep(0.2)               # the rest of its message
                    stop_child(proc)
                    return
                # quiet for too long: end the tool, the bridge starts it again. Not while it waits for the user: a restart
                # would only ask the same question again
                if self.stall and not self.notice and time.monotonic() - seen[0] > self.stall:
                    stalled.append(1)
                    stop_child(proc)
                    return
            time.sleep(0.5)                       # it has ended; a helper it left behind may hold its output open
            stop_child(proc)

        err_reader = threading.Thread(target=drain_err, daemon=True)
        err_reader.start()
        threading.Thread(target=ticker, daemon=True).start()
        try:
            for line in read_lines(proc.stdout):
                seen[0] = time.monotonic()
                m = MARKER_RE.match(line) if self.kind != "pymobiledevice3" else None
                if m:
                    if m.group(1) == "connected":
                        self.err_tail.clear()         # "Waiting for device with UDID …" has been answered
                        if hasattr(pipeline, "connected"):
                            pipeline.connected()
                    else:
                        self.err_tail.append("[" + m.group(1) + "]")
                elif not asm.line(line):
                    self.note(line)                   # the tool's own messages (some print errors on stdout)
            asm.flush(force=True)
        finally:
            stop_child(proc)                          # reaps it; ends it if we got here through an exception
        err_reader.join(2.0)                          # its last words (the reason it stopped) may still be on their way
        for f in (proc.stdout, proc.stderr) if not err_reader.is_alive() else (proc.stdout,):
            f.close()
        if self.stopping:
            return
        if self.kind == "command" and proc.returncode == 0 and not stalled:
            self.stopping = True                      # a command of the user's that ended well is done, like a replay
            return
        if stalled:
            self.error = self.notice or f"no log lines for {int(self.stall)} s — restarting the log stream"
        elif self.err_tail or proc.returncode:
            self.error = explain_tool_error(list(self.err_tail), proc.returncode, "live")
        else:                                         # idevicesyslog -x --style ndjson says nothing when the phone is unplugged
            self.error = MSG["gone"] + LIVE_TAIL["gone"] if utc else "the log stream ended"


class StdinSource(Source):
    kind, label = "stdin", "standard input"

    def run(self, pipeline):
        try:
            sys.stdin.reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
        asm = LineAssembler(pipeline.feed)
        for line in read_lines(sys.stdin):
            asm.line(line)
        asm.flush(force=True)
        self.stopping = True            # standard input ends once


class ReplaySource(Source):
    """Replays a saved capture as if it were happening now: a telephony CSV from scripts/sysdiagnose2csv.sh
    (<name>.commcenter.csv), a recording made by this bridge (.ndjson / .ndjson.gz) or the built-in demo session."""
    kind = "replay"

    def __init__(self, path, speed=20.0, keep_time=False):
        super().__init__()
        self.path, self.speed, self.keep_time = path, speed, keep_time
        self.label = "demo session" if path == "demo" else "replay of " + os.path.basename(path)

    def rows(self):
        if self.path == "demo":
            out = []
            for ts, cat, p in ARI.synthetic_session():
                payload = p if isinstance(p, str) else base64.b64encode(p).decode()
                t = dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() * 1000
                out.append((t, "CommCenter", "com.apple.telephony.bb", cat, "Default", f"ind: Bin=[{payload}]"))
            return out
        if self.path.endswith((".ndjson", ".ndjson.gz", ".jsonl", ".jsonl.gz")):
            opener = gzip.open if self.path.endswith(".gz") else open
            out = []
            with opener(self.path, "rt", encoding="utf-8", errors="replace") as f:
                try:
                    for line in read_lines(f):
                        try:
                            j = json.loads(line)
                            t, m = float(j["t"]), j["m"]
                            if not isinstance(m, str) or not math.isfinite(t):
                                continue
                            msg = f"{m}: Bin=[{j['d'][0]}]" if j.get("d") else m
                            out.append((t, "CommCenter", str(j.get("s") or ""), str(j.get("c") or ""), str(j.get("l") or ""), msg))
                        except (ValueError, KeyError, TypeError, IndexError, OverflowError, RecursionError):
                            continue        # the header line, or something that is not an entry
                except (EOFError, zlib.error, OSError):
                    if not out:
                        raise
                    # a recording cut off when the bridge was killed: what was flushed to disk is still good
            return sorted(out, key=lambda r: r[0])
        out = []
        with open(self.path, newline="", encoding="utf-8", errors="replace") as f:
            r = csv.DictReader(f)
            fields = r.fieldnames or []
            c_ts, c_sub, c_cat, c_proc, c_msg = (ARI.col(fields, "Timestamp", "timestamp", "time"), ARI.col(fields, "Subsystem"),
                                                 ARI.col(fields, "Category"), ARI.col(fields, "Process"), ARI.col(fields, "Message"))
            c_lvl = ARI.col(fields, "Log Type", "Level")
            if not c_msg or not c_ts:
                raise ValueError(f"{self.path}: need Timestamp and Message columns (got {fields})")
            for row in r:
                msg = row.get(c_msg) or ""
                if "Bin=" not in msg and not TEXT_RE.search(msg):
                    continue
                d = ARI.parse_ts(ARI.norm_ts(row.get(c_ts) or ""))
                if d is None:
                    continue
                out.append((d.timestamp() * 1000, os.path.basename(row.get(c_proc) or "CommCenter") if c_proc else "CommCenter",
                            row.get(c_sub) or "" if c_sub else "", row.get(c_cat) or "" if c_cat else "", row.get(c_lvl) or "" if c_lvl else "", msg))
        return sorted(out, key=lambda r: r[0])

    def run(self, pipeline):
        self.stopping = True            # a replay ends once, however it ends: the bridge does not start it again
        try:
            rows = self.rows()
        except (OSError, ValueError, EOFError, zlib.error, csv.Error) as e:
            self.error = f"cannot read {self.path}: {getattr(e, 'strerror', None) or e}"
            return
        if not rows:
            self.error = "nothing to replay in " + self.path
            return
        self.stopping = False
        t0, begun = rows[0][0], time.monotonic()
        shift = 0 if self.keep_time else time.time() * 1000 - t0
        for t, proc, sub, cat, level, msg in rows:
            if self.stopping:
                return
            if self.speed > 0:
                delay = (t - t0) / 1000 / self.speed - (time.monotonic() - begun)
                if delay > 0:
                    time.sleep(min(delay, 5))
            pipeline.feed(t + shift, proc, sub, cat, level, msg)
        self.stopping = True


UDID_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z\-]{7,63}$")


def make_source(args):
    spec = args.source
    if args.udid and not UDID_RE.match(args.udid):          # it becomes an argument of a tool: never one that starts with a dash
        sys.exit("--udid does not look like a device id (letters, digits and dashes) — list the connected ones with: idevice_id -l")
    pmd3 = find_pmd3()
    udid = ["--udid", args.udid] if args.udid else []
    if spec == "auto":
        spec = "pymobiledevice3" if pmd3 else "idevicesyslog" if find_idevicesyslog() else None
        if spec is None:
            sys.exit(install_help() + "\n(or, for the limited fallback, install libimobiledevice: package libimobiledevice-utils, on a Mac: brew install libimobiledevice)")
    if spec == "pymobiledevice3":
        if not pmd3:
            sys.exit(install_help())
        return CommandSource(pmd3 + ["syslog", "live", "--format", "json", "--process-name", "CommCenter"] + udid, "pymobiledevice3",
                             "pymobiledevice3 (all log levels)", stall=args.stall, fmt="json")
    if spec == "idevicesyslog":
        exe = find_idevicesyslog()
        if not exe:
            sys.exit("idevicesyslog is not installed (package libimobiledevice-utils)")
        cmd, label, limited, legacy = idevicesyslog_command(exe, args.udid)
        return CommandSource(cmd, "idevicesyslog", label, limited=limited, stall=args.stall, fmt="json" if "ndjson" in cmd else "text",
                             tz=(lambda: phone_tz_offset(args.udid)) if legacy else None)
    if spec == "stdin" or spec == "-":
        return StdinSource()
    if spec == "demo":
        return ReplaySource("demo", args.speed, args.keep_time)
    if spec.startswith("replay:"):
        return ReplaySource(os.path.expanduser(spec[7:]), args.speed, args.keep_time)
    if spec.startswith("cmd:"):
        try:
            cmd = shlex.split(spec[4:])
        except ValueError as e:
            sys.exit(f"--source cmd: cannot read the command ({e})")
        if not cmd:
            sys.exit("--source cmd: needs a command after the colon, e.g. --source 'cmd:cat saved-log.txt'")
        return CommandSource(cmd, "command", "command: " + spec[4:][:60])
    sys.exit(f"unknown --source {spec!r} (auto, pymobiledevice3, idevicesyslog, stdin, demo, replay:<file>, cmd:<command>)")


# ---------------------------------------------------------------- one-off jobs: log pull, sysdiagnose

def work_base(create=True):
    """Where fetched archives are put together: an owner-only directory on disk (a sysdiagnose is about 400 MB and /tmp
    is often RAM). None if it cannot be created or is not ours alone (a shared XDG_CACHE_HOME); the system's temporary
    directory is used then."""
    root = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    base = os.path.join(root, "unidentified-bridge")
    try:
        if create:
            os.makedirs(base, mode=0o700, exist_ok=True)
        if os.path.islink(base) or not os.path.isdir(base):
            return None
        if os.name == "posix":
            if os.lstat(base).st_uid != os.getuid():
                return None
            os.chmod(base, 0o700)
        return base
    except OSError:
        return None


def sweep_work_dirs():
    """Remove what an earlier bridge left behind when it was killed: job-<pid>-… of a process that no longer runs."""
    base = work_base(create=False)
    if not base:
        return
    try:
        names = os.listdir(base)
    except OSError:
        return
    for name in names:
        m = re.match(r"^job-(\d+)-", name)
        if m and int(m.group(1)) != os.getpid() and not pid_alive(int(m.group(1))):
            shutil.rmtree(os.path.join(base, name), ignore_errors=True)


def dir_bytes(path):
    total = 0
    for root, _dirs, files in os.walk(path or ""):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


PROMPT_BUTTONS = ("waiting for you: press both volume buttons and the side button together for about a second, then release "
                  "(a short vibration confirms it)")


def progress_text(line):
    """What to show for a line a fetch tool printed, or None to keep the current message. The tools' own wording stays out
    of the app (pymobiledevice3 says "Press Power+VolUp+VolDown for 0.215 seconds"; Apple says about a second)."""
    low = line.lower()
    if "press power+volup+voldown" in low:              # printed once the tool is connected to the phone and waiting
        return PROMPT_BUTTONS
    if "tarball creation has been started" in low:
        return "the iPhone is collecting the sysdiagnose — usually 3 to 10 minutes; keep it connected"
    if " --> " in line:
        return "copied " + os.path.basename(line.split(" --> ")[0].strip())
    if low.startswith(("copy: ", "move: ")):
        return "copied " + os.path.basename(line.split(": ", 1)[1].strip())
    if "downloading sysdiagnose to" in low:
        return "copying the sysdiagnose to this computer…"
    if "pairing dialog" in low:
        return MSG["trust"]
    return None


class Job:
    """One long-running fetch at a time (log archive or sysdiagnose); the page polls /api/job and then downloads the file."""

    def __init__(self):
        self.lock = threading.Lock()
        self.state, self.kind, self.msg, self.file, self.name, self.tmp = "idle", None, "", None, None, None
        self.proc = None
        self.cancelled = False
        self.started = None
        self.thread = None

    def snapshot(self):
        with self.lock:
            out = {"state": self.state, "kind": self.kind, "msg": self.msg, "name": self.name, "size": None}
            f, tmp, running, started = self.file, self.tmp, self.state == "running", self.started
        if f:
            try:
                out["size"] = os.path.getsize(f)
            except OSError:
                pass
        if running:
            out["bytes"] = dir_bytes(tmp)              # how much has arrived on this computer so far
            out["elapsed"] = round(time.monotonic() - (started or time.monotonic()))
        return out

    def start(self, kind, fn):
        with self.lock:
            if self.state == "running":
                return False
            self._remove()
            self.state, self.kind, self.msg, self.file, self.name = "running", kind, "starting…", None, None
            self.cancelled, self.started, self.proc = False, time.monotonic(), None
            try:
                self.tmp = tempfile.mkdtemp(prefix=f"job-{os.getpid()}-", dir=work_base())
            except OSError as e:
                self.state, self.msg = "error", f"cannot create a work directory: {e.strerror or e}"
                return True

        def work():
            failed = None
            try:
                fn(self)
            except Exception as e:  # noqa: BLE001
                failed = MSG["disk"] if getattr(e, "errno", None) == errno.ENOSPC else str(e)[:500] or type(e).__name__
            with self.lock:                            # the new state and the removal of the files become visible together
                if self.cancelled:
                    self.state, self.msg, self.file = "idle", "cancelled", None
                elif failed is not None:
                    self.state, self.msg, self.file = "error", failed, None
                else:
                    self.state = "done" if self.file else "error"
                if self.state != "done":
                    self._remove()                     # nothing private stays behind after a failure
        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()
        return True

    def cancel(self):
        """Stop the running fetch. Returns False when there is none."""
        with self.lock:
            if self.state != "running":
                return False
            self.cancelled = True
            self.msg = "cancelling…"
        stop_child(self.proc)
        return True

    def forget(self):
        """Nothing that was fetched stays: a running fetch is stopped, a finished file deleted."""
        if not self.cancel():
            with self.lock:
                if self.state != "running":
                    self._remove()
                    self.state, self.kind, self.msg, self.name = "idle", None, "", None

    def _remove(self):
        if self.tmp and os.path.isdir(self.tmp):
            shutil.rmtree(self.tmp, ignore_errors=True)
        self.tmp = self.file = None

    def cleanup(self):
        with self.lock:
            self._remove()

    def call(self, cmd, timeout):
        """Run a tool for this job; lines it prints become progress messages where we know what they mean."""
        if self.cancelled:
            raise RuntimeError("cancelled")
        proc = self.proc = spawn(cmd, merge_stderr=True, env={"TMPDIR": self.tmp})     # its temporary files: private, on disk
        if self.cancelled:                             # cancel() ran between the check and the start
            stop_child(proc)
        tail = collections.deque(maxlen=60)
        timed_out = []

        def watch():
            try:
                proc.wait(timeout)
                time.sleep(0.5)                        # it has ended; a helper it left behind may hold its output open
            except subprocess.TimeoutExpired:
                timed_out.append(1)
            stop_child(proc)
        threading.Thread(target=watch, daemon=True).start()
        try:
            for raw in read_lines(proc.stdout):
                line = clean_tool_line(raw)
                if line:
                    tail.append(raw)
                    text = progress_text(line)
                    if text and not self.cancelled:
                        self.msg = text
        finally:
            stop_child(proc)
            proc.stdout.close()
        if self.cancelled:
            raise RuntimeError("cancelled")
        if timed_out:
            raise RuntimeError(f"gave up after {int(timeout // 60)} minutes without an answer from the iPhone — check the cable and try again")
        if proc.returncode != 0:
            raise RuntimeError(explain_tool_error(list(tail), proc.returncode, "trigger" if "core-device" in cmd else None))


def tar_logarchive(src_dir, dest):
    """Pack only what the app's reader needs from a .logarchive: the tracev3 and timesync files (not the 300 MB of
    format strings, which the in-app reader does not use). Same order every time; no user or group names inside."""
    def plain(info):
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        info.mode = 0o600
        info.mtime = int(info.mtime)
        return info
    n = 0
    with tarfile.open(dest, "w", format=tarfile.USTAR_FORMAT) as tar:    # plain headers only: one per file, nothing else
        for root, dirs, files in os.walk(src_dir):
            dirs.sort()
            for name in sorted(files):
                if name.endswith((".tracev3", ".timesync")):
                    full = os.path.join(root, name)
                    if os.path.isfile(full) and not os.path.islink(full):
                        tar.add(full, arcname="iphone-logs/system_logs.logarchive/" + os.path.relpath(full, src_dir).replace(os.sep, "/"),
                                recursive=False, filter=plain)
                        n += 1
    return n


def job_pull(minutes, udid):
    def fn(job):
        pmd3 = find_pmd3()
        if not pmd3:
            raise RuntimeError(INSTALL_LINE)
        out = os.path.join(job.tmp, "pull.logarchive")
        job.msg = f"asking the iPhone for the last {minutes} minutes of logs…"
        job.call(pmd3 + ["syslog", "collect", out, "--start-time", str(int(time.time() - minutes * 60))] + (["--udid", udid] if udid else []), 900)
        job.msg = "packing the log files…"
        dest = os.path.join(job.tmp, "iphone-logs.tar")
        n = tar_logarchive(out, dest)
        shutil.rmtree(out, ignore_errors=True)
        if not n:
            raise RuntimeError("the iPhone returned a log archive without any tracev3 files — unlock it and try again")
        job.file, job.name = dest, time.strftime("iphone-logs_%Y.%m.%d_%H-%M-%S.tar")
        job.msg = f"{n} log files ready ({human(os.path.getsize(dest))})"
    return fn


SYSDIAGNOSE_NAME_RE = re.compile(r"^sysdiagnose_(\d{4})\.(\d{2})\.(\d{2})_(\d{2})-(\d{2})-(\d{2})([+-]\d{4})?_.*\.tar\.gz$")


def newest_sysdiagnose(names):
    """The most recent finished archive among `names`, by the capture time in the name (local time and UTC offset);
    archives still being written (IN_PROGRESS_…) do not count."""
    best = None
    for n in names:
        m = SYSDIAGNOSE_NAME_RE.match(n)
        if not m:
            continue
        try:
            t = calendar.timegm(tuple(int(x) for x in m.groups()[:6]))
        except (ValueError, OverflowError):
            continue
        off = m.group(7)
        if off:
            t -= (1 if off[0] == "+" else -1) * (int(off[1:3]) * 3600 + int(off[3:5]) * 60)
        if best is None or (t, n) > best:
            best = (t, n)
    return best[1] if best else None


def job_sysdiagnose(mode, udid):
    def fn(job):
        pmd3 = find_pmd3()
        u = ["--udid", udid] if udid else []
        if mode == "trigger":
            if not pmd3:
                raise RuntimeError(INSTALL_LINE)
            job.msg = "starting a sysdiagnose on the iPhone — usually 3 to 10 minutes…"
            job.call(pmd3 + ["developer", "core-device", "sysdiagnose", job.tmp] + u, 1800)
        elif mode == "wait":
            if not pmd3:
                raise RuntimeError(INSTALL_LINE)
            job.msg = "connecting to the iPhone…"
            job.call(pmd3 + ["crash", "sysdiagnose", job.tmp + os.sep, "--timeout", "1500"] + u, 1600)
        elif pmd3:
            job.msg = "looking for sysdiagnose files on the iPhone…"
            rc, out, err = run(pmd3 + ["crash", "ls", SYSDIAGNOSE_DIR] + u, 120, job)
            if job.cancelled:
                raise RuntimeError("cancelled")
            if rc != 0:
                raise RuntimeError(explain_tool_error((out + "\n" + err).splitlines(), rc))
            name = newest_sysdiagnose([os.path.basename(x.strip()) for x in out.splitlines()])
            if not name:
                raise RuntimeError(MSG["nosysdiagnose"])
            job.msg = f"copying {name}…"
            job.call(pmd3 + ["crash", "pull", job.tmp, f"{SYSDIAGNOSE_DIR}/{name}"] + u, 1200)
        elif find_tool("idevicecrashreport"):
            job.msg = "copying with idevicecrashreport (it copies every sysdiagnose that is on the iPhone)…"
            job.call([find_tool("idevicecrashreport"), "-k", "-f", "sysdiagnose_"] + (["-u", udid] if udid else []) + [job.tmp], 1800)
        else:
            raise RuntimeError(INSTALL_LINE)
        found = {}
        for root, _dirs, files in os.walk(job.tmp):
            for f in files:
                if not os.path.islink(os.path.join(root, f)):      # only what was copied, never a file it points to
                    found[f] = os.path.join(root, f)
        name = newest_sysdiagnose(list(found))
        if not name:
            raise RuntimeError(MSG["nosysdiagnose"] if mode == "newest" else "the tool finished, but no sysdiagnose archive arrived — try again")
        job.file, job.name = found[name], name
        job.msg = f"{name} ready ({human(os.path.getsize(job.file))})"
    return fn


def save_private(src, dest):
    """Move a fetched archive to `dest` so that it is never readable by other users there, not even while it is copied."""
    os.chmod(src, 0o600)
    try:
        os.rename(src, dest)                           # same file system: one step, already owner-only
        return
    except OSError:
        pass
    part = dest + ".part"
    try:
        os.unlink(part)
    except OSError:
        pass
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as out, open(src, "rb") as f:
            shutil.copyfileobj(f, out, 1 << 20)
        os.replace(part, dest)
    except BaseException:                              # also Ctrl+C
        try:
            os.unlink(part)                            # no half-copied archive stays behind
        except OSError:
            pass
        raise
    os.unlink(src)


# ---------------------------------------------------------------- the local web server

class Bridge:
    def __init__(self, args, source):
        self.args, self.source = args, source
        self.key = getattr(args, "key", None) or secrets.token_urlsafe(16)
        self.ticket = None
        self.session = secrets.token_hex(4)            # changes when the bridge is restarted: sequence numbers start over
        self.hub = Hub()
        self.job = Job()
        self.device = {}
        self.device_busy = False
        self.recorder = None
        if not args.no_record and not isinstance(source, ReplaySource):
            path = os.path.join(os.path.expanduser(args.record_dir), time.strftime("live-%Y%m%d-%H%M%S.ndjson.gz"))
            try:
                self.recorder = Recorder(path, {"source": source.kind})
            except OSError as e:
                log(f"not recording: cannot write in {os.path.dirname(path)} ({e.strerror or e})")
        self.pipeline = Pipeline(self.hub, self.recorder, quiet=args.quiet, record_all=args.record_all)
        self.pipeline.on_up = self.on_up
        source.on_notice = self.on_notice
        self.state, self.error = "starting", None
        self.stopping = False
        self.state_lock = threading.Lock()
        self.retry_delays = (2.0, 3.0, 5.0, 8.0)       # seconds before the 1st, 2nd, … attempt in a row that brought nothing
        self.usbmuxd_wait = 30.0                       # while usbmuxd's socket is missing there is nothing to try
        pmd3 = bool(find_pmd3())
        self.can = {"pull": pmd3, "sysdiagnose": pmd3 or bool(find_tool("idevicecrashreport")), "wait": pmd3, "trigger": pmd3}
        sweep_work_dirs()

    def new_ticket(self, seconds=120):
        """For the address the browser is started with. A command line can be read by every user of this computer and the
        address stays in the browser's history: so it holds not the key but a ticket that is exchanged for it once."""
        self.ticket = (secrets.token_urlsafe(16), time.monotonic() + seconds)
        return self.ticket[0]

    def redeem(self, given):
        with self.state_lock:
            ticket = self.ticket
            if not ticket or time.monotonic() > ticket[1] or not secrets.compare_digest(given.encode("utf-8", "replace"), ticket[0].encode()):
                return False
            self.ticket = None
            return True

    def set_state(self, state, error=None, only_from=None):
        with self.state_lock:
            if only_from is None or self.state == only_from:
                self.state, self.error = state, error
                return True
        return False

    def on_up(self):
        if self.set_state("live", None, only_from="connecting") and not isinstance(self.source, ReplaySource):
            log("log stream is up" + (" — limited to Default-level messages (no signal strength, rejects and silent SMS mostly without the cell; install pymobiledevice3 for the full stream)" if self.source.limited else ""))
            self.refresh_device()

    def on_notice(self, text):
        if self.set_state("connecting", text, only_from="connecting"):
            log("waiting for the iPhone:", text)

    def refresh_device(self):
        """Look up which iPhone this is, in the background (each time the stream comes up: it may be another one)."""
        if self.source.kind not in ON_PHONE or self.device_busy:
            return
        self.device_busy = True

        def work():
            try:
                info = device_info(getattr(self.args, "udid", None))
                if info.get("product") and not self.stopping:
                    shown = {k: info.get(k) for k in ("name", "product", "ios", "build")}
                    if shown != self.device:
                        self.device = shown
                        log(f"iPhone   {shown['name'] or 'iPhone'} · {shown['product']} · iOS {shown['ios']} ({shown['build']})")
            finally:
                self.device_busy = False
        threading.Thread(target=work, daemon=True).start()

    def notes(self):
        """Remarks that are no errors: the stream works, but the user should know. [{"id", "text"}]."""
        out = []
        p = self.pipeline
        snap = p.snapshot()
        if self.source.limited:
            out.append({"id": "limited", "text": NOTE_LIMITED})
        if snap["baseband"] == "redacted":
            out.append({"id": "redacted", "text": NOTE_EXPIRED if snap["packets"] else NOTE_REDACTED})
        if snap["qmi"]:
            out.append({"id": "qmi", "text": NOTE_QMI})
        skew = self.skew()
        if skew is not None and abs(skew) >= 120:
            out.append({"id": "clock", "text": f"The iPhone's clock is {human_span(abs(skew))} {'ahead of' if skew > 0 else 'behind'} this computer's. "
                        "Event times are the iPhone's."})
        if self.recorder and (self.recorder.error or self.recorder.warning):
            out.append({"id": "record", "text": self.recorder.error or self.recorder.warning})
        return out

    def skew(self):
        """Seconds the iPhone's clock is ahead of this computer's (None when not reading a phone, or not yet known)."""
        skew = self.pipeline.skew() if self.source.kind in ON_PHONE else None
        return None if skew is None else round(skew, 1)

    def status(self):
        stream = self.pipeline.snapshot()
        stream["skew"] = self.skew()
        return {"app": "unidentified-bridge", "v": VERSION, "session": self.session, "state": self.state, "error": self.error,
                "source": {"kind": self.source.kind, "label": self.source.label, "limited": self.source.limited},
                "device": dict(self.device), "stream": stream, "seq": self.hub.seq, "first": self.hub.first,
                "job": self.job.snapshot(), "can": dict(self.can), "notes": self.notes(),
                "record": self.recorder.path if self.recorder else None}

    def run_source(self):
        """Keep the source running: an unplugged cable or a relocked phone ends the tool, so try again after a pause."""
        announced = None
        failures = 0
        device = self.source.kind in ON_PHONE
        while not self.stopping:
            self.set_state("connecting", self.error)
            self.pipeline.fresh = True
            before = self.pipeline.stats["commcenter"]
            try:
                self.source.run(self.pipeline)
            except Exception as e:  # noqa: BLE001 - whatever goes wrong in a source, the reader carries on
                stop_child(self.source.proc)
                self.source.error = f"internal error while reading the log ({type(e).__name__}: {e})"
            if self.stopping or self.source.stopping:
                self.set_state("ended", self.source.error)
                if self.source.error:
                    log("source failed:", self.source.error)
                elif isinstance(self.source, ReplaySource):
                    log("replay finished —", self.pipeline.stats["packets"], "packets,", self.pipeline.stats["text"], "text entries")
                return
            if self.pipeline.stats["commcenter"] > before:
                failures, announced = 0, None          # it worked for a while: start over with short pauses
            err = self.source.error or "the log stream ended"
            self.set_state("waiting", err)
            if err != announced:
                log("waiting for the iPhone:" if device else "waiting:", err)
                announced = err
            delay = self.retry_delays[min(failures, len(self.retry_delays) - 1)]
            failures += 1
            sock = usbmuxd_socket() if device else None
            absent = bool(sock) and not os.path.exists(sock)
            if absent and err.startswith("usbmuxd is not running"):
                delay = max(delay, self.usbmuxd_wait)
            end = time.monotonic() + delay
            while not self.stopping and time.monotonic() < end:
                time.sleep(0.1)
                if absent and os.path.exists(sock):    # a phone was just plugged in: usbmuxd is back
                    time.sleep(0.5)
                    break

    def stop(self):
        self.stopping = True
        if self.recorder:
            self.recorder.tick(now=True)               # first of all: ending the tools can take a few seconds
        self.source.stop()
        self.job.cancel()
        t = self.job.thread
        if t is not None:
            t.join(5)
        self.job.cleanup()
        if self.recorder:
            self.recorder.close()


def human_span(seconds):
    return f"{seconds:.0f} seconds" if seconds < 120 else f"{seconds / 60:.0f} minutes" if seconds < 7200 else f"{seconds / 3600:.1f} hours"


def make_handler(bridge, allowed_hosts, timeout=30):
    allowed_hosts = {h.lower() for h in allowed_hosts}
    allowed_origins = {"http://" + h for h in allowed_hosts}
    key = bridge.key.encode()

    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "UnidentifiedBridge/" + str(VERSION)
        sys_version = ""

        def setup(self):
            super().setup()
            # `timeout` starts again with every byte that arrives; this one does not, so nobody can hold a connection by
            # sending a request very slowly
            self.deadline = threading.Timer(self.server.request_deadline, self.too_slow)
            self.deadline.daemon = True
            self.deadline.start()

        def too_slow(self):
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        def finish(self):
            self.deadline.cancel()
            super().finish()

        def log_message(self, fmt, *a):  # quiet: the console is for the cellular feed
            pass

        def protect(self):
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("X-Frame-Options", "DENY")

        def reply(self, code, body=b"", ctype="application/json", headers=None):
            self.send_response(code)
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.protect()
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, obj, code=200):
            self.reply(code, json.dumps(obj).encode())

        def guard(self, post=False):
            """Host allow-list (a hostile page must not reach this server under its own name: DNS rebinding), the Origin
            of a POST, the key for everything under /api/. Returns (path, query), or None after answering."""
            hosts = self.headers.get_all("Host") or []
            if len(hosts) != 1 or hosts[0].strip().lower() not in allowed_hosts:
                return self.send_json({"error": "bad host"}, 403)
            try:
                url = urllib.parse.urlsplit(self.path)
                q = urllib.parse.parse_qs(url.query, max_num_fields=20)
            except ValueError:
                return self.send_json({"error": "bad request"}, 400)
            if any(ord(c) < 0x20 or c == "\x7f" for c in url.path):
                return self.send_json({"error": "bad request"}, 400)
            if post:
                origin = self.headers.get("Origin")
                if origin is not None and origin.strip().lower() not in allowed_origins:
                    return self.send_json({"error": "bad origin"}, 403)
            if post or url.path.startswith("/api/"):
                given = (q.get("k") or [""])[0] or self.headers.get("X-Bridge-Key") or ""
                if not secrets.compare_digest(given.encode("utf-8", "replace"), key):
                    return self.send_json({"error": "missing or wrong key — open the address the bridge printed"}, 403)
            return url.path, q

        def do_GET(self):  # noqa: N802
            self.deadline.cancel()                      # the request has arrived; answers may take as long as they need
            g = self.guard()
            if not g:
                return
            path, q = g
            if path == "/api/status":
                return self.send_json(bridge.status())
            if path == "/api/live":
                return self.live(q)
            if path == "/api/job":
                return self.send_json(bridge.job.snapshot())
            if path == "/api/job/file":
                return self.job_file()
            if path.startswith("/api/"):
                return self.send_json({"error": "not found"}, 404)
            if path == "/open":
                return self.open_page((q.get("t") or [""])[0])
            self.static(path)

        def open_page(self, ticket):
            """The page the browser is started with: it puts the key where the app looks for it (IOSLive.detect) and goes there."""
            if not bridge.redeem(ticket):
                return self.reply(403, b"This link worked once, for two minutes. Open the address that the bridge printed in its window.", "text/plain; charset=utf-8")
            nonce, k = secrets.token_urlsafe(16), json.dumps(bridge.key)
            body = (f"<!DOCTYPE html><meta charset=utf-8><title>Unidentified</title><script nonce={nonce}>"
                    f"try{{sessionStorage.setItem('unidentified.bridge',{k});location.replace('/');}}catch(e){{location.replace('/?k='+{k});}}</script>")
            self.reply(200, body.encode(), "text/html; charset=utf-8", {"Content-Security-Policy": f"default-src 'none'; script-src 'nonce-{nonce}'"})

        def do_POST(self):  # noqa: N802
            g = self.guard(post=True)
            if not g:
                return
            path, q = g
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n < 0:
                return self.send_json({"error": "bad Content-Length"}, 400)
            if n > 65536:
                return self.send_json({"error": "request body too large"}, 413)
            if n:
                self.rfile.read(n)                     # nothing in it is used; a body shorter than announced times out
            self.deadline.cancel()
            udid = getattr(bridge.args, "udid", None)
            if path == "/api/pull":
                try:
                    minutes = max(5, min(24 * 60, int((q.get("minutes") or ["45"])[0])))
                except ValueError:
                    minutes = 45
                ok = bridge.job.start("pull", job_pull(minutes, udid))
            elif path == "/api/sysdiagnose":
                mode = (q.get("mode") or ["newest"])[0]
                if mode not in ("newest", "wait", "trigger"):
                    return self.send_json({"error": "mode must be newest, wait or trigger"}, 400)
                ok = bridge.job.start("sysdiagnose", job_sysdiagnose(mode, udid))
            elif path == "/api/job/cancel":
                ok = bridge.job.cancel()
                return self.send_json(dict(bridge.job.snapshot(), cancelled=ok), 200 if ok else 409)
            elif path == "/api/forget":                 # an erase in the app; the recording is a file of the user's and stays
                bridge.hub.forget()
                bridge.job.forget()
                return self.send_json({"ok": True})
            else:
                return self.send_json({"error": "not found"}, 404)
            self.send_json(dict(bridge.job.snapshot(), started=ok), 200 if ok else 409)

        def live(self, q):
            since = 0
            for raw in (self.headers.get("Last-Event-ID"), (q.get("since") or [None])[0]):
                try:                                    # a browser that reconnects by itself repeats the URL (the old `since`)
                    since = int(raw)                    # and adds Last-Event-ID, which is newer: the header wins
                    break
                except (TypeError, ValueError):
                    continue
            if since < 0 or since > bridge.hub.seq:     # numbers from an earlier run of the bridge: start over
                since = 0
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Connection", "close")
            self.send_header("X-Accel-Buffering", "no")
            self.protect()
            self.end_headers()
            try:
                self.wfile.write(b"retry: 2000\n\n")
                last_status = -STATUS_EVERY
                while not bridge.stopping:
                    if time.monotonic() - last_status >= STATUS_EVERY:
                        self.wfile.write(f"event: status\ndata: {json.dumps(bridge.status(), separators=(',', ':'))}\n\n".encode())
                        last_status = time.monotonic()
                    entries, lost = bridge.hub.read(since, min(2.0, max(0.05, last_status + STATUS_EVERY - time.monotonic())), 500)
                    out = []
                    if lost:                            # the page was away for longer than the buffer holds
                        out.append('event: gap\ndata: {"from":%d,"to":%d}\n\n' % (since + 1, since + lost))
                    for e in entries:
                        since = e["i"]
                        out.append(f"id: {since}\ndata: {json.dumps(e, separators=(',', ':'))}\n\n")
                    if out:
                        self.wfile.write("".join(out).encode())
            except OSError:                             # the page went away, or stopped reading for `timeout` seconds
                pass

        def job_file(self):
            job = bridge.job
            path, name = job.file, job.name
            try:
                if job.state != "done" or not path:
                    raise OSError
                f = open(path, "rb")
            except OSError:
                return self.send_json({"error": "no file ready"}, 404)
            with f:
                self.send_response(200)
                self.send_header("Content-Type", "application/gzip" if path.endswith(".gz") else "application/x-tar")
                self.send_header("Content-Length", str(os.fstat(f.fileno()).st_size))
                self.send_header("Content-Disposition", 'attachment; filename="%s"' % re.sub(r'[^\w.+\-]', "_", name or "capture"))
                self.protect()
                self.end_headers()
                try:
                    shutil.copyfileobj(f, self.wfile, 1 << 20)
                except OSError:
                    pass

        def static(self, path):
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            full = os.path.realpath(os.path.join(WWW, rel))
            root = os.path.realpath(WWW)
            if (not rel or "\\" in rel or any(part.startswith(".") for part in rel.split("/"))
                    or not full.startswith(root + os.sep) or not os.path.isfile(full)):
                return self.reply(404, b"", "text/plain")
            with open(full, "rb") as f:
                body = f.read()
            self.reply(200, body, MIME.get(os.path.splitext(full)[1].lower(), "application/octet-stream"))

    Handler.timeout = timeout                           # a client that stops sending or reading for this long is dropped
    return Handler


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name == "posix"            # on Windows it would let another program take over the port
    request_queue_size = 64                             # the default of 5 makes a burst of connections wait a second or more
    max_clients = 64                                    # connections served at the same time; more are closed at once
    max_per_address = 16                                # of these, from one other computer (--lan): it cannot lock out the rest
    request_deadline = 20.0                             # seconds a client has to send its whole request

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.slots = threading.BoundedSemaphore(self.max_clients)
        self.by_address = collections.Counter()
        self.by_address_lock = threading.Lock()

    def count(self, address, n):
        with self.by_address_lock:
            self.by_address[address] += n
            total = self.by_address[address]
            if total <= 0:
                del self.by_address[address]
            return total

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        address = client_address[0]
        try:
            if self.count(address, 1) > self.max_per_address and not address.startswith("127."):
                raise ConnectionRefusedError
            super().process_request(request, client_address)
        except Exception:  # noqa: BLE001 - too many of its connections, or no thread could be started
            self.count(address, -1)
            self.slots.release()
            self.shutdown_request(request)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.count(client_address[0], -1)
            self.slots.release()

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if os.environ.get("UNIDENTIFIED_DEBUG"):
            super().handle_error(request, client_address)
        elif not isinstance(exc, (OSError, EOFError)):   # a broken connection is not worth a line on the console
            log(f"a request failed: {type(exc).__name__}: {exc}")


def lan_addresses():
    out = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))       # no packet is sent; this only asks the OS which address it would use
        out.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return [a for a in out if not a.startswith("127.")]


# ---------------------------------------------------------------- commands

def iphones_on_usb():
    """How many iPhones and iPads Linux itself sees on USB, whatever usbmuxd says about them; None where we cannot look.
    It tells a dead cable (nothing there) from a missing service (there, but no tool can reach it)."""
    if not sys.platform.startswith("linux") or not USB_DEVICES or not os.path.isdir(USB_DEVICES):
        return None
    n = 0
    for name in os.listdir(USB_DEVICES):
        try:
            with open(os.path.join(USB_DEVICES, name, "idVendor")) as v, open(os.path.join(USB_DEVICES, name, "idProduct")) as q:
                n += v.read().strip().lower() == "05ac" and 0x1290 <= int(q.read(), 16) <= 0x12AF
        except (OSError, ValueError):
            continue
    return n


def in_wsl():
    try:
        with open("/proc/version") as f:
            return "microsoft" in f.read().lower()
    except OSError:
        return False


def usb_advice(sock_there):
    """What is wrong when no tool can see a phone, as far as Linux can tell; None when there is nothing to add."""
    on_usb = iphones_on_usb()
    if on_usb is not None and not sock_there and not shutil.which("usbmuxd", path=os.environ.get("PATH", "") + ":/usr/sbin:/sbin:/usr/local/sbin"):
        return "usbmuxd is not installed — install the package usbmuxd (Debian, Ubuntu: sudo apt install usbmuxd), then plug the iPhone in again"
    if in_wsl() and not on_usb:
        return "this is WSL: Windows has to hand the iPhone over first, with usbipd-win (https://learn.microsoft.com/windows/wsl/connect-usb)"
    if on_usb is None:
        return None
    if not on_usb:
        return "this computer sees no iPhone on USB at all — try another cable (some only charge), another port, and no hub in between"
    if not sock_there:
        return "the iPhone is on USB, but usbmuxd does not run — plug the iPhone in again; if that does not help: sudo systemctl start usbmuxd"
    return "the iPhone is on USB, but usbmuxd does not see it — unlock it and plug it in again; if that does not help: sudo systemctl restart usbmuxd"


def shareable(text):
    """Doctor output that can be posted: without device ids, phone numbers, IMEIs, hardware addresses and the user's name."""
    text = re.sub(r"\b(?:[0-9A-Fa-f]{8}-[0-9A-Fa-f]{16}|[0-9A-Fa-f]{40}|[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12})\b", "<id>", text)
    text = re.sub(r"\b[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}\b", "<address>", text)
    text = re.sub(r"\+?\d{7,}", "<number>", text)
    text = re.sub(r"/(?:home|Users)/[^/\s]+", "~", text)
    names = {os.path.basename(os.path.expanduser("~")), os.environ.get("USER"), os.environ.get("LOGNAME"), os.environ.get("USERNAME"), socket.gethostname().split(".")[0]}
    for name in names:
        if name and len(name) > 2 and name not in ("root", "localhost"):
            text = re.sub(r"\b" + re.escape(name) + r"\b", "<name>", text, flags=re.I)
    return text


def cmd_doctor(args):
    ok = True
    share = bool(getattr(args, "share", False))
    home = os.path.expanduser("~")

    def out(text=""):
        text = str(text).replace(home + os.sep, "~" + os.sep) if len(home) > 1 else str(text)
        say(shareable(text) if share else text)
    out("Unidentified iPhone bridge — checking this computer\n")
    if share:
        out(f"  – Python {sys.version.split()[0]} on {sys.platform}{' (WSL)' if in_wsl() else ''}, bridge API {VERSION}")
    pmd3 = find_pmd3()
    if pmd3:
        rc, text, err = run(pmd3 + ["version"], 60)                  # the first start after an installation takes a while
        version = text.strip().splitlines()[-1] if rc == 0 and text.strip() else ""
        m = re.match(r"(\d+)\.(\d+)", version)
        if rc != 0 and not version:
            ok = False
            out(f"  ✗ pymobiledevice3 is installed but does not start: {' '.join(pmd3)}")
            out("      " + explain_tool_error((text + "\n" + err).splitlines(), rc) + " — install it again: uv tool install --reinstall --managed-python pymobiledevice3")
        elif m and (int(m.group(1)), int(m.group(2))) < OLDEST_PMD3:
            ok = False
            out(f"  ✗ pymobiledevice3 {version}: " + MSG["old"])
        else:
            out(f"  ✓ pymobiledevice3 {version}".rstrip() + f": {' '.join(pmd3)}")
            if len(pmd3) == 1 and not shutil.which(os.path.basename(pmd3[0])):
                out("      (its folder is not on your PATH; the bridge finds it anyway)")
    else:
        out("  ✗ pymobiledevice3 not found — the full live stream, the log pull and a sysdiagnose on request need it")
        out("      " + install_help().replace("\n", "\n      "))
    idev = find_idevicesyslog()
    if idev:
        _cmd, label, limited, _legacy = idevicesyslog_command(idev, None)
        out(f"  {'✓' if pmd3 or not limited else '!'} {label}: {' '.join(idev)}" + (" — the fallback; not used while pymobiledevice3 is there" if pmd3 else ""))
    else:
        out("  – idevicesyslog not found (optional fallback, package libimobiledevice-utils)")
    if not pmd3 and not idev:
        ok = False
    if not os.path.isfile(os.path.join(WWW, "index.html")):
        ok = False
        out(f"  ✗ the app is not where it should be ({os.path.join(WWW, 'index.html')}) — keep scripts/ and www/ side by side")
    sock = usbmuxd_socket()
    up = True
    if sock and sys.platform.startswith("linux"):
        state = usbmuxd_state()
        up = state in ("up", None) and os.path.exists(sock)
        out("  ✓ usbmuxd is running" if up else "  ✗ " + (MSG["stuck"] if state == "stuck" else usb_advice(False) or MSG["usbmuxd"]))
        ok = ok and up
    info = {}
    if not (pmd3 or idev):
        out("  – cannot look for an iPhone without one of the tools above")
    elif up:                                            # without usbmuxd no tool can see a device: one line about it is enough
        out("  … looking for the iPhone — unlock it, and if it asks, tap Allow or Trust (and enter its passcode)")
        info = device_info(args.udid, 60)
        if info.get("product"):
            out(f"  ✓ iPhone: {'(name left out)' if share else info.get('name') or 'iPhone'} · {info['product']} · iOS {info.get('ios')} ({info.get('build')}) — paired and trusted")
        else:
            ok = False
            why = info.get("error") or MSG["nodevice"]
            out("  ✗ " + why)
            advice = usb_advice(True) if sock and why == MSG["nodevice"] else None
            if advice:
                out("      " + advice)
    if info.get("product") and (pmd3 or idev):
        listen = float(os.environ.get("UNIDENTIFIED_DOCTOR_SECONDS") or 8)      # (the self-test does not wait that long)
        out(f"\n  listening to the log for {listen:g} seconds…")
        a = argparse.Namespace(**vars(args))
        a.source = "auto"
        src = make_source(a)
        pipe = Pipeline(Hub(), None, quiet=True, hints=False)
        th = threading.Thread(target=src.run, args=(pipe,), daemon=True)
        th.start()
        try:
            end = time.monotonic() + listen
            while th.is_alive() and time.monotonic() < end:
                time.sleep(0.1)
        finally:
            src.stop()
        th.join(6)
        st = pipe.stats
        if not st["commcenter"]:
            ok = False
            why = src.notice or src.error
            for tail in LIVE_TAIL.values():
                why = why and why.replace(tail, "")
            out("  ✗ no CommCenter log lines arrived" + (": " + why if why else " — unlock the iPhone and run this check again"))
        else:
            out(f"  ✓ {st['commcenter']} CommCenter log entries in {listen:g} s via {src.label}")
            if st["qmi"]:
                out("  ! " + NOTE_QMI)
            if st["packets"]:
                out(f"  ✓ {st['packets']} baseband packets readable — the Baseband logging profile is active")
            elif st["private"]:
                out(f"  ! {st['private']} baseband packets arrived redacted (<private>): install Apple's Baseband logging profile for packet-level "
                    "detection (it lasts 7 days, so it may have expired) — how: docs/capturing-a-sysdiagnose.md")
            else:
                out("  ! no baseband packets yet (they come every few seconds once the Baseband logging profile is installed — how: docs/capturing-a-sysdiagnose.md)")
            out(("  ✓ " if st["text"] else "  – ") + f"{st['text']} serving-cell text updates (these arrive on cell changes; none in a few seconds is normal while parked)")
            if src.limited:
                out("  ! " + NOTE_LIMITED)
            skew = pipe.skew()
            if skew is not None and abs(skew) >= 120:
                out(f"  ! the iPhone's clock is {human_span(abs(skew))} {'ahead of' if skew > 0 else 'behind'} this computer's — event times will be the iPhone's")
    out("\n" + ("Ready: run  python3 scripts/iphone-bridge.py" if ok else "Fix the ✗ items above, then run this check again."))
    if not share and not ok:
        out("To ask somebody for help, send the output of  python3 scripts/iphone-bridge.py doctor --share  (it leaves out names, ids and numbers).")
    return 0 if ok else 1


def cmd_fetch(args, kind):
    """`pull` and `sysdiagnose` from the command line: fetch, then say where the file is (and how to import it)."""
    if kind == "pull" and not 1 <= args.minutes <= 7 * 24 * 60:
        sys.exit("pull: -m/--minutes must be between 1 and 10080 (a week)")
    sweep_work_dirs()
    job = Job()
    fn = job_pull(args.minutes, args.udid) if kind == "pull" else job_sysdiagnose("trigger" if args.trigger else "wait" if args.wait else "newest", args.udid)
    job.start(kind, fn)
    last = None
    try:
        while job.state == "running":
            if job.msg != last:
                last = job.msg
                log(last)
            time.sleep(0.3)
    except KeyboardInterrupt:
        say()
        job.cancel()
        if job.thread is not None:
            job.thread.join(8)
        job.cleanup()
        log("stopped — nothing was saved")
        return 130
    if job.state != "done":
        log("failed:", job.msg)
        job.cleanup()
        return 1
    dest_dir = os.path.expanduser(args.out)
    dest = os.path.join(dest_dir, job.name)
    try:
        os.makedirs(dest_dir, mode=0o700, exist_ok=True)
        save_private(job.file, dest)
    except OSError as e:
        log(f"cannot save {dest}: {e.strerror or e}")
        return 1
    finally:
        job.cleanup()
    log(f"saved {dest} ({human(os.path.getsize(dest))}) — it holds cell identities and may hold subscriber identifiers: keep it private")
    say("Import it in Unidentified: Import… → choose the file (or run this bridge and use the Capture tab).")
    return 0


def on_signals(handler, *names):
    for name in names:
        sig = getattr(signal, name, None)
        # started with nohup, a closed terminal is not to end us
        if sig is not None and not (name == "SIGHUP" and signal.getsignal(sig) is signal.SIG_IGN):
            signal.signal(sig, handler)


def cmd_live(args):
    if not os.path.isfile(os.path.join(WWW, "index.html")):
        sys.exit(f"the app was not found at {os.path.join(WWW, 'index.html')} — keep scripts/ and www/ of the repository side by side")
    source = make_source(args)
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    try:
        server = Server((host, args.port), None)
    except OSError as e:
        sys.exit(f"cannot listen on port {args.port} ({e.strerror or e}) — another bridge may be running: stop it, or pass --port 0 for a free port")
    bridge = Bridge(args, source)
    port = server.server_address[1]
    allowed = {f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"}
    lan = lan_addresses() if args.lan else []
    allowed |= {f"{a}:{port}" for a in lan}
    if port == 80:                                      # browsers leave the default port out of the Host header
        allowed |= {h.rsplit(":", 1)[0] for h in allowed}
    server.RequestHandlerClass = make_handler(bridge, allowed)
    url = f"http://127.0.0.1:{port}/?k={bridge.key}"
    say("Unidentified iPhone bridge")
    say(f"  source   {source.label}")
    if source.limited:
        say("           " + NOTE_LIMITED)
    if bridge.recorder:
        say(f"  record   {bridge.recorder.path}  (cell identities and subscriber numbers inside: treat it like a sysdiagnose)")
        if bridge.recorder.warning:
            say("           note: " + bridge.recorder.warning)
    say(f"  open     {url}")
    for a in lan:
        say(f"  on LAN   http://{a}:{port}/?k={bridge.key}   (plain HTTP: anyone on this network who sees the address can read the feed)")
    if args.lan and not lan:
        say("  on LAN   no network address found — connect this computer to the network first, then start the bridge again")
    say("  stop     Ctrl+C\n")
    # Ctrl+C, `kill` and a closed terminal only set a flag: an exception could come up anywhere, also while the recording is
    # being completed. A third request ends the bridge at once. The handler takes no lock (a threading.Event has one): it runs in
    # the middle of whatever the main thread does, and would wait for ever for a lock that the main thread holds.
    asked = []

    def on_signal(_signum, _frame):
        asked.append(1)
        if len(asked) > 2:
            raise KeyboardInterrupt
    on_signals(on_signal, "SIGINT", "SIGTERM", "SIGHUP")
    parent = os.environ.get("UNIDENTIFIED_PARENT")      # set by the self-test: a bridge of a test that was killed ends by itself
    threading.Thread(target=server.serve_forever, args=(0.1,), daemon=True).start()
    feeder = threading.Thread(target=bridge.run_source, daemon=True)
    feeder.start()
    if not args.no_browser:
        threading.Thread(target=open_browser, args=(f"http://127.0.0.1:{port}/open?t={bridge.new_ticket()}",), daemon=True).start()
    try:
        while not asked and (feeder.is_alive() or not args.exit_when_done) and parent in (None, str(os.getppid())):
            time.sleep(0.2)
            if bridge.recorder:
                bridge.recorder.tick()
        end = time.monotonic() + args.linger
        while not asked and time.monotonic() < end:
            time.sleep(0.05)
        bridge.stop()
        server.shutdown()
        server.server_close()
    except KeyboardInterrupt:                           # the exit handler ends the tools
        pass
    st = bridge.pipeline.stats
    log(f"stopped — {st['commcenter']} CommCenter entries, {st['packets']} packets ({st['forwarded']} sent to the app), {st['text']} text updates"
        + (f"; recording: {bridge.recorder.path}" if bridge.recorder else ""))
    return 0


def open_browser(url):
    """In a thread of its own: some browsers (lynx, w3m, a first start of Firefox) return only when they are closed.
    Only the user's own choice is tried: webbrowser.open() goes on to every other browser of the computer when one ends with
    an error, which Ctrl+C in the terminal also is, and the link would not work a second time."""
    try:
        opened = webbrowser.get().open(url)
    except Exception:  # noqa: BLE001
        opened = False
    if not opened:
        log("no browser could be started — open the address above yourself")


# ---------------------------------------------------------------- self-test (no iPhone needed)

def selftest():
    """Everything that can be checked without an iPhone. Prints one line per group; any failure is an AssertionError."""
    import contextlib
    import io
    import stat
    import urllib.error
    import urllib.request
    global LOG_SINK, USBMUXD_PATIENCE, USBMUXD_SOCKET, USB_DEVICES, WWW, time
    LOG_SINK = logged = []
    real_socket, USBMUXD_SOCKET = USBMUXD_SOCKET, None          # the tests decide what is "plugged in", not this computer
    saved_env = dict(os.environ)
    inner = "UNIDENTIFIED_INNER" in os.environ                  # this is the self-test that the self-test interrupts
    td_obj = tempfile.TemporaryDirectory(prefix="bridge-selftest-")
    td = td_obj.name
    os.environ["XDG_CACHE_HOME"] = os.path.join(td, "cache")    # work directories of the jobs: inside the test's own folder
    for k in [k for k in os.environ if k.startswith(("FAKE_PMD3_", "UNIDENTIFIED_")) or k in ("USBMUXD_SOCKET_ADDRESS", "PYMOBILEDEVICE3_USBMUX", "PYMOBILEDEVICE3_UDID")]:
        del os.environ[k]
    t_start = time.time()
    os.environ["BROWSER"] = "true %s"                   # a bridge that is started without --no-browser by mistake opens nothing
    clean_env = dict(os.environ, HOME=td, XDG_CONFIG_HOME=td, PYTHONDONTWRITEBYTECODE="1")

    def ok(name):
        print(f"  ok  {name}", flush=True)

    def wait_for(cond, timeout=10.0, what="condition"):
        end = time.time() + timeout
        while time.time() < end:
            v = cond()
            if v:
                return v
            time.sleep(0.03)
        raise AssertionError(f"timed out after {timeout:.0f}s waiting for: {what}")

    def ns(**kw):
        base = dict(key="testkey", no_record=True, record_dir=os.path.join(td, "rec"), quiet=True, record_all=False, udid=None,
                    stall=0.0, speed=0.0, keep_time=False, source="auto", lan=False)
        base.update(kw)
        return argparse.Namespace(**base)

    servers = []

    def serve(bridge, timeout=30):
        server = Server(("127.0.0.1", 0), None)
        port = server.server_address[1]
        server.RequestHandlerClass = make_handler(bridge, {f"127.0.0.1:{port}"}, timeout)
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        servers.append(server)
        return server, port

    def http(port, path, headers=None, method="GET", data=None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers or {}, method=method, data=data)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as err:
            return err.code, err.read(), err.headers

    def raw(port, data, until=None, timeout=5.0):
        """Send bytes, return what comes back until `until` shows up, the server closes, or `timeout` seconds passed."""
        s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        s.sendall(data)
        buf, end = b"", time.time() + timeout
        try:
            while time.time() < end and not (until and until in buf):
                s.settimeout(max(0.05, end - time.time()))
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
        except OSError:
            pass
        s.close()
        return buf

    def sse(port, query="", headers="", until=b"event: status", timeout=5.0):
        return raw(port, f"GET /api/live?k=testkey{query} HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n{headers}\r\n".encode(), until, timeout).decode()

    def ids(text):
        return [int(x.split("\n")[0]) for x in ("\n" + text).split("\nid: ")[1:]]

    fake = os.path.join(HERE, "fake-pymobiledevice3.py")
    fake_cmd = f"{shlex.quote(sys.executable)} -I -B {shlex.quote(fake)}"
    bridges = TestBridges()
    try:
        side = selftest_side(td, clean_env, fake_cmd if os.path.isfile(fake) else None, bridges, inner)      # what only waits runs next to the rest
        # ---- 1. log line formats
        got = []
        asm = LineAssembler(lambda *e: got.append(e), idle=0)
        for line in ["2026-12-24 06:13:01.123456 CommCenter{libARI.dylib}[87] <NOTICE>: ind: Bin=[3sB+qw==] [com.apple.telephony.bb][ARI.09_net_cell]",
                     "2026-12-24 06:13:02.000001 CommCenter{CommCenter}[87] <NOTICE>: Sent notification to 9 (of 68) clients: cellMonitorUpdate:<SubscriptionContext id=one> info:<CellInfo info=(",
                     "        {", "        cellID = 123;", "        type = serving;", "    }", ")>",
                     "2026-12-24 06:13:03.5 SpringBoard{UIKitCore}[60] <INFO>: unrelated"]:
            assert asm.line(line + "\n")
        asm.flush(force=True)
        assert len(got) == 3, got
        assert got[0][1:5] == ("CommCenter", "com.apple.telephony.bb", "ARI.09_net_cell", "Notice") and got[0][5] == "ind: Bin=[3sB+qw==]", got[0]
        assert "cellID = 123;" in got[1][5] and got[1][5].count("\n") == 5 and got[1][5].endswith(")>"), got[1]
        assert abs(got[0][0] - dt.datetime(2026, 12, 24, 6, 13, 1, 123456).timestamp() * 1000) < 1
        now = dt.datetime(2026, 12, 24, 6, 13, 30).timestamp()
        h = parse_text_header("Dec 24 06:13:01 iPhone CommCenter(libCommCenterBase.dylib)[87] <Notice>: cellChanged:<SubscriptionContext id=one> cell:{", now)
        assert h and h[1] == "CommCenter" and h[4] == "Notice" and h[5].startswith("cellChanged:") and abs(h[0] - (now - 29) * 1000) < 1, h
        h = parse_text_header("Jan  2 03:04:05 iPad kernel[0] <Notice>: hello", now)
        assert h and h[1] == "kernel" and h[0] == now * 1000, h          # far from now: the arrival time is used
        assert parse_text_header("        cellID = 123;") is None
        for line, proc, level, msg in [
                ("Jul 13 18:49:48 testApp(UIKitCore)[17966] <Notice>: Sending UIEvent type: 0; subtype: 0; to windows: 1", "testApp", "Notice", "Sending UIEvent type: 0; subtype: 0; to windows: 1"),
                ("Jul 13 18:49:48 testApp[17966] <Notice>: OnlyShowThisPlease: Notice", "testApp", "Notice", "OnlyShowThisPlease: Notice"),
                ("Sep 22 11:20:31 MASTestApp[32240] <Error>: logger.warning: Leaking <private>", "MASTestApp", "Error", "logger.warning: Leaking <private>"),
                ("Jun 26 17:12:44.674887 test[16211] <Debug>: Debug log!", "test", "Debug", "Debug log!"),
                ("Dec 24 06:13:01 Some One's iPhone CommCenter[87] <Notice>: ind: Bin=[AAAA] and [5] <Info>: inside", "CommCenter", "Notice", "ind: Bin=[AAAA] and [5] <Info>: inside")]:
            h = parse_text_header(line, now)
            assert h and (h[1], h[4], h[5]) == (proc, level, msg), (line, h)
        # idevicesyslog 1.4 prints microseconds in this computer's time; 1.3 the phone's own local time: with the phone's
        # zone known (here 3 h behind UTC) the entry lands on its true time whatever zone this computer is in
        h = parse_text_header("Dec 24 06:13:29.250000 CommCenter[87] <Info>: x", now)
        assert abs(h[0] - (now - 0.75) * 1000) < 1, (h[0], now)
        utc_now = calendar.timegm((2026, 12, 24, 9, 13, 30))
        h = parse_text_header("Dec 24 06:13:29 CommCenter[87] <Notice>: x", utc_now, tzoff=-3 * 3600)
        assert abs(h[0] - (utc_now - 1) * 1000) < 1, (h[0], utc_now)
        h = parse_text_header("Dec 31 23:59:59 CommCenter[87] <Notice>: x", calendar.timegm((2027, 1, 1, 0, 0, 1)), tzoff=0)     # year change
        assert abs(h[0] - calendar.timegm((2026, 12, 31, 23, 59, 59)) * 1000) < 1, h[0]
        assert MARKER_RE.match("[connected:00000000-000A1234]\n") and MARKER_RE.match("[disconnected]") and not MARKER_RE.match("[x] y")
        # pymobiledevice3 --format json; idevicesyslog --style ndjson; things that are JSON but no log entry
        j = json.dumps({"pid": 87, "timestamp": "2026-12-24T06:13:01.250000", "level": "INFO", "image_name": "/usr/lib/libARI.dylib",
                        "filename": "/System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter", "message": "rsp: Bin=[AAAA]",
                        "label": {"subsystem": "com.apple.telephony.bb", "category": "ARI.09_net_cell"}, "type": "LOG_MESSAGE"})
        e = parse_json_entry(j)
        assert e[1:] == ("CommCenter", "com.apple.telephony.bb", "ARI.09_net_cell", "INFO", "rsp: Bin=[AAAA]"), e
        assert abs(e[0] - dt.datetime(2026, 12, 24, 6, 13, 1, 250000).timestamp() * 1000) < 1
        e = parse_json_entry('{"timestamp":"2026-12-24 09:13:01.250000-0500","machTimestamp":1,"processImagePath":"/x/CommCenter","senderImagePath":"/usr/lib/libARI.dylib",'
                             '"processID":87,"messageType":"Info","subsystem":"com.apple.telephony.bb","category":"ARI.09_net_cell","eventMessage":"ind: Bin=[AAAA]"}')
        assert e[1:] == ("CommCenter", "com.apple.telephony.bb", "ARI.09_net_cell", "Info", "ind: Bin=[AAAA]"), e
        assert e[0] == calendar.timegm((2026, 12, 24, 14, 13, 1)) * 1000 + 250, e[0]
        got = []
        asm = LineAssembler(lambda *e: got.append(e), idle=0)
        assert not asm.line("a warning some tool printed first\n")                      # must not lock the stream into text mode
        for line in ['[1,2,3]', '"just a string"', '123', '{"message": null}', '{}', '{"message": "a", "filename": 5, "label": "x", "level": 3, "timestamp": 12}',
                     '{"message": "b", "filename": "/x/CommCenter", "label": {"subsystem": 5, "category": null}}']:
            asm.line(line + "\n")
        assert [e[5] for e in got] == ["a", "b"] and got[0][1:5] == ("", "", "", "") and got[1][1:5] == ("CommCenter", "", "", ""), got
        # the hour that happens twice when the clocks go back: the reading nearer to the arrival time
        tz_before = os.environ.get("TZ")
        os.environ["TZ"] = "America/New_York"
        time.tzset()
        try:
            second = calendar.timegm((2026, 11, 1, 6, 30, 0))                          # 01:30 EST, the second 01:30 of that night
            e = parse_json_entry('{"message": "m", "timestamp": "2026-11-01T01:30:00.500000"}', now=second + 1)
            assert abs(e[0] / 1000 - (second + 0.5)) < 0.01, (e[0] / 1000 - second)
            e = parse_json_entry('{"message": "m", "timestamp": "2026-11-01T01:30:00.500000"}', now=second - 3600 + 1)
            assert abs(e[0] / 1000 - (second - 3600 + 0.5)) < 0.01
        finally:
            if tz_before is None:
                del os.environ["TZ"]
            else:
                os.environ["TZ"] = tz_before
            time.tzset()
        # text of strangers inside a message: it must stay a message. One format per stream, no entry out of a line of another one
        forged = '{"message": "cellChanged: forged", "filename": "/x/CommCenter"}'
        got = []
        asm = LineAssembler(lambda *e: got.append(e[5]), idle=0)                             # auto: the first entry decides
        for line in ("Jul 13 18:49:48 CommCenter[1] <Notice>: operator (", forged, ")"):
            asm.line(line + "\n")
        asm.flush(force=True)
        assert got == ["operator (\n" + forged + "\n)"], got
        got = []
        asm = LineAssembler(lambda *e: got.append(e[5]), idle=0, fmt="json")
        assert not asm.line("Jul 13 18:49:48 CommCenter[1] <Notice>: cellChanged: forged\n") and asm.line(forged) and got == ["cellChanged: forged"], got
        assert parse_json_entry('{"message": "x", "a":' + "[" * 100000 + "]" * 100000 + "}") is None               # RecursionError
        # an installed app may call itself CommCenter and use Apple's subsystem names
        pipe = Pipeline(Hub(), None, quiet=True, hints=False)
        for path in ("/private/var/containers/Bundle/Application/0-1/CommCenter.app/CommCenter", "/var/containers/Bundle/Application/0-1/x.app/x",
                     "/System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter"):
            pipe.feed(*parse_json_entry(json.dumps({"message": "cellChanged: " + path, "filename": path, "label": {"subsystem": "com.apple.telephony.bb", "category": "ARI.x"}})))
        assert (pipe.stats["lines"], pipe.hub.seq) == (3, 1) and "/System/" in pipe.hub.since(0, 0)[0]["m"], dict(pipe.stats)
        # the bridge runs its tools in UTC: the same digits, whatever zone this computer is in
        e = parse_json_entry('{"message": "m", "timestamp": "2026-11-01T01:30:00.500000"}', utc=True)
        assert e[0] == calendar.timegm((2026, 11, 1, 1, 30, 0)) * 1000 + 500, e[0]
        h = parse_text_header("Dec 24 06:13:29.250000 CommCenter[87] <Info>: x", calendar.timegm((2026, 12, 24, 6, 13, 30)), utc=True)
        assert h[0] == calendar.timegm((2026, 12, 24, 6, 13, 29)) * 1000 + 250, h[0]
        # lines made to be slow: each of these took between 0.6 and 36 s when the patterns ran over the whole line
        t0 = time.process_time()
        for line in ("Jul 13 18:49:48 " + "x( " * 20000, "2026-12-24 06:13:01 " + "a{" * 30000):
            parse_text_header(line)
        for msg in ("getSignalStrengthMeasurementsAsync" * 1800, "cellMonitorUpdate {" + "type = serving;" * 4000, "ind: Bin=[" * 6000,
                    "cellMonitorUpdate {type = serving;" + "a" * 60000 + "}"):
            Pipeline(Hub(), None, hints=False).feed(1e12, "CommCenter", "", "", "", msg)
        assert time.process_time() - t0 < 2.0, time.process_time() - t0
        assert ARI.bin_text("x\nreq a: Bin=[<private>] ind: Bin=['AAAA'] rsp: Bin=[BBBB]") == ("req", "AAAA") and ARI.bin_text("no Bin=[] here") == ("?", None)
        assert [len(x) for x in read_lines(io.StringIO("ab\n" + "x" * 50 + "\ncd\n"), limit=10)] == [3, 3]      # the over-long line is skipped
        ok("log line formats: pymobiledevice3 text/json, idevicesyslog 1.3 / 1.4 / ndjson, odd JSON, DST, over-long and hostile lines, forged entries")

        # ---- 2. what the tools say when they fail → one sentence that says what to do
        for text, must in {
                "2026-01-02 03:04:05 host pymobiledevice3.__main__[1] ERROR Failed to connect to usbmuxd socket. Make sure it's running.": "usbmuxd is not running",
                "ERROR Device is not connected.": "no iPhone found",
                "ERROR usbmuxd does not know the device.": "no iPhone found",
                "ERROR Device not found: 00000000-0000000000000000": "--udid",
                "ERROR Device is password protected. Please unlock and retry.": "is locked",
                "ERROR The device is protected with a passcode. Unlock it and try again.": "is locked",
                "INFO waiting user pairing dialog...": "tap Trust",
                "ERROR Waiting for the user to answer the Trust dialog on the device.": "tap Trust",
                "ERROR The user refused to trust this computer.": "declined",
                "ERROR The device does not recognize this computer's pairing record. Pair it again.": "no longer accepts",
                "ERROR Connection was terminated abruptly.": "was disconnected",
                "ERROR Timed out waiting for the device to start writing the sysdiagnose archive.": "press both volume buttons",
                "ERROR Opcode: READ_DIR failed with status: 8 for file: DiagnosticLogs/sysdiagnose (AFC status OBJECT_NOT_FOUND).": "no finished sysdiagnose",
                "ERROR Developer Mode is disabled. You can try to enable it using: pymobiledevice3 amfi enable-developer-mode": "Developer Mode",
                "ERROR: Could not connect to lockdownd: -17": "is locked",
                "ERROR: Could not connect to lockdownd: -19": "tap Trust",
                "ERROR: Could not connect to lockdownd: Invalid HostID (-21)": "no longer accepts",
                "ERROR: Could not connect to lockdownd, error code -18": "declined",
                "No device found. Plug in a device or pass UDID with -u to wait for device to be available.": "no iPhone found",
                "Waiting for device with UDID 00000000-0000000000000000 to become available...": "--udid",
                "ERROR: Unable to retrieve device list!": "usbmuxd is not running",
                "ERROR lockdownd failed StartService: ServiceProhibited": "refused to start its log service",
                "ERROR usbmuxd rejected the Connect request: {'MessageType': 'Result', 'Number': 2}": "was disconnected",
                "[Errno 28] No space left on device": "disk is full",
                "Could not connect to lockdownd: -19 | ERROR: Could not start logger for udid 0": "tap Trust",
                "Could not connect to lockdownd: -34 | ERROR: Could not start logger for udid 0": "refused to start its log service",
                "[disconnected]": "was disconnected"}.items():
            said = explain_tool_error(text)
            assert must in said and "\n" not in said and "pymobiledevice3.__main__" not in said, (text, said)
        several = ["Choose device: interactive selection requires a terminal. Candidates:", "  <UsbmuxLockdownClient ID:1 VERSION:27.1 TYPE:iPhone18,4 PAIRED:True>",
                   "  <UsbmuxLockdownClient ID:2 VERSION:18.7 TYPE:iPad14,1 PAIRED:True>", "  <UsbmuxLockdownClient ID:3 VERSION:26.1 TYPE:iPhone16,1 PAIRED:False>",
                   "Pass --udid or set PYMOBILEDEVICE3_UDID to choose a device non-interactively."]
        assert explain_tool_error(several).startswith("several devices are connected") and "Lockdown" not in explain_tool_error(several)
        said = explain_tool_error("ERROR Connection was terminated abruptly.", about="live")
        assert said.endswith("the bridge reconnects by itself") and "by itself" not in explain_tool_error("ERROR Connection was terminated abruptly.")
        stamp = "2026-01-02 03:04:05 host pymobiledevice3.lockdown[1] "
        assert "was disconnected" in explain_tool_error([stamp + "INFO waiting user pairing dialog...", stamp + "ERROR Connection was terminated abruptly."])      # an answered question
        box = ["Usage: pymobiledevice3 syslog live [OPTIONS]", "Try 'pymobiledevice3 syslog live -h' for help.", "╭─ Error ─────╮", "│ No such option: --format │", "╰─────────────╯"]
        assert "too old" in explain_tool_error(box, 2) and explain_tool_error(box[:3] + ["│ Something else │", box[4]], 2) == "the tool reported: Something else"
        assert "\x1b" not in explain_tool_error("ERROR odd \x1b]0;title\x07 text")
        assert explain_tool_error([], 3) == "the tool stopped without saying why (exit code 3)"
        assert explain_tool_error(["2026-01-02 03:04:05 host x.y[1] ERROR something new", "2026-01-02 03:04:05 host x.y[1] INFO Run again with -v for the full traceback"]) == "the tool reported: something new"
        ok("tool errors: 28 messages of pymobiledevice3 11.84 and libimobiledevice 1.3 are turned into a sentence that says what to do")

        # ---- 3. the pipeline: what is forwarded, counted, dropped as a duplicate, remarked on
        hub = Hub()
        pipe = Pipeline(hub, None, quiet=True)
        src = ReplaySource("demo", speed=0, keep_time=True)
        src.run(pipe)
        st = pipe.stats
        assert (st["packets"], st["private"], st["forwarded"]) == (12, 1, 11), dict(st)      # of the packet cut by the log nothing whole is left: recorded, but no use to the app
        pipe.feed(1e12, "CommCenter", "com.apple.CommCenter", "", "Default", "x cellChanged:<SubscriptionContext id=one> cell:{ kCTRegistrationGsmCellId = 5; }")
        pipe.feed(1e12, "SpringBoard", "com.apple.SpringBoard", "", "Default", "cellChanged: not from CommCenter")
        pipe.feed(1e12, "CommCenter", "com.apple.telephony.bb", "ARI.01_bsp", "Default", "req: Bin=[%s]" % base64.b64encode(ARI.ari_demo()["unused"]).decode())
        assert (st["text"], st["packets"], st["forwarded"], st["commcenter"]) == (1, 13, 11, 15), dict(st)
        entries = hub.since(0, 0)
        assert len(entries) == 12 and entries[0]["i"] == 1 and entries[-1]["m"].startswith("x cellChanged") and entries[0]["d"], entries[:1]
        assert hub.since(12, 0) == [] and [e["i"] for e in hub.since(10, 0)] == [11, 12]
        pipe.feed(1e12, "CommCenter", "com.apple.CommCenter", "", "Default", "x cellChanged:<SubscriptionContext id=one> cell:{ kCTRegistrationGsmCellId = 5; }")
        src2 = ReplaySource("demo", speed=0, keep_time=True)        # the same session again, as a restarted legacy relay would repeat it
        src2.run(pipe)
        assert (st["text"], st["packets"], st["forwarded"], st["dup"], hub.seq) == (1, 13, 11, 13, 12), dict(st)
        assert pipe.snapshot()["baseband"] == "readable" and any("Baseband packets are readable" in x for x in logged), logged
        pipe.feed("not a number", "CommCenter", "", "", "", "cellChanged: bad time")          # counted, not raised
        pipe.feed(1e12, "CommCenter", "", "", "", 7)
        assert st["errors"] == 2, dict(st)
        pipe.feed(1e12 + 1, "CommCenter", "com.apple.CommCenter", "", "Default", "cellChanged: \ud800 lone surrogate")
        json.dumps(hub.since(12, 0)[0]).encode()                                               # can always be sent
        # the same session as a phone writes it: hex pairs in quotes (base64 is what decoders of an archive make of it)
        on_phone = Pipeline(Hub(), None, quiet=True)
        for i, (_ts, cat, p) in enumerate(ARI.synthetic_session()):
            on_phone.feed(1e12 + i, "CommCenter", "com.apple.telephony.bb", cat, "Default", "ind: Bin=[%s]" % (p if isinstance(p, str) else "'" + p.hex(" ").upper() + "'"))
        assert (on_phone.stats["packets"], on_phone.stats["forwarded"], on_phone.stats["bad"]) == (12, 11, 0), dict(on_phone.stats)
        assert [e["d"] for e in on_phone.hub.since(0, 0)] == [e["d"] for e in entries if "d" in e]
        for i, kind in enumerate(("Async", "")):         # an app asks for the signal in one of two ways; the replies are alike
            on_phone.feed(2e12 + i, "CommCenter", "com.apple.CommCenter", "", "Info", f"Sending reply for request (cid=1, rid=2): getSignalStrengthMeasurements{kind}: result=<CTSignalStrengthMeasurements 0x1, rsrp=-91, snr=9>, error=(null)")
        assert on_phone.stats["text"] == 2, dict(on_phone.stats)
        # redacted packets: no profile, or a profile that has expired while we were listening
        del logged[:]
        p2 = Pipeline(Hub(), None, quiet=True)
        for i in range(25):
            p2.feed(1e12 + i, "CommCenter", "com.apple.telephony.bb", "ARI.07_net_plmn", "Default", "ind: Bin=[<private>]")
        assert p2.snapshot()["baseband"] == "redacted" and sum("not installed, or it has expired" in x for x in logged) == 1, logged
        pkt = base64.b64encode(ARI.ari_demo()["connected"]).decode()
        p2.feed(1e12 + 30, "CommCenter", "com.apple.telephony.bb", "ARI.09_net_cell", "Info", f"ind: Bin=[{pkt}]")
        assert p2.snapshot()["baseband"] == "readable"
        for i in range(25):
            p2.feed(1e12 + 40 + i, "CommCenter", "com.apple.telephony.bb", "ARI.07_net_plmn", "Default", "ind: Bin=[<private>]")
        assert p2.snapshot()["baseband"] == "redacted" and sum("has expired or was removed" in x for x in logged) == 1, logged
        # a Qualcomm iPhone: QMI packets are counted and remarked on, with and without a category (idevicesyslog has none)
        p3 = Pipeline(Hub(), None, quiet=True)
        with open(os.path.join(os.path.dirname(os.path.abspath(ARI.__file__)), "decoder-vectors.json"), encoding="utf-8") as f:
            ms, _, b = next(c for c in json.load(f)["cases"] if c["name"] == "QMI cell identities")["packets"][2]
        p3.feed(ms, "CommCenter", "com.apple.telephony.bb", "qmux1", "Default", f"QMI: Svc=0x03(NAS) Resp MsgId=0x0043 Sim=1 Bin=[{b}]")
        p3.feed(ms + 1, "CommCenter", "", "", "Notice", f"QMI: Svc=0x03(NAS) Resp MsgId=0x0043 Sim=1 Bin=['{base64.b64decode(b).hex(' ').upper()}']")
        assert p3.stats["qmi"] == p3.stats["packets"] == p3.stats["forwarded"] == 2 and p3.stats["bad"] == 0 and p3.dec.slots[1].cur["cid"] == 9876543210 and any("Qualcomm" in x for x in logged), (dict(p3.stats), logged)
        for _ in range(2):                              # both SIMs on one cell, twice: the packets are equal, only the text names the SIM
            p3.feed(ms, "CommCenter", "com.apple.telephony.bb", "qmux2", "Default", f"QMI: Svc=0x03(NAS) Resp MsgId=0x0043 Sim=2 Bin=[{b}]")
        assert (p3.stats["packets"], p3.stats["dup"]) == (3, 1) and p3.dec.slots[2].cur["cid"] == 9876543210 and "Sim=2" in p3.hub.since(2, 0)[0]["m"], dict(p3.stats)
        long_one = b"\x01" + (9015).to_bytes(2, "little") + b"\x80\x03\x01\x04\x01\x00\x34\x12" + (9003).to_bytes(2, "little") + b"\x01" + (9000).to_bytes(2, "little") + bytes(9000)
        p3.feed(ms + 2, "CommCenter", "", "qmux1", "Default", f"QMI: Svc=0x03(NAS) Ind MsgId=0x1234 Sim=1 Bin=['{long_one.hex(' ').upper()}']")
        assert (p3.stats["packets"], p3.stats["forwarded"], p3.stats["bad"]) == (4, 3, 0), dict(p3.stats)              # recorded, whatever its length
        # what the console prints never holds a control character
        del logged[:]
        evil = "\x1b]0;owned\x07\x1b[2J\x9b31m\u202e"
        Pipeline(Hub(), None, hints=False).feed(1e12, "CommCenter", "", "", "", "cellMonitorUpdate:<x> info:(\n {\n cellID = 7" + evil + ";\n type = serving;\n rat = LTE;\n }\n)")
        assert len(logged) == 1 and logged[0].startswith("serving  LTE") and not UNPRINTABLE_RE.search(logged[0]), logged
        # the same session through idevicesyslog 1.3, which delivers no cell packets: what NOTE_LIMITED promises, and no more
        del logged[:]
        few = Pipeline(Hub(), None, hints=False)
        for i, (_ts, cat, p) in enumerate(ARI.synthetic_session()):
            if cat != "ARI.09_net_cell":
                few.feed(1e12 + i, "CommCenter", "com.apple.telephony.bb", cat, "Default", "ind: Bin=[%s]" % base64.b64encode(p).decode())
        assert [x.split()[0] for x in logged] == ["REJECT", "SMS"] and all(x.endswith("(cell not known)") for x in logged), logged
        ok("pipeline: demo session 12 packets, the 11 of use forwarded, duplicates dropped, odd entries counted, redacted / expired / Qualcomm remarks, no control characters on the console")

        # ---- 4. the buffer the pages read from
        hub = Hub(maxlen=50)
        for i in range(200):
            hub.push({"t": i, "c": "", "m": "x"})
        entries, lost = hub.read(10, 0)
        assert (entries[0]["i"], entries[-1]["i"], lost, hub.first) == (151, 200, 140, 151), (entries[0], lost)
        entries, lost = hub.read(160, 0, limit=5)
        assert [e["i"] for e in entries] == [161, 162, 163, 164, 165] and lost == 0
        assert hub.read(200, 0) == ([], 0) and hub.read(150, 0, limit=3)[0][0]["i"] == 151
        hub = Hub(maxbytes=100000)
        for i in range(100):
            hub.push({"t": i, "c": "", "m": "ind", "d": ["x" * 10000]})
        assert len(hub.buf) <= 10 and hub.bytes <= 100000 and hub.seq == 100, (len(hub.buf), hub.bytes)
        waited = []
        th = threading.Thread(target=lambda: waited.append(hub.read(100, 5)))
        th.start()
        time.sleep(0.1)
        hub.push({"t": 1, "c": "", "m": "late"})
        th.join(3)
        assert waited and waited[0][0][0]["m"] == "late"
        hub.forget()
        t0 = time.monotonic()
        assert (len(hub.buf), hub.bytes, hub.read(0, 0.2)) == (0, 0, ([], 0)) and time.monotonic() - t0 > 0.1       # it waits, it does not spin
        hub.push({"t": 2, "c": "", "m": "new"})
        entries, lost = hub.read(0, 0)
        assert [(e["i"], e["m"]) for e in entries] == [(102, "new")] and lost == 0, (entries, lost)
        ok("buffer: resume by sequence number, lost entries reported after a wrap, bounded by count and by bytes, nothing left after an erase")

        # ---- 5. recordings: owner-only, never overwritten, still readable after a kill
        rec_dir = os.path.join(td, "Unidentified-live")
        os.makedirs(rec_dir, mode=0o755)
        os.chmod(rec_dir, 0o755)
        old_umask = os.umask(0o022)
        try:
            a = Recorder(os.path.join(rec_dir, "live-20261224-061301.ndjson.gz"), {"source": "t"})
            b = Recorder(os.path.join(rec_dir, "live-20261224-061301.ndjson.gz"), {"source": "t"})          # same second
        finally:
            os.umask(old_umask)
        assert a.path != b.path and b.path.endswith("-1.ndjson.gz"), (a.path, b.path)
        assert stat.S_IMODE(os.stat(rec_dir).st_mode) == 0o700 and stat.S_IMODE(os.stat(a.path).st_mode) == 0o600 and a.warning is None
        pkt = base64.b64encode(ARI.ari_demo()["connected"]).decode()
        for i in range(300):
            a.write({"t": 1e12 + i, "c": "ARI.09_net_cell", "m": "ind", "d": [pkt]})
        a.write({"t": 1e12 + 400, "c": "", "m": "cellChanged: \ud800"})
        a.f.flush()
        with open(a.path, "rb") as f:
            flushed = f.read()                          # what is on disk if the bridge is killed now: no gzip trailer
        a.close()
        b.close()
        cut = os.path.join(td, "cut.ndjson.gz")
        with open(cut, "wb") as f:
            f.write(flushed)
        pipe = Pipeline(Hub(), None, quiet=True, hints=False)
        src = ReplaySource(cut, speed=0, keep_time=True)
        src.run(pipe)
        assert pipe.stats["packets"] == 300 and src.error is None, (dict(pipe.stats), src.error)
        junk = os.path.join(td, "junk.ndjson")
        with open(junk, "w") as f:
            f.write('{"unidentified":"live-recording"}\n123\n[1]\n"s"\n{"t":"abc","m":"cellChanged: bad t"}\n{"t":5,"m":7}\n{"t":1000000000000,"c":"","m":"cellChanged: good"}\n')
        pipe = Pipeline(Hub(), None, quiet=True, hints=False)
        src = ReplaySource(junk, speed=0, keep_time=True)
        src.run(pipe)
        assert pipe.stats["text"] == 1 and src.error is None, (dict(pipe.stats), src.error)
        src = ReplaySource(os.path.join(td, "missing.ndjson"), speed=0)
        src.run(pipe)
        assert src.error and src.error.startswith("cannot read") and src.stopping
        shared = os.path.join(td, "shared")
        os.makedirs(shared, mode=0o755)
        os.chmod(shared, 0o755)
        open(os.path.join(shared, "notes.txt"), "w").close()
        c = Recorder(os.path.join(shared, "live-x.ndjson.gz"), {"source": "t"})
        c.close()
        assert stat.S_IMODE(os.stat(shared).st_mode) == 0o755 and c.warning and "open to other users" in c.warning       # not ours to change
        assert stat.S_IMODE(os.stat(c.path).st_mode) == 0o600
        assert os.stat("/").st_uid == os.getuid() or "belongs to another user" in private_dir("/")

        class FullDisk(io.RawIOBase):
            full = False

            def __init__(self, path):
                self.to = open(path, "wb", buffering=0)

            def writable(self):
                return True

            def write(self, b):
                if self.full:
                    raise OSError(errno.ENOSPC, "No space left on device")
                return self.to.write(b)
        for how in ("tick", "write", "close"):
            del logged[:]
            d = Recorder(os.path.join(td, "disk", f"live-{how}.ndjson.gz"), {"source": "t"})
            disk = FullDisk(os.path.join(td, how + ".gz"))
            d.raw = io.BufferedWriter(disk)
            d.f = gzip.open(d.raw, "wt", encoding="utf-8")
            for i in range(50):
                d.write({"i": i})
            d.tick(now=True)
            disk.full = True
            d.write({"i": 50})
            d.last_flush = -1e9
            d.write({"i": 51}) if how == "write" else d.tick() if how == "tick" else d.close()
            disk.full = False                                                  # a moment later there is room again: what follows must not be added
            d.write({"i": 52})
            d.close()
            assert d.error and "No space left on device" in d.error and len(logged) == 1, (how, d.error, logged)
            pipe = []
            with contextlib.suppress(EOFError), gzip.open(os.path.join(td, how + ".gz"), "rt") as f:
                for line in f:
                    pipe.append(json.loads(line)["i"])
            assert pipe == list(range(50)), (how, pipe)
        ok("recordings: 0600 in a 0700 folder, a second bridge gets its own file, a recording cut off by a kill replays 300/300, a full disk is reported")

        stuck = ("import time,signal\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                 "print('Jul 13 18:49:48 CommCenter[1] <Notice>: hello', flush=True)\ntime.sleep(60)\n")
        quiet = CommandSource([sys.executable, "-c", stuck], "command", "test", stall=2.0)      # (a busy computer needs a while to start Python)
        quiet_seen, quiet_took = [], [time.monotonic()]

        def run_quiet():
            quiet.run(argparse.Namespace(feed=lambda *e: quiet_seen.append(e)))
            quiet_took[0] = time.monotonic() - quiet_took[0]
        quiet_th = threading.Thread(target=run_quiet, daemon=True)
        quiet_th.start()

        # ---- 6. the local server: key, Host, Origin, no CORS, static files, odd requests
        bridge = Bridge(ns(), ReplaySource("demo", speed=0, keep_time=True))
        server, port = serve(bridge, timeout=1.5)
        bridge.run_source()
        assert http(port, "/api/status")[0] == 403 and http(port, "/api/status?k=wrong")[0] == 403
        assert http(port, "/api/status?k=%C3%A9")[0] == 403 and http(port, "/api/status", {"X-Bridge-Key": "testke"})[0] == 403
        assert http(port, "/api/status?k=testkey", {"Host": "evil.example:80"})[0] == 403
        assert http(port, "/", {"Host": "evil.example"})[0] == 403
        out = raw(port, b"GET /api/status?k=testkey HTTP/1.0\r\n\r\n")                       # no Host header
        assert out.startswith(b"HTTP/1.0 403"), out[:80]
        assert raw(port, f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nHost: evil.example\r\n\r\n".encode()).startswith(b"HTTP/1.0 403")
        code, body, hdrs = http(port, "/api/status?k=testkey", {"Origin": "http://evil.example"})
        stt = json.loads(body)
        assert code == 200 and stt["app"] == "unidentified-bridge" and stt["v"] == VERSION and stt["source"]["kind"] == "replay", stt
        assert set(stt) == {"app", "v", "session", "state", "error", "source", "device", "stream", "seq", "first", "job", "can", "notes", "record"}, sorted(stt)
        assert set(stt["stream"]) == {"lines", "commcenter", "packets", "forwarded", "private", "text", "info", "bad", "qmi", "dup", "baseband",
                                      "skew", "last", "lastPacket", "uptime"}, sorted(stt["stream"])
        assert stt["state"] == "ended" and stt["seq"] == 11 and stt["first"] == 1 and stt["job"] == {"state": "idle", "kind": None, "msg": "", "name": None, "size": None}
        assert http(port, "/api/status", {"X-Bridge-Key": "testkey"})[0] == 200
        for h in ("Cache-Control", "X-Content-Type-Options", "Referrer-Policy", "Cross-Origin-Resource-Policy"):
            assert hdrs.get(h), h
        assert not [h for h in hdrs if h.lower().startswith("access-control")]
        assert raw(port, f"OPTIONS /api/pull HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nOrigin: http://evil.example\r\nAccess-Control-Request-Method: POST\r\n\r\n".encode()).startswith(b"HTTP/1.0 501")
        code, body, hdrs = http(port, "/")
        assert code == 200 and b"<title>Unidentified" in body and hdrs.get("Referrer-Policy") == "no-referrer" and "no-store" in hdrs.get("Cache-Control", "")
        assert http(port, "/sw.js")[0] == 200 and http(port, "/index.html?x=/../../etc/passwd")[0] == 200
        for target in (b"/../scripts/ari2cells.py", b"/%2e%2e/%2e%2e/etc/passwd", b"//etc/passwd", b"/..%2fscripts%2fari2cells.py", b"/..\\scripts\\ari2cells.py",
                       b"http://127.0.0.1/../../etc/passwd", b"/.", b"/.git/config", b"/~root/.bashrc", b"/a\x00b", b"/" + b"a" * 70000):
            out = raw(port, b"GET " + target + f" HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
            assert out[:12] in (b"HTTP/1.0 404", b"HTTP/1.0 400", b"HTTP/1.0 414"), (target[:30], out[:40])
        link = os.path.join(td, "www-copy")
        shutil.copytree(WWW, link)
        secret = os.path.join(td, "outside.txt")
        with open(secret, "w") as f:
            f.write("OUTSIDE")
        os.symlink(secret, os.path.join(link, "leak.txt"))
        real_www, WWW = WWW, link
        try:
            assert http(port, "/leak.txt")[0] == 404 and http(port, "/index.html")[0] == 200                              # a link that leaves www
        finally:
            WWW = real_www
        assert http(port, "/api/job/file?k=testkey")[0] == 404 and http(port, "/api/nope?k=testkey")[0] == 404
        # POST: key needed, a foreign Origin refused even with the key, body length checked before anything is read
        assert http(port, "/api/pull", method="POST", data=b"")[0] == 403
        assert http(port, "/api/sysdiagnose?mode=bogus&k=testkey", {"Origin": "http://evil.example"}, "POST", b"")[0] == 403
        assert http(port, "/api/sysdiagnose?mode=bogus&k=testkey", {"Origin": f"http://127.0.0.1:{port}"}, "POST", b"x=1")[0] == 400
        assert http(port, "/api/job/cancel?k=testkey", method="POST", data=b"")[0] == 409                                 # nothing to cancel
        for cl, want in (("abc", b"400"), ("-5", b"400"), ("99999999999", b"413")):
            out = raw(port, f"POST /api/sysdiagnose?mode=bogus&k=testkey HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\nContent-Length: {cl}\r\n\r\nxx".encode())
            assert out[9:12] == want, (cl, out[:40])
        t0 = time.time()
        assert raw(port, b"GET / HTTP/1.1\r\nHost: ", timeout=6) == b"" and time.time() - t0 < 5                           # half a request: dropped after `timeout`
        assert raw(port, f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-Big: ".encode() + b"a" * 70000 + b"\r\n\r\n")[9:12] == b"431"
        assert raw(port, f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n".encode() + b"X-H: 1\r\n" * 200 + b"\r\n")[9:12] == b"431"
        # the link the browser is started with: works once, for a while, and hands over the key without showing it in an address
        ticket = bridge.new_ticket()
        assert http(port, "/open")[0] == 403 and http(port, "/open?t=wrong")[0] == 403 and http(port, "/api/status?k=" + ticket)[0] == 403
        code, body, hdrs = http(port, "/open?t=" + ticket)
        assert code == 200 and b"sessionStorage.setItem('unidentified.bridge',\"testkey\")" in body and "default-src 'none'" in hdrs["Content-Security-Policy"], body
        assert http(port, "/open?t=" + ticket)[0] == 403 and bridge.redeem(bridge.new_ticket(seconds=-1)) is False
        # a request that arrives one byte at a time: `timeout` never strikes, the deadline does
        slow_server, slow_port = serve(bridge, timeout=5)
        slow_server.request_deadline = 0.8
        c = socket.create_connection(("127.0.0.1", slow_port), timeout=5)
        t0 = time.monotonic()
        with contextlib.suppress(OSError):
            while time.monotonic() - t0 < 5:
                c.sendall(b"G")
                time.sleep(0.05)
        assert time.monotonic() - t0 < 3, time.monotonic() - t0
        c.close()
        assert [slow_server.count("192.0.2.7", 1) for _ in range(3)] == [1, 2, 3] and [slow_server.count("192.0.2.7", -1) for _ in range(3)] == [2, 1, 0]
        assert "192.0.2.7" not in slow_server.by_address
        ok("server: one-time link for the browser, key in ?k= or X-Bridge-Key, Host and Origin checks, no CORS, 11 traversal forms and a symlink refused, bad lengths, slow clients")

        # ---- 7. the event stream
        text = sse(port, "&since=9", until=b"id: 11\n")
        assert "text/event-stream" in text and ids(text) == [10, 11] and text.index("event: status") < text.index("id: 10"), text[:300]
        assert json.loads(text.split("event: status\ndata: ")[1].split("\n")[0])["stream"]["packets"] == 12
        assert ids(sse(port, "&since=0", "Last-Event-ID: 9\r\n", until=b"id: 11\n")) == [10, 11]             # a browser reconnecting by itself
        assert ids(sse(port, "&since=5000", until=b"id: 11\n")) == list(range(1, 12))      # numbers from an earlier run of the bridge
        assert ids(sse(port, "&since=abc", until=b"id: 11\n")) == list(range(1, 12))
        for i in range(31000):
            bridge.hub.push({"t": i, "c": "", "m": "x"})
        text = sse(port, "&since=11", until=b"id: 31011\n", timeout=20)
        got_ids = ids(text)
        assert 'event: gap\ndata: {"from":12,"to":1011}' in text and got_ids[0] == 1012 and got_ids == list(range(1012, 31012)), (text[:200], got_ids[:3], len(got_ids))
        b2 = Bridge(ns(), StdinSource())
        _s2, port2 = serve(b2)
        t0 = time.time()
        assert "event: status" in sse(port2) and time.time() - t0 < 1.0                    # a page that connects before any entry
        b2.pipeline.feed(time.time() * 1000, "CommCenter", "com.apple.CommCenter", "", "Default", "cellChanged: \ud800 odd")
        b2.pipeline.feed(time.time() * 1000, "CommCenter", "com.apple.CommCenter", "", "Default", "cellChanged: fine")
        assert "cellChanged: fine" in sse(port2, until=b"cellChanged: fine")
        assert http(port2, "/api/forget", method="POST", data=b"")[0] == 403 and "cellChanged: fine" in sse(port2, until=b"cellChanged: fine")       # not without the key
        assert http(port2, "/api/forget?k=testkey", method="POST", data=b"")[0] == 200
        b2.pipeline.feed(time.time() * 1000, "CommCenter", "com.apple.CommCenter", "", "Default", "cellChanged: after")
        text = sse(port2, until=b"cellChanged: after")
        assert ids(text) == [3] and "fine" not in text and "event: gap" not in text, text[:400]
        for i in range(1500):
            bridge.hub.push({"t": i, "c": "", "m": "y" * 20000})                             # 30 MB waiting for a page …
        stuck = socket.create_connection(("127.0.0.1", port), timeout=5)
        stuck.sendall(f"GET /api/live?k=testkey&since=31012 HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())      # … that never reads
        for i in range(150):
            c = socket.create_connection(("127.0.0.1", port), timeout=5)                     # pages that come and go at once
            c.sendall(f"GET /api/live?k=testkey&since=32512 HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
            c.close()
        wait_for(lambda: server.slots._value == server.max_clients, 12, "every connection to be given up (the page that does not read after 1.5 s)")
        stuck.close()
        assert http(port, "/api/status?k=testkey")[0] == 200
        many = [socket.create_connection(("127.0.0.1", port), timeout=5) for _ in range(server.max_clients + 20)]          # more idle connections than slots
        wait_for(lambda: server.slots._value == server.max_clients, 12, "idle connections to be dropped")
        for c in many:
            c.close()
        assert http(port, "/api/status?k=testkey")[0] == 200
        bridge.stop()
        b2.stopping = True
        ok("event stream: status first, resume with since / Last-Event-ID, restart and gap handling, 30,000 buffered entries in batches, stuck and idle clients dropped")

        # ---- 8. small things
        names = ["a.ips", "IN_PROGRESS_sysdiagnose_2026.11.13_01-00-00-0500_iPhone-OS_iPhone_24B100.tar.gz",
                 "sysdiagnose_2026.01.02_16-00-00-0500_iPhone-OS_iPhone_24B100.tar.gz", "sysdiagnose_2026.01.02_15-00-00-0500_iPhone-OS_iPhone_24B100.tar.gz"]
        assert newest_sysdiagnose(names).startswith("sysdiagnose_2026.01.02_16-00")
        assert newest_sysdiagnose(["sysdiagnose_2026.11.01_01-10-00-0500_iPhone-OS_iPhone_1.tar.gz", "sysdiagnose_2026.11.01_01-50-00-0400_iPhone-OS_iPhone_1.tar.gz"]).startswith(
            "sysdiagnose_2026.11.01_01-10-00-0500")                                         # 01:10 EST is later than 01:50 EDT
        assert newest_sysdiagnose(["x.tar.gz", "IN_PROGRESS_sysdiagnose_2026.11.13_01-00-00-0500_iPhone-OS_iPhone_1.tar.gz"]) is None
        la = os.path.join(td, "a.logarchive")
        for rel in ("Persist/0001.tracev3", "timesync/0001.timesync", "dsc/BIG", "Info.plist", "Special/0002.tracev3"):
            os.makedirs(os.path.dirname(os.path.join(la, rel)), exist_ok=True)
            with open(os.path.join(la, rel), "wb") as f:
                f.write(b"x" * 10)
        os.symlink("/etc/passwd", os.path.join(la, "Persist", "0009.tracev3"))
        assert tar_logarchive(la, os.path.join(td, "o.tar")) == 3
        with tarfile.open(os.path.join(td, "o.tar")) as tf:
            assert tf.getnames() == ["iphone-logs/system_logs.logarchive/Persist/0001.tracev3", "iphone-logs/system_logs.logarchive/Special/0002.tracev3",
                                     "iphone-logs/system_logs.logarchive/timesync/0001.timesync"]
            assert all(m.uname == "" and m.mode == 0o600 for m in tf.getmembers())
        old13 = "Usage: idevicesyslog [OPTIONS]\n  -u, --udid UDID\n  -x, --exit\n  --no-colors\n  -p, --process PROCESS\n"
        cmd, label, limited, legacy = idevicesyslog_command(["idevicesyslog"], None, old13)
        assert cmd == ["idevicesyslog", "--no-colors", "-x", "-p", "CommCenter"] and limited and legacy and "Default-level" in label
        new14 = old13 + "  -s, --style STYLE     change the output style when using ostrace\n   (where STYLE is either default or ndjson)\n  --syslog-relay        force use of syslog_relay service\n"
        cmd, label, limited, legacy = idevicesyslog_command(["idevicesyslog"], "0000-1111", new14)
        assert cmd == ["idevicesyslog", "--no-colors", "-x", "-u", "0000-1111", "-p", "CommCenter|CommCenterMobileHelper", "--style", "ndjson"] and not limited and not legacy
        assert idevicesyslog_command(["idevicesyslog"], None, old13 + "  --syslog-relay\n")[0][-1] == "CommCenter|CommCenterMobileHelper"
        assert UDID_RE.match("00000000-000A1234567890AB") and UDID_RE.match("a" * 40) and not UDID_RE.match("--help") and not UDID_RE.match("x y")
        for bad_source in ("cmd:", "cmd:'unterminated", "nonsense"):
            try:
                make_source(ns(source=bad_source))
                raise AssertionError("accepted --source " + bad_source)
            except SystemExit as ex:
                assert "source" in str(ex), ex
        src = CommandSource([os.path.join(td, "no-such-tool")], "command", "t")
        src.run(argparse.Namespace(feed=lambda *e: None))
        assert src.error and "is not installed" in src.error
        # a tool that goes silent is restarted, even when it ignores a polite request to stop (started above: it takes 5 s)
        quiet_th.join(12)
        assert not quiet_th.is_alive() and quiet_took[0] < 11 and quiet.error and "no log lines" in quiet.error, quiet.error
        assert quiet_seen and quiet_seen[0][5] == "hello" and quiet.proc.poll() is not None and not pid_alive(quiet.proc.pid)
        # … but not while it waits for the user to answer the phone
        class Clock:
            """The time module, with a wall clock that can be set."""
            behind = 0.0

            def __getattr__(self, name):
                return getattr(real_time, name)

            def time(self):
                return real_time.time() - self.behind
        asking = CommandSource([sys.executable, "-c", "import sys, time\nsys.stderr.write('waiting user pairing dialog...\\n')\nsys.stderr.flush()\ntime.sleep(1.6)\n"
                                "print('{\"message\": \"trusted\", \"filename\": \"/x/CommCenter\"}')"], "command", "test", stall=0.5)
        seen_entries = []
        asking.run(argparse.Namespace(feed=lambda *e: seen_entries.append(e[5])))
        assert seen_entries == ["trusted"] and asking.error is None and asking.notice is None, (seen_entries, asking.error)
        # idevicesyslog that cannot read the log says so and then sits there; ndjson output ends without a word when unplugged
        gives_up = ("import sys, time\nsys.stderr.write('ERROR: Could not connect to lockdownd: -17\\nCould not start logger for udid 0\\n')\nsys.stderr.flush()\ntime.sleep(30)\n")
        src = CommandSource([sys.executable, "-c", gives_up], "idevicesyslog", "test", stall=20, fmt="text")
        t0 = time.monotonic()
        src.run(argparse.Namespace(feed=lambda *e: None))
        assert "is locked" in src.error and time.monotonic() - t0 < 5, (src.error, time.monotonic() - t0)
        src = CommandSource([sys.executable, "-c", ""], "idevicesyslog", "test", fmt="json")
        src.run(argparse.Namespace(feed=lambda *e: None))
        assert "was disconnected" in src.error, src.error
        # a tool that ends and leaves a helper behind that holds its output open
        if os.name == "posix":
            helper = ["sh", "-c", "sleep 20 & echo $!; exit 0"]
            left = []
            t0 = time.monotonic()
            src = CommandSource(helper, "command", "test")
            src.note = lambda line: left.append(int(line))
            src.run(argparse.Namespace(feed=lambda *e: None))
            job = Job()
            job.start("t", lambda j: j.call(helper, 30))
            wait_for(lambda: job.state != "running", 5, "the job whose tool left a helper behind")
            rc, text, _e = run(helper, 1)
            assert rc == 124 and time.monotonic() - t0 < 8, (rc, time.monotonic() - t0)
            wait_for(lambda: not any(pid_alive(x) for x in left + [int(text)]), 3, "the helpers to be gone")
            # cancelled while the phone is asked for its list of files
            os.environ["UNIDENTIFIED_PMD3"] = "sh -c 'sleep 20' x"
            job.start("sysdiagnose", job_sysdiagnose("newest", None))
            wait_for(lambda: job.proc is not None and job.proc.poll() is None, 5, "the listing")
            assert job.cancel() and wait_for(lambda: job.state == "idle", 3, "the cancelled listing")
            del os.environ["UNIDENTIFIED_PMD3"]
            # many restarts leave no open files behind
            if os.path.isdir("/proc/self/fd"):
                src = CommandSource(["true"], "command", "test")
                before = len(os.listdir("/proc/self/fd"))
                for _ in range(20):
                    src.run(argparse.Namespace(feed=lambda *e: None))
                assert len(os.listdir("/proc/self/fd")) <= before + 4, (before, len(os.listdir("/proc/self/fd")))
        # stopped at the very moment the tool is started: it does not stay behind
        for i in range(12):
            src = CommandSource(["sleep", "20"], "command", "test")
            th = threading.Thread(target=src.run, args=(argparse.Namespace(feed=lambda *e: None),), daemon=True)
            th.start()
            time.sleep(i * 0.0004)
            src.stop()
            th.join(5)
            assert not th.is_alive() and (src.proc is None or src.proc.poll() is not None), i
        # a cache folder that is a link is not used, neither for new files nor for cleaning up
        os.makedirs(os.path.join(td, "cache2"))
        os.makedirs(os.path.join(td, "elsewhere", "job-999999-x"))
        os.symlink(os.path.join(td, "elsewhere"), os.path.join(td, "cache2", "unidentified-bridge"))
        saved_cache, os.environ["XDG_CACHE_HOME"] = os.environ["XDG_CACHE_HOME"], os.path.join(td, "cache2")
        sweep_work_dirs()
        assert work_base() is None and os.path.isdir(os.path.join(td, "elsewhere", "job-999999-x"))
        # a link among the fetched files is not handed out
        os.environ["UNIDENTIFIED_PMD3"] = "sh -c 'ln -s /etc/passwd \"$TMPDIR/sysdiagnose_2026.01.01_00-00-00+0000_iPhone-OS_iPhone_1.tar.gz\"' x"
        job = Job()
        job.start("sysdiagnose", job_sysdiagnose("wait", None))
        job.thread.join(10)
        assert job.state == "error" and "no sysdiagnose archive arrived" in job.msg, (job.state, job.msg)
        os.environ["XDG_CACHE_HOME"] = saved_cache
        del os.environ["UNIDENTIFIED_PMD3"]
        # Ctrl+C while an archive is copied to another disk: no half of it stays behind
        fetched, target = os.path.join(td, "fetched.tar"), os.path.join(td, "saved", "x.tar")
        os.makedirs(os.path.dirname(target))
        with open(fetched, "wb") as f:
            f.write(b"x" * 1000)

        def other_disk(_src, _dest):
            raise OSError(errno.EXDEV, "Invalid cross-device link")

        def interrupted_copy(_f, out, _size):
            out.write(b"x")
            raise KeyboardInterrupt
        real_rename, os.rename, real_copy, shutil.copyfileobj = os.rename, other_disk, shutil.copyfileobj, interrupted_copy
        try:
            with contextlib.suppress(KeyboardInterrupt):
                save_private(fetched, target)
        finally:
            os.rename, shutil.copyfileobj = real_rename, real_copy
        assert os.listdir(os.path.dirname(target)) == [] and os.path.exists(fetched)
        # commands that uv or pipx has just put into ~/.local/bin, before that is on PATH
        tool = os.path.join(td, ".local", "bin", "pymobiledevice3")
        os.makedirs(os.path.dirname(tool))
        with open(tool, "w") as f:
            f.write("#!/bin/sh\n")
        os.chmod(tool, 0o755)
        saved = {k: os.environ.get(k) for k in ("HOME", "PATH")}
        os.environ.update(HOME=td, PATH=os.path.join(td, "nowhere"))
        try:
            assert os.name != "posix" or (find_pmd3() == [tool] and find_tool("no-such-tool") is None)
        finally:
            os.environ.update({k: v for k, v in saved.items() if v is not None})
            os.remove(tool)
        user = os.environ.get("USER") or "someone"
        assert shareable(f"/home/{user}/x /Users/some.one/y {user}'s") in ("~/x ~/y <name>'s", f"~/x ~/y {user}'s") and (len(user) < 3 or user == "root" or user not in shareable(f"{user}: /home/{user}"))
        # what Linux sees on USB: a keyboard by Apple is no iPhone
        usb = os.path.join(td, "usb")
        for i, (vendor, product) in enumerate((("05ac", "024f"), ("1d6b", "0002"))):
            os.makedirs(os.path.join(usb, str(i)))
            for name, text in (("idVendor", vendor), ("idProduct", product)):
                with open(os.path.join(usb, str(i), name), "w") as f:
                    f.write(text + "\n")
        saved_usb, USB_DEVICES = USB_DEVICES, usb
        try:
            if sys.platform.startswith("linux"):
                assert iphones_on_usb() == 0 and (in_wsl() or "no iPhone on USB at all" in usb_advice(True))
                with open(os.path.join(usb, "0", "idProduct"), "w") as f:
                    f.write("12a8\n")
                assert iphones_on_usb() == 1 and "usbmuxd does not see it" in usb_advice(True)
            USB_DEVICES = None
            assert iphones_on_usb() is None and (in_wsl() or usb_advice(True) is None)
        finally:
            USB_DEVICES = saved_usb
        assert shareable("a 00000000-000A1234567890AB, " + "0a" * 20 + ", 02:00:00:00:00:01, +0001234567890, 24B100") == "a <id>, <id>, <address>, <number>, 24B100"
        # what a tool can print: a line of 1.5 MB, bytes that are no UTF-8, an 11 KB packet, a 64 KB message
        big_pkt = base64.b64encode(ARI.ari_demo()["long"]).decode()
        child = ("import sys, json\nw = sys.stdout.buffer.write\n"
                 "w(b'x' * 1500000 + b'\\n')\n"
                 "w(b'{\"message\": \"cellChanged: caf\\xe9 \\xff\", \"filename\": \"/x/CommCenter\"}\\n')\n"
                 f"w(json.dumps({{'message': 'ind: Bin=[{big_pkt}]', 'filename': '/x/CommCenter', 'label': {{'subsystem': 'com.apple.telephony.bb', 'category': 'ARI.09_net_cell'}}}}).encode() + b'\\n')\n"
                 "w(json.dumps({'message': 'cellMonitorUpdate: ' + 'z' * 65536, 'filename': '/x/CommCenter'}).encode() + b'\\n')\n")
        hub = Hub()
        pipe = Pipeline(hub, None, quiet=True, hints=False)
        src = CommandSource([sys.executable, "-c", child], "command", "test")
        src.run(pipe)
        entries = hub.since(0, 0)
        assert [len(e["m"]) for e in entries] == [19, 3, 20000] and entries[0]["m"] == "cellChanged: caf\ufffd \ufffd" and len(entries[1]["d"][0]) == len(big_pkt), [e["m"][:30] for e in entries]
        assert (pipe.stats["lines"], pipe.stats["errors"], pipe.stats["bad"]) == (3, 0, 0) and src.stopping and src.error is None, (dict(pipe.stats), src.error)
        # an exception inside a source does not end the reader; nor does a wall clock that is set back by an hour
        class Boom(Source):
            kind, label, n = "boom", "boom", 0

            def run(self, pipeline):
                self.n += 1
                if self.n == 1:
                    raise RuntimeError("unexpected")
                pipeline.feed(time.time() * 1000, "CommCenter", "com.apple.CommCenter", "", "Default", "cellChanged: after")
                self.stopping = True
        b3 = Bridge(ns(), Boom())
        b3.retry_delays = (0.3,)
        time, real_time = Clock(), time
        try:
            threading.Timer(0.1, lambda: setattr(time, "behind", 3600.0)).start()
            th = threading.Thread(target=b3.run_source, daemon=True)
            th.start()
            th.join(5)
        finally:
            time = real_time
        assert not th.is_alive()
        assert b3.pipeline.stats["text"] == 1 and b3.state == "ended" and any("internal error" in x for x in logged), (b3.state, logged[-3:])
        ok("sysdiagnose names, log archive packing, idevicesyslog 1.3 / 1.4 command lines, --udid and --source checks, stuck, crashing, asking and half-ended tools")

        # ---- 9. the whole bridge against scripts/fake-pymobiledevice3.py
        if not os.path.isfile(fake):
            print("  --  end-to-end tests skipped: scripts/fake-pymobiledevice3.py is not there")
        else:
            pidfile = os.path.join(td, "pids")
            os.environ["UNIDENTIFIED_PMD3"] = fake_cmd
            os.environ["FAKE_PMD3_PIDFILE"] = pidfile

            def fake_env(**kw):
                for k in [k for k in os.environ if k.startswith("FAKE_PMD3_") and k != "FAKE_PMD3_PIDFILE"]:
                    del os.environ[k]
                os.environ.update({"FAKE_PMD3_" + k.upper(): str(v) for k, v in kw.items()})

            def live_bridge(stall=0.0, **env):
                fake_env(**env)
                b = Bridge(ns(stall=stall, source="pymobiledevice3"), make_source(ns(stall=stall, source="pymobiledevice3")))
                b.retry_delays = (0.2,)
                b.usbmuxd_wait = 0.2
                _server, p = serve(b)
                threading.Thread(target=b.run_source, daemon=True).start()
                return b, p

            def status(p):
                return json.loads(http(p, "/api/status?k=testkey")[1])

            def no_tool_left():
                with open(pidfile) as f:
                    pids = [int(x) for x in f.read().split()]
                wait_for(lambda: not any(pid_alive(p) for p in pids), 6, "every started tool to be gone")
                return len(pids)

            # 9a. live stream → pipeline → /api/status and /api/live; the phone's details are looked up once the stream is up
            b, p = live_bridge()
            wait_for(lambda: status(p)["stream"]["packets"] == 12, what="the 12 demo packets")
            stt = wait_for(lambda: (lambda s: s if s["device"].get("product") else None)(status(p)), what="the device details")
            assert stt["state"] == "live" and stt["error"] is None and stt["source"] == {"kind": "pymobiledevice3", "label": "pymobiledevice3 (all log levels)", "limited": False}, stt
            assert stt["device"] == {"name": "Test iPhone", "product": "iPhone18,4", "ios": "27.1", "build": "24B100"}, stt["device"]
            assert (stt["stream"]["commcenter"], stt["stream"]["lines"], stt["stream"]["private"], stt["stream"]["info"], stt["stream"]["baseband"]) == (13, 13, 1, 9, "readable"), stt["stream"]
            assert stt["can"] == {"pull": True, "sysdiagnose": True, "wait": True, "trigger": True} and stt["notes"] == [] and stt["record"] is None
            assert abs(stt["stream"]["skew"]) < 30, stt["stream"]["skew"]
            text = sse(p, until=b"id: 11\n")
            first = json.loads(text.split("id: 1\ndata: ")[1].split("\n")[0])
            assert ids(text) == list(range(1, 12)) and set(first) == {"i", "t", "c", "m", "d"} and first["c"] == "ARI.07_net_plmn" and first["m"] == "ind", first
            assert abs(first["t"] / 1000 - time.time()) < 60 and ARI.ari_read(base64.b64decode(first["d"][0]))["kind"] == "registration"
            assert any(x.startswith("iPhone   Test iPhone") for x in logged) and any("log stream is up" in x for x in logged)
            b.stop()
            ok(f"fake iPhone: live stream → /api/status and /api/live (12 packets, device details), {no_tool_left()} tool runs, none left behind")

            # 9b. cable pulled, phone gone, plugged in again, then the tool goes silent: the stream comes back each time
            del logged[:]
            b, p = live_bridge(stall=1.0, plan="drop@5,nodevice,stall@4,ok", state=os.path.join(td, "plan-state"))
            seen_states = set()

            def all_in():
                s = status(p)
                seen_states.add((s["state"], (s["error"] or "")[:28]))
                return s["stream"]["packets"] == 12 and s["state"] == "live"
            wait_for(all_in, 20, "all 12 packets after unplug, replug and a stall")
            said = " | ".join(logged)
            assert "the iPhone was disconnected" in said and "no iPhone found" in said and "no log lines for 1 s" in said, said
            stt = status(p)
            assert (stt["stream"]["packets"], stt["stream"]["forwarded"], stt["stream"]["dup"], stt["seq"]) == (12, 11, 0, 11), stt["stream"]
            assert ids(sse(p, until=b"id: 11\n")) == list(range(1, 12))
            with open(os.path.join(td, "plan-state")) as f:
                assert json.load(f)["runs"] >= 4
            b.stop()
            no_tool_left()
            ok("fake iPhone: cable pulled → 'disconnected', no phone → 'no iPhone found', replug → live, silent tool → restarted after 1 s; nothing lost or doubled")

            # 9c. every failure a user can hit → one sentence in /api/status
            for kind, state, must in (("usbmuxd", "waiting", "usbmuxd is not running"), ("nodevice", "waiting", "no iPhone found"),
                                      ("udid", "waiting", "selected with --udid is not connected"), ("denied", "waiting", "Trust was declined"),
                                      ("locked", "waiting", "the iPhone is locked"), ("repair", "waiting", "no longer accepts this computer's pairing"),
                                      ("several", "waiting", "several devices are connected"), ("untrusted", "connecting", "tap Trust"),
                                      ("noservice", "waiting", "refused to start its log service"), ("refused", "waiting", "refused to start its log service"),
                                      ("managed", "waiting", "does not allow this"), ("unplug", "waiting", "was disconnected"), ("old", "waiting", "too old")):
                b, p = live_bridge(fail=kind)
                stt = wait_for(lambda: (lambda s: s if s["error"] and must in s["error"] and s["state"] == state else None)(status(p)), 8, f"{kind}: {must!r} in /api/status")
                assert "\n" not in stt["error"] and "pymobiledevice3.__main__" not in stt["error"] and stt["stream"]["commcenter"] == 0, stt["error"]
                b.stop()
            fake_env(fail="several")
            assert "several devices" in device_info()["error"] and device_info("00000000-0000000000000001")["product"] == "iPhone18,4"
            fake_env(fail="untrusted")
            assert "tap Trust" in device_info(timeout=1.0)["error"]
            no_tool_left()
            # usbmuxd not running: nothing is started again until its socket shows up (a phone was plugged in)
            sock = os.path.join(td, "usbmuxd")
            counter = os.path.join(td, "starts")
            USBMUXD_SOCKET = sock
            fake_env(plan="usbmuxd,ok", state=counter)
            b = Bridge(ns(source="pymobiledevice3"), make_source(ns(source="pymobiledevice3")))
            b.retry_delays, b.usbmuxd_wait = (0.2,), 30.0
            threading.Thread(target=b.run_source, daemon=True).start()
            wait_for(lambda: b.state == "waiting", what="usbmuxd missing")
            time.sleep(1.2)
            with open(counter) as f:
                assert json.load(f)["runs"] == 1                       # six retry pauses long, and not started again
            open(sock, "w").close()
            wait_for(lambda: b.state == "live", 6, "the stream after usbmuxd appeared")
            USBMUXD_SOCKET = None
            b.stop()
            no_tool_left()
            # usbmuxd's socket is there, but who is behind it? One that answers, a spinning one, one that hangs up, one that was killed, none
            def usbmuxd(how):
                path = os.path.join(td, "mux-" + how)
                s = socket.socket(socket.AF_UNIX)
                s.bind(path)
                held = [s]
                if how != "killed":
                    s.listen(0)
                if how == "full":                                      # its queue is full: the next connection is not even accepted
                    for _ in range(3):
                        c = socket.socket(socket.AF_UNIX)
                        c.setblocking(False)
                        held.append(c)
                        with contextlib.suppress(OSError):
                            c.connect(path)

                def serve_mux():
                    with contextlib.suppress(OSError):
                        while True:
                            c, _addr = s.accept()
                            with contextlib.suppress(OSError):
                                if how == "answers":
                                    n, _version, kind, tag = struct.unpack("<IIII", c.recv(16))
                                    assert plistlib.loads(c.recv(n))["MessageType"] == "ReadBUID" and (kind, tag) == (8, 1)
                                    said = plistlib.dumps({"BUID": "x"})
                                    c.sendall(struct.pack("<IIII", 16 + len(said), 1, 8, tag) + said)
                                if how == "silent":
                                    held.append(c)
                                    continue
                            c.close()
                if how in ("answers", "silent", "hangs-up"):
                    threading.Thread(target=serve_mux, daemon=True).start()
                return path, held
            saved_patience, USBMUXD_PATIENCE = USBMUXD_PATIENCE, 0.4
            fake_env()
            os.environ["UNIDENTIFIED_DOCTOR_SECONDS"] = "0.3"
            linux = sys.platform.startswith("linux")
            try:
                for how, state, says in (("answers", "up", "✓ usbmuxd is running"), ("silent", "stuck", "✗ usbmuxd is running but stuck"), ("hangs-up", "stuck", "✗ usbmuxd is running but stuck"),
                                         ("full", "stuck", "✗ usbmuxd is running but stuck"), ("killed", "down", "✗ "), ("nowhere", "down", "✗ ")):
                    if how == "full" and not linux:                    # other systems refuse where Linux lets one wait
                        continue
                    USBMUXD_SOCKET, held = usbmuxd(how) if how != "nowhere" else (os.path.join(td, "mux-nowhere"), [])
                    assert usbmuxd_state() == state, (how, usbmuxd_state())
                    said = explain_tool_error("ERROR: Unable to retrieve device list!")
                    assert ("is running but stuck" in said) == (state == "stuck") and (state == "stuck" or "usbmuxd is not running" in said), (how, said)
                    if linux:
                        printed = io.StringIO()
                        with contextlib.redirect_stdout(printed):
                            code = cmd_doctor(ns())
                            flush_console()
                        text = printed.getvalue()
                        assert says in text and ("looking for the iPhone" in text) == (state == "up") and (state == "up" or code == 1), (how, code, text)
                        assert ("sudo pkill -9 usbmuxd" in text) == (state == "stuck"), (how, text)
                    for c in held:
                        c.close()
            finally:
                USBMUXD_PATIENCE, USBMUXD_SOCKET = saved_patience, None
                del os.environ["UNIDENTIFIED_DOCTOR_SECONDS"]
            assert usbmuxd_state() is None and "is running but stuck" in explain_tool_error("542 | OSError: [Errno 107] Transport endpoint is not connected")
            no_tool_left()
            ok("usbmuxd: answers, spins, hangs up, was killed or is not there → told apart, and the doctor says what to do")
            ok("fake iPhone: usbmuxd down, no phone, wrong --udid, Trust declined / pending, locked, stale pairing, several devices → the right sentence in /api/status")

            # 9d. the phone's clock is far off; a second phone without the profile
            b, p = live_bridge(clock=-900)
            stt = wait_for(lambda: (lambda s: s if s["stream"]["packets"] == 12 else None)(status(p)), what="packets")
            assert stt["stream"]["skew"] < -800 and [n["id"] for n in stt["notes"]] == ["clock"] and "behind this computer's" in stt["notes"][0]["text"], stt["notes"]
            b.stop()
            redacted = os.path.join(td, "redacted.ndjson")
            with open(redacted, "w") as f:
                for i in range(30):
                    f.write(json.dumps({"t": 1e12 + i * 100, "c": "ARI.07_net_plmn", "s": "com.apple.telephony.bb", "m": "ind: Bin=[<private>]"}) + "\n")
                f.write(json.dumps({"t": 1e12 + 5000, "c": "5wi.cnf", "s": "com.apple.CommCenter", "m": "cellMonitorUpdate:<x> info:<CellInfo info=(\n  {\n  cellID = 7;\n  type = serving;\n  }\n)>"}) + "\n")
                f.write(json.dumps({"t": 1e12 + 6000, "c": "x", "s": "com.apple.SpringBoard", "p": "/x/SpringBoard", "m": "cellMonitorUpdate: not CommCenter"}) + "\n")
            b, p = live_bridge(replay=redacted)
            stt = wait_for(lambda: (lambda s: s if s["stream"]["text"] == 1 else None)(status(p)), what="the text entry")
            assert (stt["stream"]["private"], stt["stream"]["packets"], stt["stream"]["baseband"], stt["stream"]["lines"]) == (30, 0, "redacted", 31), stt["stream"]
            assert [n["id"] for n in stt["notes"]] == ["redacted"] and "not installed, or it has expired" in stt["notes"][0]["text"]
            entry = json.loads(sse(p, until=b"type = serving").split("id: 1\ndata: ")[1].split("\n")[0])
            assert set(entry) == {"i", "t", "c", "m"} and entry["c"] == "5wi.cnf" and entry["m"].count("\n") == 5, entry
            b.stop()
            no_tool_left()
            ok("fake iPhone: clock 15 minutes behind → remark with the skew; packets redacted → remark about the Baseband profile; text entry forwarded")

            # 9e. log pull and sysdiagnose through the HTTP API
            archive = os.path.join(td, "sysdiagnose_2026.02.03_04-05-06+0000_iPhone-OS_iPhone_00A000.tar.gz")
            with open(archive, "wb") as f:
                f.write(os.urandom(300000))
            b, p = live_bridge(sysdiagnose=archive, delay=0.3)
            base = work_base()
            assert base.startswith(td) and stat.S_IMODE(os.stat(base).st_mode) == 0o700

            def job_done(what):
                return wait_for(lambda: (lambda j: j if j["state"] != "running" else None)(json.loads(http(p, "/api/job?k=testkey")[1])), 20, what)

            code, body, _h = http(p, "/api/pull?minutes=45&k=testkey", method="POST", data=b"")
            j = json.loads(body)
            assert code == 200 and j["started"] is True and j["state"] == "running" and j["kind"] == "pull" and "bytes" in j and "elapsed" in j, j
            assert http(p, "/api/sysdiagnose?k=testkey", method="POST", data=b"")[0] == 409                               # one fetch at a time
            j = job_done("the log pull")
            assert j["state"] == "done" and re.match(r"^iphone-logs_\d{4}\.\d\d\.\d\d_\d\d-\d\d-\d\d\.tar$", j["name"]) and j["size"] > 1000 and "7 log files ready" in j["msg"], j
            code, body, hdrs = http(p, "/api/job/file?k=testkey")
            assert code == 200 and hdrs["Content-Type"] == "application/x-tar" and j["name"] in hdrs["Content-Disposition"] and len(body) == j["size"]
            with tarfile.open(fileobj=io.BytesIO(body)) as tf:
                tar_names = tf.getnames()
            assert len(tar_names) == 7 and all(n.startswith("iphone-logs/system_logs.logarchive/") and n.endswith((".tracev3", ".timesync")) for n in tar_names), tar_names
            blocks, off = [], 0                                                                                          # the raw headers, as the app's own reader sees them
            while off + 512 <= len(body) and body[off:off + 512].strip(b"\0"):
                head = body[off:off + 512]
                blocks.append((head[:100].rstrip(b"\0").decode(), head[156:157]))
                off += 512 + (int(head[124:136].rstrip(b"\0 ") or b"0", 8) + 511) // 512 * 512
            assert [b[0] for b in blocks] == tar_names and all(b[1] == b"0" for b in blocks), blocks
            assert http(p, "/api/job/file")[0] == 403
            for mode in ("newest", "wait", "trigger"):
                fake_env(sysdiagnose=archive, delay=1.0 if mode == "wait" else 0.3)
                code, body, _h = http(p, f"/api/sysdiagnose?mode={mode}&k=testkey", method="POST", data=b"")
                assert code == 200 and json.loads(body)["kind"] == "sysdiagnose", body
                if mode == "wait":
                    msg = wait_for(lambda: (lambda j: j["msg"] if "volume buttons" in j["msg"] or j["state"] != "running" else None)(json.loads(http(p, "/api/job?k=testkey")[1])), what="the prompt")
                    assert "about a second" in msg and "0.215" not in msg, msg
                j = job_done("sysdiagnose " + mode)
                assert j["state"] == "done" and j["name"] == os.path.basename(archive) and j["size"] == 300000 and "ready" in j["msg"] and "0.215" not in j["msg"], (mode, j)
                code, body, hdrs = http(p, "/api/job/file?k=testkey")
                with open(archive, "rb") as f:
                    assert code == 200 and body == f.read() and hdrs["Content-Type"] == "application/gzip", mode
            assert len(os.listdir(base)) == 1                                                                             # earlier fetches are gone
            assert http(p, "/api/forget?k=testkey", method="POST", data=b"")[0] == 200 and os.listdir(base) == []         # an erase in the app: the last one, too
            assert http(p, "/api/job/file?k=testkey")[0] == 404 and json.loads(http(p, "/api/job?k=testkey")[1])["name"] is None
            for kind, mode, must in (("timeout", "wait", "no sysdiagnose was started in time"), ("devmode", "trigger", "Developer Mode"),
                                     ("empty", "newest", "no finished sysdiagnose"), ("nodevice", "newest", "no iPhone found"), ("usbmuxd", "wait", "usbmuxd is not running")):
                fake_env(fail=kind, delay=0.2, sysdiagnose=archive)
                assert http(p, f"/api/sysdiagnose?mode={mode}&k=testkey", method="POST", data=b"")[0] == 200
                j = job_done(f"{mode} with {kind}")
                assert j["state"] == "error" and must in j["msg"] and j["size"] is None and http(p, "/api/job/file?k=testkey")[0] == 404, (kind, j)
                assert os.listdir(base) == []                                                                             # nothing stays after a failure
            fake_env(fail="nodevice")
            assert http(p, "/api/pull?k=testkey", method="POST", data=b"")[0] == 200 and "no iPhone found" in job_done("pull without a phone")["msg"]
            # cancel a wait that would take a minute
            fake_env(delay=60, sysdiagnose=archive)
            assert http(p, "/api/sysdiagnose?mode=wait&k=testkey", method="POST", data=b"")[0] == 200
            wait_for(lambda: b.job.proc is not None and b.job.proc.poll() is None, what="the waiting tool")
            code, body, _h = http(p, "/api/job/cancel?k=testkey", method="POST", data=b"")
            assert code == 200 and json.loads(body)["cancelled"] is True
            j = job_done("the cancelled wait")
            assert j["state"] == "idle" and j["msg"] == "cancelled" and os.listdir(base) == [], j
            # stopping the bridge while a fetch runs ends the tool and removes its files
            assert http(p, "/api/sysdiagnose?mode=wait&k=testkey", method="POST", data=b"")[0] == 200
            wait_for(lambda: b.job.proc is not None and b.job.proc.poll() is None and os.listdir(base), what="the second waiting tool")
            b.stop()
            assert os.listdir(base) == []
            no_tool_left()
            ok("fake iPhone: POST /api/pull → tar with only tracev3 + timesync; sysdiagnose newest / wait / trigger → file served; failures, cancel, clean-up")

            # 9f. the commands as a user runs them: pull to a file; live with a recording, ended by SIGTERM
            fake_env(sysdiagnose=archive, delay=0.2)
            out_dir = os.path.join(td, "out")

            def cli(*argv, cwd=None, **env):
                """Start the bridge's command; the call that is returned waits for it. All of them run at the same time."""
                p = bridges.start([sys.executable, "-I", "-B", os.path.abspath(__file__)] + list(argv), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                  env=dict(os.environ, **dict({"HOME": td}, **env)), cwd=cwd)

                def result():
                    stdout, stderr = p.communicate(timeout=60)
                    return argparse.Namespace(returncode=p.returncode, stdout=stdout, stderr=stderr)
                return result
            fetches = [(extra, name_re, os.path.join(out_dir, str(i)), cli(*extra, "-o", os.path.join(out_dir, str(i)))) for i, (extra, name_re) in enumerate((
                (["pull", "-m", "30"], r"^iphone-logs_.*\.tar$"), (["sysdiagnose"], r"^sysdiagnose_2026\.02\.03.*\.tar\.gz$"), (["sysdiagnose", "--wait"], r"^sysdiagnose_2026\.02\.03")))]
            # (USBMUXD_SOCKET_ADDRESS set: the doctor does not look for this computer's own usbmuxd)
            # without -o the file goes to the user's private folder, never to where the command was typed (that may be a git repository)
            own_home, typed_in = os.path.join(td, "own-home"), os.path.join(td, "typed-in")
            os.makedirs(typed_in)
            pull_default = cli("pull", "-m", "5", cwd=typed_in, HOME=own_home)
            pull_none = cli("pull", "-o", out_dir, FAKE_PMD3_FAIL="nodevice")
            doctor_none = cli("doctor", USBMUXD_SOCKET_ADDRESS="test", FAKE_PMD3_FAIL="nodevice")
            doctor_ok = cli("doctor", USBMUXD_SOCKET_ADDRESS="test", UNIDENTIFIED_DOCTOR_SECONDS="1.5")
            doctor_share = cli("doctor", "--share", USBMUXD_SOCKET_ADDRESS="test", UNIDENTIFIED_DOCTOR_SECONDS="1.5")
            doctor_old = cli("doctor", USBMUXD_SOCKET_ADDRESS="test", UNIDENTIFIED_DOCTOR_SECONDS="0.3", FAKE_PMD3_FAIL="old")
            with open(os.path.join(td, "qmi.ndjson"), "w") as f:
                f.writelines(json.dumps({"t": 1e12 + i, "c": "qmux1", "m": "QMI: Svc=0x03(NAS) Ind MsgId=0x004e Sim=1 Bin=[<private>]"}) + "\n" for i in range(30))
            doctor_qmi = cli("doctor", USBMUXD_SOCKET_ADDRESS="test", UNIDENTIFIED_DOCTOR_SECONDS="1.5", FAKE_PMD3_REPLAY=os.path.join(td, "qmi.ndjson"))
            bad_udid = cli("--udid=--version", "doctor")
            for extra, name_re, folder, done in fetches:
                r = done()
                files = os.listdir(folder) if os.path.isdir(folder) else []
                assert r.returncode == 0 and len(files) == 1 and re.match(name_re, files[0]) and "saved " in r.stdout and "0.215" not in r.stdout, (extra, r.returncode, r.stdout[-400:], r.stderr[-400:])
                assert stat.S_IMODE(os.stat(os.path.join(folder, files[0])).st_mode) == 0o600
            r = pull_default()
            folder = os.path.join(own_home, "Unidentified-live")
            assert r.returncode == 0 and os.listdir(typed_in) == [] and len(os.listdir(folder)) == 1 and stat.S_IMODE(os.stat(folder).st_mode) == 0o700, (r.stdout[-400:], r.stderr[-400:])
            r = pull_none()
            assert r.returncode == 1 and "failed: no iPhone found" in r.stdout, r.stdout
            r = doctor_none()
            assert r.returncode == 1 and "✗ no iPhone found" in r.stdout and "pymobiledevice3 11.84.0+fake" in r.stdout and "Fix the ✗ items" in r.stdout and "doctor --share" in r.stdout, r.stdout
            r = doctor_ok()
            assert r.returncode == 0 and "✓ iPhone: Test iPhone · iPhone18,4 · iOS 27.1 (24B100)" in r.stdout and "✓ 13 CommCenter log entries" in r.stdout, r.stdout
            assert "✓ 12 baseband packets readable" in r.stdout and "Ready: run" in r.stdout and "✗" not in r.stdout, r.stdout
            r = doctor_share()
            assert r.returncode == 0 and "Test iPhone" not in r.stdout and "(name left out) · iPhone18,4" in r.stdout and td not in r.stdout, r.stdout
            r = doctor_old()
            assert r.returncode == 1 and "✗ pymobiledevice3 9.9.1: the installed pymobiledevice3 is too old" in r.stdout, r.stdout
            r = doctor_qmi()
            assert "Qualcomm modem" in r.stdout and "30 baseband packets arrived redacted" in r.stdout, r.stdout
            r = bad_udid()
            assert r.returncode != 0 and "does not look like a device id" in r.stderr, r.stderr
            rec_dir = os.path.join(td, "home-rec")
            open(pidfile, "w").close()
            proc = bridges.start([sys.executable, "-I", "-B", os.path.abspath(__file__), "--port", "0", "--no-browser", "--record-dir", rec_dir],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=dict(os.environ, HOME=td))
            lines = []
            reader = threading.Thread(target=lambda: lines.extend(iter(proc.stdout.readline, "")), daemon=True)
            reader.start()
            wait_for(lambda: any("iPhone   Test iPhone" in x for x in lines), 20, "the bridge to report the stream and the phone: " + "".join(lines)[-500:])
            url = next(x.split()[1] for x in lines if x.strip().startswith("open "))
            with urllib.request.urlopen(url.replace("/?k=", "/api/status?k="), timeout=10) as resp:
                stt = json.loads(resp.read())
            assert stt["state"] == "live" and stt["stream"]["packets"] == 12 and stt["record"].startswith(rec_dir), stt
            proc.send_signal(signal.SIGTERM)
            assert proc.wait(15) == 0, proc.returncode
            reader.join(5)
            assert any("stopped — 13 CommCenter entries, 12 packets" in x for x in lines), lines[-3:]
            assert any(x.startswith("  record ") and "subscriber numbers" in x and "sysdiagnose" in x for x in lines), lines[:6]         # what it says about the file is true
            no_tool_left()
            recs = os.listdir(rec_dir)
            assert len(recs) == 1 and stat.S_IMODE(os.stat(rec_dir).st_mode) == 0o700 and stat.S_IMODE(os.stat(os.path.join(rec_dir, recs[0])).st_mode) == 0o600
            with gzip.open(os.path.join(rec_dir, recs[0]), "rt") as f:                                                     # complete: the gzip trailer is there
                rec_lines = [json.loads(x) for x in f]
            assert rec_lines[0]["unidentified"] == "live-recording" and rec_lines[0]["source"] == "pymobiledevice3" and len(rec_lines) == 13, len(rec_lines)
            # the recording replays through the bridge's own reader and through the fake to the same result
            pipe = Pipeline(Hub(), None, quiet=True, hints=False)
            ReplaySource(os.path.join(rec_dir, recs[0]), speed=0, keep_time=True).run(pipe)
            assert (pipe.stats["packets"], pipe.stats["forwarded"]) == (12, 11), dict(pipe.stats)
            b, p = live_bridge(replay=os.path.join(rec_dir, recs[0]), keep_time=1)
            wait_for(lambda: status(p)["stream"]["packets"] == 12, what="the recording replayed through the fake")
            assert [e["t"] for e in b.hub.since(0, 0)] == [r["t"] for r in rec_lines[1:-1]]                              # to the millisecond; the last one is the cut packet
            b.stop()
            no_tool_left()
            ok("commands: pull / sysdiagnose save an owner-only file; doctor and a bad --udid say what is wrong; SIGTERM ends the tool and completes the recording")

        # ---- 10. the fallback, against a made-up idevicesyslog 1.3: its own line format, [connected] marker, exit when unplugged
        stamp = time.strftime("%b %e %H:%M:%S")
        reg = base64.b64encode(ARI.ari_demo()["registered"]).decode()
        script = os.path.join(td, "idevicesyslog.py")
        with open(script, "w") as f:
            f.write("import sys, time\n"
                    "if '--help' in sys.argv:\n"
                    "    print('Usage: idevicesyslog [OPTIONS]\\n  -u, --udid UDID\\n  -x, --exit\\n  --no-colors\\n  -p, --process PROCESS'); sys.exit(0)\n"
                    "assert sys.argv[1:] == ['--no-colors', '-x', '-p', 'CommCenter'], sys.argv\n"
                    "print('[connected:00000000-0000000000000001]', flush=True)\n"
                    "time.sleep(0.4)\n"
                    f"print('{stamp} CommCenter(libARI.dylib)[87] <Notice>: ind: Bin=[{reg}]')\n"
                    f"print('{stamp} CommCenter[87] <Notice>: cellMonitorUpdate:<x> info:<CellInfo info=(\\n    {{\\n    cellID = 7;\\n    type = serving;\\n    }}\\n)>')\n"
                    f"print('{stamp} SpringBoard[60] <Notice>: cellMonitorUpdate: not CommCenter', flush=True)\n"
                    "time.sleep(0.4)\n"
                    "print('[disconnected:00000000-0000000000000001]', flush=True)\n")
        os.environ["UNIDENTIFIED_IDEVICESYSLOG"] = f"{shlex.quote(sys.executable)} -I -B {shlex.quote(script)}"
        os.environ["UNIDENTIFIED_PMD3"] = "none"                       # as if pymobiledevice3 were not installed
        real_lookups = (globals()["phone_tz_offset"], globals()["device_info"])
        globals()["phone_tz_offset"], globals()["device_info"] = (lambda udid=None: None), (lambda udid=None, timeout=25: {})    # no real phone is asked
        del logged[:]
        source = make_source(ns(source="auto"))                        # no pymobiledevice3: the fallback is chosen
        assert source.kind == "idevicesyslog" and source.limited and source.cmd[-4:] == ["--no-colors", "-x", "-p", "CommCenter"], source.cmd
        b = Bridge(ns(source="auto"), source)
        b.retry_delays = (0.2,)
        _server, p = serve(b)
        threading.Thread(target=b.run_source, daemon=True).start()
        wait_for(lambda: b.state == "live" and b.pipeline.stats["commcenter"] == 0, 8, "live on the [connected] marker, before any log line")
        stt = wait_for(lambda: (lambda s: s if s["state"] == "waiting" else None)(json.loads(http(p, "/api/status?k=testkey")[1])), 8, "the unplugged state")
        assert "the iPhone was disconnected" in stt["error"] and stt["source"]["limited"] is True and [n["id"] for n in stt["notes"]] == ["limited"], stt
        assert (stt["stream"]["packets"], stt["stream"]["text"], stt["stream"]["lines"], stt["stream"]["commcenter"]) == (1, 1, 3, 2), stt["stream"]
        assert stt["can"] == {"pull": False, "sysdiagnose": bool(shutil.which("idevicecrashreport")), "wait": False, "trigger": False}, stt["can"]
        wait_for(lambda: b.pipeline.stats["dup"] >= 2, 8, "the same lines again after the restart, dropped as duplicates")
        entries = b.hub.since(0, 0)
        assert [(e["c"], e["m"][:18]) for e in entries] == [("ARI", "ind"), ("", "cellMonitorUpdate:")] and entries[1]["m"].count("\n") == 5, entries
        assert all(abs(e["t"] / 1000 - time.time()) < 90 for e in entries) and b.pipeline.stats["packets"] == 1
        assert any("limited to Default-level messages" in x for x in logged), logged
        b.stop()
        assert http(p, "/api/pull?k=testkey", method="POST", data=b"")[0] == 200
        j = wait_for(lambda: (lambda j: j if j["state"] != "running" else None)(json.loads(http(p, "/api/job?k=testkey")[1])), 8, "the pull without pymobiledevice3")
        assert j["state"] == "error" and "pymobiledevice3 is not installed" in j["msg"], j
        globals()["phone_tz_offset"], globals()["device_info"] = real_lookups
        ok("fallback: idevicesyslog 1.3 lines → 1 packet + 1 multi-line text entry, 'limited' remark, unplug noticed, repeated backlog dropped")

        # ---- 11. what ran next to all this
        for finish in side:
            ok(finish())
    finally:
        on_signals(signal.SIG_IGN, "SIGINT", "SIGTERM", "SIGHUP")          # an impatient second Ctrl+C must not cut this short
        for s in servers:
            try:
                s.shutdown()
                s.server_close()
            except Exception:  # noqa: BLE001
                pass
        stop_all_children()
        os.environ.clear()
        os.environ.update(saved_env)
        USBMUXD_SOCKET = real_socket
        LOG_SINK = None
        bridges.close()                                 # some still run only when something above has failed
        with contextlib.suppress(OSError):              # never in place of the failure that brought us here
            td_obj.cleanup()
    print(f"selftest PASS ({time.time() - t_start:.0f} s)")
    return 0


def end_bridge(p):
    """Asks first: a bridge that is killed cannot end its tool."""
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(15)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


class TestBridges:
    """The bridges that the self-test starts as programs of their own. After close() none runs and none can be started any more."""

    def __init__(self):
        self.lock, self.procs, self.threads, self.closed = threading.Lock(), [], [], False

    def start(self, *a, **kw):
        with self.lock:
            assert not self.closed, "the self-test has already ended"
            kw["env"] = dict(kw["env"], UNIDENTIFIED_PARENT=str(os.getpid()))
            p = subprocess.Popen(*a, **kw)
            self.procs.append(p)
            return p

    def close(self):
        with self.lock:
            self.closed = True
        for p in self.procs:
            if p.poll() is None:
                p.terminate()
        for p in self.procs:
            end_bridge(p)
        for th in self.threads:                         # without a bridge they fail soon; until then they still write files
            th.join(5)


def selftest_side(td, clean_env, fake_cmd, bridges, inner):
    """The parts of the self-test that mostly wait, each in a thread with a bridge process of its own: a closed, a stopped and
    a slow terminal or browser; the REAL idevicesyslog and pymobiledevice3 of this computer, when they are installed,
    against scripts/fake-iphone.py (no real phone is asked: they are pointed at its socket). Returns functions that wait
    for one part, raise what went wrong in it, and return the line to print. `bridges` starts and ends its bridges; `inner`: see
    interrupted()."""
    import contextlib
    import plistlib
    import struct
    import urllib.error
    import urllib.request
    me = os.path.abspath(__file__)

    def bridge(name, *args, env=None, **kw):
        home = os.path.join(td, name)
        os.makedirs(home, exist_ok=True)
        kw = dict(dict(stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL), **kw)
        return home, bridges.start([sys.executable, "-I", "-B", me, "--port", "0", *args], env=dict(clean_env, HOME=home, XDG_CONFIG_HOME=home, XDG_CACHE_HOME=home, **(env or {})), **kw)

    def read_until(p, needle, timeout=25):
        got, end = b"", time.monotonic() + timeout
        while needle not in got:
            chunk = os.read(p.stdout.fileno(), 65536)
            assert chunk and time.monotonic() < end, got[-800:].decode("utf-8", "replace")
            got += chunk
        return got.decode("utf-8", "replace")

    def get(url):
        try:
            with urllib.request.urlopen(url, timeout=10) as resp:
                return resp.status, resp.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, ""

    def recorded(home):
        """Lines of the one recording; raises EOFError when it was cut off."""
        folder = os.path.join(home, "Unidentified-live")
        name, = os.listdir(folder)
        with gzip.open(os.path.join(folder, name), "rt") as f:
            return len(f.readlines())

    def until(cond, timeout, what):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            v = cond()
            if v:
                return v
            time.sleep(0.05)
        raise AssertionError(f"timed out waiting for: {what}")

    def closed_terminal():
        import fcntl
        import pty
        import termios
        master, slave = pty.openpty()
        home, p = bridge("closed", "--no-browser", env={"UNIDENTIFIED_PMD3": fake_cmd}, stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                         preexec_fn=lambda: (signal.signal(signal.SIGHUP, signal.SIG_DFL), fcntl.ioctl(0, termios.TIOCSCTTY, 0)))
        os.close(slave)
        got = b""
        while b"iPhone   Test" not in got:
            got += os.read(master, 4096)
        os.close(master)                                # SIGHUP, and from now on every line that is printed fails
        assert p.wait(20) == 0 and recorded(home) == 13, (p.returncode, recorded(home))
        return "the terminal window is closed: the bridge ends and the recording is complete"

    def slow_browser():
        script, note = os.path.join(td, "browser.sh"), os.path.join(td, "browser.args")
        with open(script, "w") as f:
            f.write(f"#!/bin/sh\nPATH=/usr/bin:/bin\necho \"$$ $*\" > {shlex.quote(note)}.part\nmv {shlex.quote(note)}.part {shlex.quote(note)}\nexec sleep 60 > /dev/null 2>&1\n")
        os.chmod(script, 0o755)
        # should the bridge ever try another browser, it must find none: a failing test once opened windows on the desktop
        nothing = os.path.join(td, "no-programs")
        os.mkdir(nothing)
        home, p = bridge("browser", env={"UNIDENTIFIED_PMD3": fake_cmd, "BROWSER": shlex.quote(script) + " %s", "DISPLAY": ":0", "PATH": nothing})
        try:
            key = re.search(r"/\?k=([\w-]+)", read_until(p, b"iPhone   Test")).group(1)
            until(lambda: os.path.exists(note), 10, "the browser to be started")
            with open(note) as f:
                url = f.read().split()[1]
            assert key not in url and "/open?t=" in url, url.replace(key, "<the key>")
            code, body = get(url)
            assert code == 200 and key in body and get(url)[0] == 403, code
            for sig in (signal.SIGHUP, signal.SIGTERM):
                p.send_signal(sig)
                time.sleep(0.02)
            assert p.wait(12) == 0 and recorded(home) == 13, (p.returncode, recorded(home))
        finally:
            end_bridge(p)
            with contextlib.suppress(FileNotFoundError), open(note) as f:
                os.kill(int(f.read().split()[0]), signal.SIGKILL)
        return "a browser that does not return, two signals in a row: recording complete; the key is not on the browser's command line, its link works once"

    def stopped_terminal():
        path = os.path.join(td, "many.ndjson")
        with open(path, "w") as f:
            for i in range(5000):
                f.write(json.dumps({"t": 1e12 + i * 10, "c": "x", "m": "cellMonitorUpdate:<x> info:<CellInfo info=(\n {\n cellID = %d;\n type = serving;\n }\n)>" % (1000 + i)}) + "\n")
        _home, p = bridge("stopped", "--no-browser", "--source", "replay:" + path, "--speed", "0", preexec_fn=lambda: signal.signal(signal.SIGHUP, signal.SIG_IGN))
        url = re.search(r"http://\S+", read_until(p, b"/?k=")).group(0).replace("/?k=", "/api/status?k=")     # and nothing is read after this
        until(lambda: json.loads(get(url)[1])["stream"]["text"] == 5000, 15, "all entries, although nobody reads the console")
        p.send_signal(signal.SIGHUP)
        time.sleep(0.6)
        assert p.poll() is None, "started with nohup, it must outlive its terminal"
        for _ in range(4):                              # somebody who does not want to wait
            p.send_signal(signal.SIGTERM)
            time.sleep(0.25)
        assert p.wait(10) in (0, 130), p.returncode
        return "a terminal that is stopped (Ctrl+S) holds up neither the stream nor the end of the bridge; with nohup it goes on without one"

    def one_browser():
        folder, called = os.path.join(td, "decoys"), os.path.join(td, "decoys.called")
        os.mkdir(folder)
        for name, end in (("mine", 1), ("xdg-open", 0), ("x-www-browser", 0), ("www-browser", 0)):
            with open(os.path.join(folder, name), "w") as f:
                f.write(f"#!/bin/sh\necho {name} >> {shlex.quote(called)}\nexit {end}\n")
            os.chmod(os.path.join(folder, name), 0o755)
        _home, p = bridge("onebrowser", "--source", "demo", "--speed", "0", "--exit-when-done", "--linger", "2",
                          env={"BROWSER": shlex.quote(os.path.join(folder, "mine")) + " %s", "DISPLAY": ":0", "PATH": folder})
        text = p.communicate(timeout=30)[0].decode()
        with open(called) as f:
            assert f.read().split() == ["mine"] and "no browser could be started" in text, text
        return "a browser that ends with an error: the bridge says so and starts no other one"

    def signal_in_wait():
        code = """if True:
            import importlib.util, os, signal, sys, threading, time
            spec = importlib.util.spec_from_file_location("bridge", sys.argv.pop(1))
            bridge = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(bridge)
            begun, sent = time.monotonic(), []

            def trace(frame, event, _arg):
                me = frame.f_locals.get("self")
                held = frame.f_code.co_name == "wait" and isinstance(me, threading.Event) and me._cond._lock.locked()
                if not sent and time.monotonic() - begun > (1.0 if held else 2.5):
                    sent.append(1)
                    os.kill(os.getpid(), signal.SIGTERM)
                return trace
            sys.settrace(trace)
            sys.exit(bridge.main())
            """
        p = bridges.start([sys.executable, "-I", "-B", "-c", code, me, "--port", "0", "--no-browser", "--source", "demo", "--speed", "0"], env=dict(clean_env, HOME=td),
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        try:
            assert p.wait(25) == 0, p.returncode
        except subprocess.TimeoutExpired:
            p.kill()                                    # (it would not listen to anything else)
            raise AssertionError("the bridge hangs when a signal arrives at the wrong moment")
        return "a signal in the middle of the main loop's wait ends the bridge"

    def interrupted():
        folder = os.path.join(td, "inner")
        os.mkdir(folder)
        with open(os.path.join(td, "inner.log"), "wb") as f:
            p = bridges.start([sys.executable, "-I", "-B", me, "--selftest"], env=dict(clean_env, TMPDIR=folder, UNIDENTIFIED_INNER="1"), stdout=f, stderr=f,
                              stdin=subprocess.DEVNULL, start_new_session=True)
        until(lambda: p.poll() is not None or any(os.path.exists(os.path.join(folder, x, "browser.args")) for x in os.listdir(folder)), 25, "a self-test with bridges of its own")
        p.send_signal(signal.SIGTERM)
        assert p.wait(40) == 130 and os.listdir(folder) == [] and not group_alive(p), (p.returncode, os.listdir(folder), group_alive(p))
        return "a self-test that is ended with `kill` leaves neither programs nor files behind"

    def phone(problem=None, **kw):
        import importlib.util
        spec = importlib.util.spec_from_file_location("fake_iphone", os.path.join(HERE, "fake-iphone.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        folder = tempfile.mkdtemp(prefix="p", dir=td)
        return m.FakeIphone(os.path.join(folder, "s"), problem, **kw).start()

    def wait_status(url, cond, what):
        last = {}

        def check():
            last.update(json.loads(get(url)[1]))
            return last if cond(last) else None
        try:
            return until(check, 20, what)
        except AssertionError as e:
            raise AssertionError(f"{e} — {json.dumps({k: last.get(k) for k in ('state', 'error', 'stream')})}")

    def stream_reply():
        # how libimobiledevice 1.4 (src/ostrace.c) reads the start of a stream; it is not on every computer that runs this test
        def take(n):
            data = b""
            while len(data) < n:
                more = here.recv(n - len(data))
                assert more, "the connection has ended"
                data += more
            return data
        here, there = socket.socketpair()
        here.settimeout(10)
        sim = phone()
        def play():
            try:
                sim.os_trace(there)
            except OSError:                                             # the reader below stops in the middle, as it should
                pass
        threading.Thread(target=play, daemon=True).start()
        try:
            sim.give_plist(here, {"Request": "StartActivity"})
            kind, size = struct.unpack(">BI", take(5))
            assert kind == 1 and size < 256 and plistlib.loads(take(size)) == {"Status": "RequestSuccessful"}, (kind, size)      # pymobiledevice3 reads one byte of the length
            assert take(1) == b"\x02" and take(struct.unpack("<I", take(4))[0])[0] == 2
        finally:
            sim.stop()
            here.close()
        return "the made-up iPhone answers so that idevicesyslog 1.4 understands it as well"

    def real_idevicesyslog():
        exe = find_tool("idevicesyslog")
        for problem, state, must in ((None, "live", ""), ("nopair", "waiting", "tap Trust"), ("locked", "connecting", "is locked")):      # (it waits for the passcode itself)
            sim = phone(problem)
            _home, p = bridge("idev", "--no-browser", "--no-record", "--source", "idevicesyslog", env={"UNIDENTIFIED_PMD3": "none", "UNIDENTIFIED_IDEVICESYSLOG": shlex.quote(exe),
                                                                                                        "USBMUXD_SOCKET_ADDRESS": "UNIX:" + sim.path})
            url = re.search(r"http://\S+", read_until(p, b"/?k=")).group(0).replace("/?k=", "/api/status?k=")
            stt = wait_status(url, lambda j: j["state"] == state and must in (j["error"] or "") and (problem or j["stream"]["text"] == 2), f"idevicesyslog, {problem}")
            assert problem or stt["stream"]["packets"] >= 1, stt["stream"]
            p.send_signal(signal.SIGTERM)
            assert p.wait(12) == 0
            sim.stop()
        return "the real idevicesyslog against a made-up iPhone: entries arrive; not trusted and locked are explained at once"

    def real_pmd3():
        exe = shlex.quote(find_tool("pymobiledevice3"))
        sim = phone()
        env = {"UNIDENTIFIED_PMD3": exe, "USBMUXD_SOCKET_ADDRESS": sim.path}
        home, p = bridge("pmd3", "--no-browser", env=dict(env, PYTHONIOENCODING="latin-1"))        # (the made-up phone logs an emoji and an escape sequence)
        url = re.search(r"http://\S+", read_until(p, b"/?k=")).group(0).replace("/?k=", "/api/status?k=")
        stt = wait_status(url, lambda j: j["stream"]["packets"] == 12 and j["stream"]["text"] == 2 and j["device"], "pymobiledevice3's live stream")
        assert stt["state"] == "live" and stt["device"]["product"] == "iPhone18,4" and abs(stt["stream"]["skew"]) < 30, stt
        p.send_signal(signal.SIGTERM)
        assert p.wait(12) == 0 and recorded(home) == 15, recorded(home)
        for args, name_re in ((["sysdiagnose"], r"^sysdiagnose_2026\.01\.02_06-07-08"), (["pull", "-m", "5"], r"^iphone-logs_")):
            home, p = bridge("pmd3-" + args[0], *args, "-o", os.path.join(td, "pmd3-" + args[0], "out"), env=env)
            text = p.communicate(timeout=40)[0].decode()
            assert p.returncode == 0 and re.match(name_re, os.listdir(os.path.join(home, "out"))[0]), text
        assert not [x for x in sim.log if x[0] == "Remove"], sim.log                                 # nothing is deleted on the phone
        sim.stop()
        sim = phone("locked")
        home, p = bridge("pmd3-locked", "sysdiagnose", env=dict(env, USBMUXD_SOCKET_ADDRESS=sim.path))
        text = p.communicate(timeout=40)[0].decode()
        assert p.returncode == 1 and "failed: the iPhone is locked — unlock it" in text and "by itself" not in text, text
        sim.stop()
        return "the real pymobiledevice3 against a made-up iPhone: live stream, log pull, newest sysdiagnose (nothing deleted on the phone), locked"

    have_phone = os.path.isfile(os.path.join(HERE, "fake-iphone.py")) and hasattr(socket, "AF_UNIX")
    linux = sys.platform.startswith("linux")             # elsewhere the decoys are not what Python would start
    parts = [(stopped_terminal, None), (signal_in_wait, None), (one_browser, None if linux else "Linux only"),
             (interrupted, None if fake_cmd and not inner else "the self-test inside the self-test"), (closed_terminal, None if fake_cmd else "scripts/fake-pymobiledevice3.py is not there"),
             (slow_browser, None if fake_cmd else "scripts/fake-pymobiledevice3.py is not there"), (stream_reply, None if have_phone else "scripts/fake-iphone.py is not there"),
             (real_idevicesyslog, None if have_phone and find_tool("idevicesyslog") else "idevicesyslog is not installed"),
             (real_pmd3, None if have_phone and find_tool("pymobiledevice3") else "pymobiledevice3 is not installed")]
    out = []
    for fn, missing in parts if os.name == "posix" else []:
        if missing:
            out.append(lambda fn=fn, missing=missing: f"(skipped {fn.__name__}: {missing})")
            continue
        result = {}

        def work(fn=fn, result=result):
            try:
                result["line"] = fn()
            except BaseException as e:  # noqa: BLE001 - handed to the caller
                result["error"] = e
        th = threading.Thread(target=work, daemon=True)
        th.start()
        bridges.threads.append(th)

        def finish(fn=fn, th=th, result=result):
            th.join(90)
            if "line" not in result:
                raise AssertionError(f"{fn.__name__}: {result.get('error') or 'did not finish'}") from result.get("error")
            return result["line"]
        out.append(finish)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", nargs="?", default="live", choices=["live", "doctor", "pull", "sysdiagnose"], help="what to do (default: live)")
    ap.add_argument("--source", default="auto", help="auto | pymobiledevice3 | idevicesyslog | stdin | demo | replay:<file> | cmd:<command> (default: auto)")
    ap.add_argument("--udid", help="which iPhone, when several are connected")
    ap.add_argument("--port", type=int, default=8765, help="port for the local web app (default 8765; 0 picks a free one)")
    ap.add_argument("--lan", action="store_true", help="also listen on the local network, e.g. to watch on the phone itself (plain HTTP — trusted networks only)")
    ap.add_argument("--no-browser", action="store_true", help="do not open the browser")
    ap.add_argument("--no-record", action="store_true", help="do not write the session to disk")
    ap.add_argument("--record-dir", default="~/Unidentified-live", help="where recordings go (default ~/Unidentified-live)")
    ap.add_argument("--record-all", action="store_true", help="record every CommCenter log line, not only packets and cell updates (large; for research)")
    ap.add_argument("--quiet", action="store_true", help="do not print the cell feed")
    ap.add_argument("--stall", type=float, default=90.0, help="restart the log stream after this many silent seconds (0 = never; default 90)")
    ap.add_argument("--speed", type=float, default=20.0, help="replay speed factor (0 = as fast as possible; default 20)")
    ap.add_argument("--keep-time", action="store_true", help="replay with the original timestamps instead of now")
    ap.add_argument("--exit-when-done", action="store_true", help="exit when a replay has finished (after --linger seconds)")
    ap.add_argument("--linger", type=float, default=0.0, help=argparse.SUPPRESS)
    ap.add_argument("--key", help=argparse.SUPPRESS)
    ap.add_argument("-m", "--minutes", type=int, default=45, help="pull: how far back (default 45; the phone keeps about 30 minutes of packets)")
    ap.add_argument("--wait", action="store_true", help="sysdiagnose: wait for one you trigger on the phone, then copy it")
    ap.add_argument("--trigger", action="store_true", help="sysdiagnose: start one from this computer, then copy it (experimental: iOS 18+, "
                    "needs Developer Mode and a mounted Developer Disk Image)")
    ap.add_argument("-o", "--out", default="~/Unidentified-live", help="pull / sysdiagnose: directory for the file (default ~/Unidentified-live)")
    ap.add_argument("--share", action="store_true", help="doctor: leave out names, ids and numbers, so that the output can be sent to somebody")
    ap.add_argument("--selftest", action="store_true", help="run the built-in tests (no iPhone needed)")
    try:
        sys.stdout.reconfigure(errors="replace")        # --help on a terminal that cannot show a dash
    except (AttributeError, ValueError, OSError):
        pass
    a = ap.parse_args()
    if sys.version_info < (3, 9):
        sys.exit("iphone-bridge.py needs Python 3.9 or later (this is %d.%d)" % sys.version_info[:2])
    if a.udid is not None and not UDID_RE.match(a.udid):
        ap.error("--udid does not look like a device id (letters, digits and dashes) — list the connected ones with: idevice_id -l")
    if a.key is not None and not re.match(r"^[A-Za-z0-9_\-]{8,128}$", a.key):
        ap.error("--key must be 8 to 128 letters, digits, - or _")

    def interrupt(_signum, _frame):                     # a closed terminal or `kill` stops the bridge the same way Ctrl+C does
        raise KeyboardInterrupt
    on_signals(interrupt, "SIGTERM", "SIGHUP")
    try:
        if a.selftest:
            return selftest()
        if a.command == "doctor":
            return cmd_doctor(a)
        if a.command == "pull":
            return cmd_fetch(a, "pull")
        if a.command == "sysdiagnose":
            return cmd_fetch(a, "sysdiagnose")
        return cmd_live(a)
    except KeyboardInterrupt:
        say()
        return 130
    finally:
        # The exit handlers need a few seconds at most. One more signal would only cut them short, and the traceback that Python
        # then prints waits for ever when the terminal is stopped.
        on_signals(signal.SIG_IGN, "SIGINT", "SIGTERM", "SIGHUP")


if __name__ == "__main__":
    sys.exit(main())
