#!/usr/bin/env python3
"""fake-iphone.py — a made-up iPhone behind a usbmuxd socket, to run the REAL tools without a phone.

scripts/fake-pymobiledevice3.py imitates what the tools print. This file goes one layer lower: it speaks the protocols
of usbmuxd, lockdownd and the four services the bridge needs, so the installed `pymobiledevice3` and `idevicesyslog`
run against it unchanged. That shows what they really print, and how they really fail, on this computer.

    python3 scripts/fake-iphone.py /tmp/iphone.sock &
    export USBMUXD_SOCKET_ADDRESS=/tmp/iphone.sock          # pymobiledevice3; libimobiledevice wants UNIX:/tmp/iphone.sock
    pymobiledevice3 lockdown info
    python3 scripts/iphone-bridge.py --no-record

What it serves: `lockdown info`; `com.apple.os_trace_relay` (live stream and log archive), `com.apple.syslog_relay`,
`com.apple.crashreportcopymobile` (file listing and copying) and `com.apple.mobile.notification_proxy`. The sessions
are unencrypted, which both tools accept when the phone asks for it. What a real iPhone does beyond that is not proven by it.

--problem makes the phone (or usbmuxd) refuse in one particular way:
    nodevice      nothing is plugged in                         locked       every service: PasswordProtected
    nopair        not paired yet, the Trust dialog stays open   denied       the user taps Don't Trust
    locked-pair   not paired, and locked                        stale        the phone has forgotten this computer
    managed       a management profile forbids the service      noservice    the phone does not know the service
    prohibited    the phone refuses to start the service        refused      the log request is answered with an error
    drop          the cable is pulled after the log entries     several      two phones are connected
    nosysdiagnose there is no DiagnosticLogs folder             unplug       usbmuxd still lists a phone that is gone
    inprogress    a sysdiagnose is being written; it is finished 2 seconds after the first look at the folder

Nothing here talks to a device or to the network. Standard library only; GPL-3.0 like the rest of the repository.
"""
import argparse
import io
import os
import plistlib
import posixpath
import socket
import struct
import sys
import tarfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
UDID = "00000000-0000000000000001"
SECOND_UDID = "00000000-0000000000000002"
SYSDIAGNOSE_DIR = "/DiagnosticLogs/sysdiagnose"
COMMCENTER = "/System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter"
LOCKDOWN_PORT = 62078
# A key pair made for this file and thrown away; only its public half exists. A tool needs one to offer a pairing.
PUBLIC_KEY = b"""-----BEGIN RSA PUBLIC KEY-----
MIIBCgKCAQEAxSkvPDTBTUOlSX7yMIoX5/Z5LOZEr+q/3GkLOXMXuMKUdjeQORNJ
vFkLpcCbUIvj/X5fYeE/5U0WmimoO1Cp/ecImlPyzPx/FgCpNzRgNkI2Ss6pHN5h
DM+IkfndSco/qqWMrWWtejCWP2P9lQOYN+nmzZGtw+21p/2emXzORsno2WNkAGRf
E1Hi1HEMWr2b9U0gwN1QxKKwrzLYNbcV4maeYa4/b/UYq/GlTujsaIJzUsCZW6qZ
xosFDncmC/zssfYbcg9/6m+6k1Dg7MHF9LVGCyChcVRyoHurJggnzl94Uc48dVa2
HIhiA0NsWeZ10Kke4EVDeV/9U99MrtGfUwIDAQAB
-----END RSA PUBLIC KEY-----
"""


def demo_entries():
    """(seconds since the start, process, level, subsystem, category, message): the bridge's demo session between lines
    of other processes, one multi-line CommCenter message and one that is hostile. The phone writes the bytes of a packet as
    hex pairs: aristoteles' tools/watch_syslog.py reads them like this from idevicesyslog, Apple's format string is
    "%{public}s: Bin=[%{public,libTelephonyDecoder:ARI}.*P]"."""
    sys.path.insert(0, HERE)
    sys.dont_write_bytecode = True
    import ari2cells as ARI
    out = []
    for i, (_ts, cat, p) in enumerate(ARI.synthetic_session()):
        payload = p if isinstance(p, str) else "'" + p.hex(" ").upper() + "'"
        out.append((i * 0.01, "/System/Library/CoreServices/SpringBoard.app/SpringBoard", 1, "com.apple.SpringBoard", "Common", f"noise line {i}"))
        out.append((i * 0.01, COMMCENTER, 1 if cat == "ARI.09_net_cell" else 0, "com.apple.telephony.bb", cat, f"ind: Bin=[{payload}]"))
    out.append((0.2, COMMCENTER, 0, "com.apple.CommCenter", "5wi.cnf",
                "Sent notification to 9 (of 68) clients: cellMonitorUpdate:<SubscriptionContext id=one> info:<CellInfo info=(\n        {\n"
                "        cellID = 7;\n        type = serving;\n    }\n)>"))
    out.append((0.21, COMMCENTER, 0, "com.apple.CommCenter", "sms", "cellChanged: \x1b]0;owned\x07 caf\u00e9 \U0001f4f6 text of a stranger"))
    return out


def trace_record(epoch, process, level, subsystem, category, message, image="/usr/lib/libARI.dylib", pid=87):
    """One record of com.apple.os_trace_relay, in the layout pymobiledevice3 reads (services/os_trace.py)."""
    texts = [x.encode() + b"\0" for x in (process, image, message, subsystem, category)]
    sec = int(epoch)
    head = struct.pack("<BIIIQ16sH", 2, 0x08, 129, pid, pid, bytes(16), len(texts[0])) + struct.pack("<QQ", 0, 0)
    head += struct.pack("<QI", sec, int((epoch - sec) * 1e6)) + struct.pack("<BBHI", 4, level, 0, 0) + struct.pack("<QQ16sH", 1, 1, bytes(16), len(texts[1]))
    head += struct.pack("<IIII", len(texts[2]), 0, len(texts[3]), len(texts[4])) + bytes(4)
    return head + b"".join(texts)


class FakeIphone:
    def __init__(self, path, problem=None, hold=None, date=None, sysdiagnose=None):
        self.path, self.problem, self.hold, self.sysdiagnose = path, problem, hold, sysdiagnose
        self.date = date or time.time
        self.log = []                       # what the tools asked for, in order: (message, detail)
        self.stopping = False
        self.sockets = set()
        self.listeners = []                 # connections that asked usbmuxd to be told about devices coming and going
        self.ports = {}
        self.first_look = None
        self.files = {SYSDIAGNOSE_DIR + "/sysdiagnose_2026.01.02_03-04-05+0000_iPhone-OS_iPhone_00A000.tar.gz": b"an older one",
                      SYSDIAGNOSE_DIR + "/sysdiagnose_2026.01.02_06-07-08+0000_iPhone-OS_iPhone_00A000.tar.gz": sysdiagnose or os.urandom(5 << 20)}
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(path)
        self.server.listen(32)

    # ---- plumbing
    def start(self):
        threading.Thread(target=self.serve, daemon=True).start()
        return self

    def serve(self):
        while not self.stopping:
            try:
                s, _ = self.server.accept()
            except OSError:
                return
            self.sockets.add(s)
            threading.Thread(target=self.guarded, args=(s,), daemon=True).start()

    def stop(self):
        self.stopping = True
        for s in [self.server, *self.sockets]:
            for end in (lambda x: x.shutdown(socket.SHUT_RDWR), lambda x: x.close()):
                try:
                    end(s)
                except OSError:
                    pass
        try:
            os.unlink(self.path)
        except OSError:
            pass

    def guarded(self, s):
        try:
            self.mux(s)
        except (OSError, EOFError, struct.error, ValueError, KeyError):
            pass                            # the tool went away, or sent something this phone does not understand
        finally:
            self.sockets.discard(s)
            s.close()

    @staticmethod
    def take(s, n):
        out = b""
        while len(out) < n:
            chunk = s.recv(n - len(out))
            if not chunk:
                raise EOFError
            out += chunk
        return out

    def take_plist(self, s):
        return plistlib.loads(self.take(s, struct.unpack(">I", self.take(s, 4))[0]))

    @staticmethod
    def give_plist(s, obj):
        body = plistlib.dumps(obj)
        s.sendall(struct.pack(">I", len(body)) + body)

    # ---- usbmuxd
    def devices(self):
        ids = [] if self.problem == "nodevice" else [UDID, SECOND_UDID] if self.problem == "several" else [UDID]
        return [{"DeviceID": n + 1, "MessageType": "Attached", "Properties": {"ConnectionSpeed": 480000000, "ConnectionType": "USB", "DeviceID": n + 1,
                                                                                "LocationID": 1, "ProductID": 4776, "SerialNumber": u, "UDID": u}} for n, u in enumerate(ids)]

    def mux(self, s):
        while True:
            size, version, _message, tag = struct.unpack("<IIII", self.take(s, 16))
            req = plistlib.loads(self.take(s, size - 16))
            kind = req.get("MessageType")
            self.log.append((kind, req.get("PortNumber")))

            def answer(obj, tag=tag, version=version):
                body = plistlib.dumps(obj)
                s.sendall(struct.pack("<IIII", 16 + len(body), version, 8, tag) + body)
            if kind == "ReadBUID":
                answer({"BUID": "00000000-0000-0000-0000-000000000000"})
            elif kind == "ListDevices":
                answer({"DeviceList": self.devices()})
            elif kind == "Listen":
                answer({"MessageType": "Result", "Number": 0})
                self.listeners.append(answer)
                for d in self.devices():
                    answer(d, tag=0)
            elif kind == "ReadPairRecord":
                if self.problem in ("nopair", "denied", "locked-pair"):
                    answer({"MessageType": "Result", "Number": 2})
                else:
                    pem = b"-----BEGIN CERTIFICATE-----\nbm90IG9uZQ==\n-----END CERTIFICATE-----\n"
                    answer({"PairRecordData": plistlib.dumps({"HostID": "11111111-1111-1111-1111-111111111111", "SystemBUID": "00000000-0000-0000-0000-000000000000",
                                                              "HostCertificate": pem, "HostPrivateKey": pem, "RootCertificate": pem, "RootPrivateKey": pem,
                                                              "DeviceCertificate": pem, "WiFiMACAddress": "02:00:00:00:00:01"})})
            elif kind == "Connect":
                port = socket.ntohs(req["PortNumber"])
                if self.problem == "unplug" or (port != LOCKDOWN_PORT and port not in self.ports):
                    answer({"MessageType": "Result", "Number": 2 if self.problem == "unplug" else 3})
                    continue
                answer({"MessageType": "Result", "Number": 0})
                if port == LOCKDOWN_PORT:
                    return self.lockdown(s, self.devices()[req["DeviceID"] - 1]["Properties"]["UDID"])
                return self.ports[port](s)
            else:                           # SavePairRecord, DeletePairRecord
                answer({"MessageType": "Result", "Number": 0})

    # ---- lockdownd
    def lockdown(self, s, udid):
        values = {"BuildVersion": "24B100", "DeviceClass": "iPhone", "DeviceName": "Test iPhone", "ProductType": "iPhone18,4", "ProductVersion": "27.1",
                  "ProductName": "iPhone OS", "UniqueDeviceID": udid, "UniqueChipID": 1, "WiFiAddress": "02:00:00:00:00:01", "DevicePublicKey": PUBLIC_KEY,
                  "TimeZone": "Etc/UTC", "TimeZoneOffsetFromUTC": 0.0, "TimeIntervalSince1970": time.time(), "PasswordProtected": self.problem == "locked"}
        dialogs = 0
        while True:
            req = self.take_plist(s)
            kind = req.get("Request")
            self.log.append((kind, req.get("Service") or req.get("Key")))
            out = {"Request": kind}
            if kind == "QueryType":
                out["Type"] = "com.apple.mobile.lockdown"
            elif kind == "GetValue":
                if req.get("Key"):
                    if req["Key"] in values:
                        out.update(Key=req["Key"], Value=values[req["Key"]])
                    else:
                        out["Error"] = "MissingValue"
                else:
                    out["Value"] = {} if req.get("Domain") else values
            elif kind == "StartSession":
                if self.problem == "stale":
                    out["Error"] = "InvalidHostID"
                else:
                    out.update(SessionID="1", EnableSessionSSL=False)
            elif kind == "Pair":
                dialogs += 1
                out["Error"] = {"denied": "UserDeniedPairing" if dialogs > 1 else "PairingDialogResponsePending",
                                "locked-pair": "PasswordProtected"}.get(self.problem, "PairingDialogResponsePending")
            elif kind == "StartService":
                error = {"locked": "PasswordProtected", "managed": "MCProtected", "noservice": "InvalidService", "prohibited": "ServiceProhibited"}.get(self.problem)
                service = {"com.apple.os_trace_relay": self.os_trace, "com.apple.syslog_relay": self.syslog, "com.apple.crashreportcopymobile": self.afc,
                           "com.apple.crashreportmover": self.crash_mover, "com.apple.mobile.notification_proxy": self.notifications}.get(req.get("Service"))
                if error or service is None:
                    out["Error"] = error or "InvalidService"
                else:
                    port = 50000 + len(self.ports)
                    self.ports[port] = service
                    out.update(Service=req["Service"], Port=port, EnableServiceSSL=False)
            self.give_plist(s, out)

    # ---- the services
    def end_of_log(self, s):
        """Everything is played: a quiet phone keeps the connection open, a pulled cable ends it."""
        if self.problem == "drop":
            for tell in self.listeners:
                try:
                    tell({"MessageType": "Detached", "DeviceID": 1}, tag=0)
                except OSError:
                    pass
            return
        end = None if self.hold is None else time.time() + self.hold
        s.settimeout(0.2)
        while not self.stopping and (end is None or time.time() < end):
            try:
                if not s.recv(4096):
                    return
            except socket.timeout:
                continue

    def os_trace(self, s):
        req = self.take_plist(s)
        self.log.append((req.get("Request"), {k: v for k, v in req.items() if k != "Request"}))
        if req.get("Request") == "CreateArchive":
            if self.problem == "refused":
                s.sendall(b"\x01")
                return self.give_plist(s, {"Status": "RequestFailed"})
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
                for name in ("Persist/0000000000000001.tracev3", "Special/0000000000000002.tracev3", "timesync/0000000000000001.timesync", "Info.plist"):
                    info = tarfile.TarInfo(name)
                    info.size = 4096
                    tar.addfile(info, io.BytesIO(bytes(4096)))
            s.sendall(b"\x01")
            self.give_plist(s, {"Status": "RequestSuccessful"})
            data = buf.getvalue()
            for i in range(0, len(data), 8192):
                s.sendall(b"\x03" + struct.pack("<I", len(data[i:i + 8192])) + data[i:i + 8192])
            return None
        # 01, the length (big endian), the answer. pymobiledevice3 takes the first four bytes for the length of the length, which works
        # because the answer is shorter than 256 bytes; libimobiledevice 1.4 reads it as it is.
        body = plistlib.dumps({"Status": "RequestFailed" if self.problem == "refused" else "RequestSuccessful"}, fmt=plistlib.FMT_BINARY)
        s.sendall(b"\x01" + struct.pack(">I", len(body)) + body)
        t0 = self.date()
        for dt, process, level, sub, cat, msg in demo_entries():
            rec = trace_record(t0 + dt, process, level, sub, cat, msg)
            s.sendall(b"\x02" + struct.pack("<I", len(rec)) + rec)
        return self.end_of_log(s)

    def syslog(self, s):
        """The old text relay: Default level and above, local time to the second, multi-line messages, entries end in NUL."""
        t0 = self.date()
        for dt, process, level, _sub, _cat, msg in demo_entries():
            if level != 1:
                stamp = time.strftime("%b %e %H:%M:%S", time.gmtime(t0 + dt))
                s.sendall(f"{stamp} Test-iPhone {os.path.basename(process)}(libARI.dylib)[87] <Notice>: {msg}\n".encode() + b"\0")
        return self.end_of_log(s)

    def crash_mover(self, s):
        s.sendall(b"ping\0")

    def notifications(self, s):
        while True:
            req = self.take_plist(s)
            self.log.append((req.get("Command"), req.get("Name")))
            if req.get("Command") == "ObserveNotification":
                time.sleep(0.3)
                self.give_plist(s, {"Command": "RelayNotification", "Name": req.get("Name")})

    def afc(self, s):
        """Apple File Conduit, reading only: list, stat, open, read, close."""
        handles = {}
        name = "sysdiagnose_2026.01.03_01-02-03+0000_iPhone-OS_iPhone_00A000.tar.gz"

        def listing():
            if self.problem == "nosysdiagnose":
                return {}
            if self.problem != "inprogress":
                return self.files
            self.first_look = self.first_look or time.monotonic()
            busy = "" if time.monotonic() - self.first_look > 2.0 else "IN_PROGRESS_"
            return {**self.files, f"{SYSDIAGNOSE_DIR}/{busy}{name}": self.sysdiagnose or bytes(1 << 20)}
        dirs = {"/", "/DiagnosticLogs", SYSDIAGNOSE_DIR} if self.problem != "nosysdiagnose" else {"/"}

        def norm(raw):
            return posixpath.normpath("/" + raw.split(b"\0")[0].decode().strip("/"))
        while True:
            _magic, total, _this, num, op = struct.unpack("<8sQQQQ", self.take(s, 40))
            data = self.take(s, total - 40)
            files = listing()

            def answer(op, body=b"", num=num):
                s.sendall(struct.pack("<8sQQQQ", b"CFA6LPAA", 40 + len(body), 40 + len(body), num, op) + body)
            if op == 3:                                                 # ReadDir
                path = norm(data)
                self.log.append(("ReadDir", path))
                if path not in dirs:
                    answer(1, struct.pack("<Q", 8))
                    continue
                names = {p[len(path.rstrip("/")) + 1:].split("/")[0] for p in [*dirs, *files] if p.startswith(path.rstrip("/") + "/")} - {""}
                answer(2, b"".join(n.encode() + b"\0" for n in [".", "..", *sorted(names)]))
            elif op == 10:                                              # GetFileInfo
                path = norm(data)
                if path not in dirs and path not in files:
                    answer(1, struct.pack("<Q", 8))
                    continue
                info = {"st_size": len(files.get(path, b"")), "st_blocks": 8, "st_nlink": 1, "st_ifmt": "S_IFDIR" if path in dirs else "S_IFREG",
                        "st_mtime": int(time.time() * 1e9), "st_birthtime": int(time.time() * 1e9)}
                answer(2, b"".join(f"{k}\0{v}\0".encode() for k, v in info.items()))
            elif op == 13:                                              # FileRefOpen
                path = norm(data[8:])
                self.log.append(("Open", path))
                handles[len(handles) + 1] = io.BytesIO(files.get(path, b""))
                answer(14, struct.pack("<Q", len(handles)))
            elif op == 15:                                              # FileRefRead
                handle, size = struct.unpack("<QQ", data[:16])
                answer(2, handles[handle].read(size))
            elif op == 8:                                               # RemovePath
                self.log.append(("Remove", norm(data)))
                answer(1, struct.pack("<Q", 0))
            else:                                                       # close, connection options, anything else: fine
                answer(1, struct.pack("<Q", 0))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("socket", help="the Unix socket to listen on (it must not exist yet)")
    ap.add_argument("--problem", help="see above")
    ap.add_argument("--hold", type=float, help="seconds the log stream stays open once everything is played (default: for ever)")
    a = ap.parse_args()
    phone = FakeIphone(a.socket, a.problem, a.hold)
    print(f"a made-up iPhone is listening on {a.socket} — Ctrl+C ends it", flush=True)
    try:
        phone.serve()
    except KeyboardInterrupt:
        phone.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
