#!/usr/bin/env python3
"""Writes scripts/decoder-vectors.json: baseband packets with the events a decoder has to make of them.

    python3 -I scripts/make-decoder-vectors.py <libqmi checkout>/data > scripts/decoder-vectors.json

There is no capture of a Qualcomm iPhone here, so the QMI decoders (scripts/ari2cells.py, www/index.html) are tested with
packets that do not come from them: this script shares no code with either. The bytes of every libqmi message are written by
walking libqmi's own definition files (qmi-service-nas.json, qmi-service-wms.json, LGPL-2.0-or-later), with the values given
by field name; a name or value that does not fit the definition is an error. The ARI packets are written from the layouts in
docs/decoder-facts-ari.md. The expected events are written by hand. (What the readers have to make of single packets,
broken ones included, is in scripts/reader-vectors.json.) A few cases hold records instead of packets, as the readers give them:
for what the decoder is ready for and no packet here can say.

Every identifier is made up. `ari2cells.py --selftest`, scripts/smoke.js and scripts/decoder-parity.js read the result."""
import base64
import json
import re
import struct
import sys

T0 = 1793962800000          # 2026-11-06T11:00:00Z
NUM = {"guint8": "<B", "gint8": "<b", "guint16": "<H", "gint16": "<h", "guint32": "<I", "gint32": "<i", "guint64": "<Q", "gfloat": "<f"}


# ---------------------------------------------------------------- libqmi definitions → bytes
class Service:
    def __init__(self, path, number):
        self.number = number
        self.defs = json.loads(re.sub(r"^\s*//.*$", "", open(path, encoding="utf-8").read(), flags=re.M))
        self.refs = {d["common-ref"]: d for d in self.defs if "common-ref" in d}

    def message(self, kind, name, client=1, trans=7, result=0, **tlvs):
        """kind rsp / ind; tlvs: TLV name (spaces as _) → value"""
        wanted = {"rsp": "Message", "ind": "Indication"}[kind]
        d = next(x for x in self.defs if x.get("type") == wanted and x.get("name") == name)
        by_name = {}
        for t in d["output"]:
            t = {**self.refs.get(t.get("common-ref"), {}), **t}
            by_name.setdefault(t.get("name", "").replace(" ", "_"), t)
        out = [(2, struct.pack("<HH", 1 if result else 0, result))] if kind == "rsp" else []
        for k, v in tlvs.items():
            k = {"NR5G_Signal": "5G_Signal_Strength"}.get(k, k)
            out.append((int(by_name[k]["id"], 16), encode(by_name[k], v, top=True)))
        return qmi(self.number, kind, int(d["id"], 16), out, client, trans)


def encode(spec, v, top=False):
    f = spec["format"]
    if f in NUM:
        return struct.pack(NUM[f], v)
    if f in ("sequence", "struct"):
        v = dict(v)
        out = b"".join(encode(c, v.pop(c["name"], default(c))) for c in spec["contents"])
        assert not v, f"{spec.get('name')} has no field {list(v)}"
        return out
    if f == "array":
        items = b"".join(encode(spec["array-element"], x) for x in v)
        if "fixed-size" in spec:
            assert len(v) == int(spec["fixed-size"])
            return items
        return struct.pack(NUM[spec["size-prefix-format"]], len(v)) + items
    if f == "string":
        v = v if isinstance(v, bytes) else v.encode()
        if "fixed-size" in spec:
            assert len(v) == int(spec["fixed-size"]), v
            return v
        return v if top else struct.pack(NUM[spec.get("size-prefix-format", "guint8")], len(v)) + v      # nested strings: one length byte
    raise ValueError(f)


def default(spec):
    f = spec["format"]
    if f in NUM:
        return 0
    if f == "string":
        return b"\xff" * int(spec.get("fixed-size", 0))
    if f == "array":
        return [default(spec["array-element"])] * int(spec.get("fixed-size", 0))
    return {}


def qmi(service, kind, msg, tlvs, client=1, trans=7):
    """QMUX, transaction and message header as in libqmi's qmi-message.c; the control service (0) counts its transactions in one byte"""
    body = b"".join(struct.pack("<BH", t, len(v)) + v for t, v in tlvs)
    flags = {"req": 0, "rsp": 2, "ind": 4}[kind]
    head = (struct.pack("<BH", flags, trans) if service else struct.pack("<BB", flags >> 1, trans)) + struct.pack("<HH", msg, len(body))
    rest = struct.pack("<BBB", 0x00 if kind == "req" else 0x80, service, client) + head + body
    return b"\x01" + struct.pack("<H", len(rest) + 2) + rest


def bcd(mcc, mnc):
    """PLMN digits as in 3GPP TS 24.008 figure 10.5.13"""
    a, b, c = (int(x) for x in mcc)
    d, e, f = [int(x) for x in mnc] + ([15] if len(mnc) == 2 else [])
    return [b << 4 | a, f << 4 | c, e << 4 | d]


# ---------------------------------------------------------------- ARI
# The builders were written by an agent that had read aristoteles (MIT licence, the source of the names of the parts) and this project's
# measuring notes, but neither this project's readers nor CellGuard or BaseTrace. a_state, a_new and the cases on rejects, on age and on
# cells with one id came later, by somebody who knew this project's readers.
def u8(x):
    return struct.pack("<B", x)


def u16(x):
    return struct.pack("<H", x)


def u32(x):
    return struct.pack("<I", x)


def u64(x):
    return struct.pack("<Q", x)


def fill(b, n):
    assert len(b) <= n, (len(b), n)
    return b + bytes(n - len(b))


def ari(group, message, parts, seq=1, trans=0):
    """12-byte header, then the parts with 4 bytes of header each; (number, data) in the order given"""
    body = b"".join(bytes([(i & 127) << 1, 0x20 | i >> 7, (len(d) & 63) << 2, len(d) >> 6]) + d for i, d in parts)
    n = len(body)
    return b"\xde\xc0\x7e\xab" + bytes([(group & 31) << 3, (seq & 127) << 1 | group >> 5, (n & 127) << 1 | (seq >> 7 & 1), n >> 7,
                                         (message & 3) << 6 | seq >> 8, message >> 2, (trans & 127) << 1, trans >> 7]) + body


SIM = (1, u32(0))


def of_sim(sim, raw):
    """The same packet for another SIM: its number is the first part"""
    assert raw[12:20] == bytes([2, 0x20, 16, 0]) + u32(0)
    return raw[:16] + u32(sim) + raw[20:]


NOTHING = b"\xff" * 4 + bytes(4)               # the network of a SIM without service


def a_plmn(mcc, mnc):
    return u16(mcc) + u16(mnc) + u32(mnc > 99)


def a_nr(size, mcc, mnc, tac, cid, arfcn, pci, bw):
    """5G serving cell: four versions of 52 to 84 bytes with the same beginning; the part has room for two entries"""
    b = u32(0) + u16(mcc) + u16(mnc) + u32(78) + u32(tac) + u64(cid) + u32(arfcn) + u32(pci) + u32(0) + u32(0) + u32(bw) + u32(1) + u32(7711)
    return fill(b + (u32(0) + u16(1) + u16(23) if size > 52 else b"") + (u32(1) * 2 if size > 60 else b""), 2 * size)


def a_lte_old(mcc, mnc, tac, cid, arfcn, pci, rb):
    """oldest version: 16 bits for the channel"""
    return u16(0) + u16(mcc) + u16(mnc) + u16(3) + u32(tac) + u32(cid) + u16(arfcn & 0xFFFF) + u16(pci) + bytes(8) + u8(rb) + bytes(3)


def a_lte(size, mcc, mnc, tac, cid, arfcn, pci, rb):
    return fill(u16(0) + u16(mcc) + u16(mnc) + u16(3) + u32(tac) + u32(cid) + u32(arfcn) + u32(pci) + bytes(8) + u8(rb) + u8(3), size)


def a_gsm(mcc, mnc, lac, cid, arfcn):
    return fill(u16(0) + u16(mcc) + u16(mnc) + u16(3) + u16(lac) + u16(cid) + u16(arfcn), 24)


def a_umts(mcc, mnc, lac, cid, arfcn, psc):
    return fill(u16(0) + u16(mcc) + u16(mnc) + u16(1) + u16(lac) + u16(0) + u32(cid) + u16(arfcn) + u16(psc), 28)


def a_near(size, wide, cells, room):
    """neighbour list: (channel, physical id, index of the strength); room for more entries than there are"""
    return fill(b"".join(fill((u32(c) if wide else u16(c & 0xFFFF)) + u16(p) + u16(s) + u16(20), size) for c, p, s in cells), size * room)


def a_info(message, lte=None, nr=None, gsm=None, umts=None, lte_near=(), nr_near=(), counts=None, sim=0, old=False, every=False, result=0, room=4):
    """Cell info: the reply 9/519 or the indication 9/775. A phone sends every version of every part side by side; to keep the file small,
    only the counts and the newest version are written, unless every is set. old: a baseband that does not know the newer ones."""
    k = {519: 0, 775: 1}[message]
    n = {"lte": len(lte_near), "nr": len(nr_near), **(counts or {})}
    p = [(1, u32(sim))] + ([(3, u32(result) + u32(result))] if message == 519 else [])

    def add(numbers, data):
        p.append((numbers[k], data))
    if umts:
        add((9, 7), u32(1)), add((10, 8), a_umts(*umts))
    if gsm:
        add((12, 10), u32(1)), add((13, 11), a_gsm(*gsm))
    if lte:
        add((15, 13), u32(1))
        if old or every:
            add((16, 14), a_lte_old(*lte))
    if lte_near:
        add((24, 22), u32(n["lte"]))
        if old or every:
            add((25, 23), a_near(8, False, lte_near, room))
    if lte and old:
        add((50, 42), a_lte(36, *lte))
    if lte_near and (old or every):
        add((51, 43), a_near(12, True, lte_near, room))
    if lte and every:
        add((52, 44), a_lte(36, *lte))
    if nr:
        add((53, 45), u32(1))
        if every:
            add((54, 46), a_nr(52, *nr))
    if nr_near:
        add((55, 47), u32(n["nr"]))
        if every:
            add((56, 48), a_near(24, True, nr_near, room))
    if lte and not old:
        add((57, 49), a_lte(52, *lte))
    if lte_near and not old:
        add((58, 50), a_near(24, True, lte_near, room))
    if nr and every:
        add((59, 51), a_nr(60, *nr))
    if nr_near:
        add((60, 52), a_near(32, True, nr_near, room))
    if nr:
        if every:
            add((61, 53), a_nr(68, *nr))
        add((62, 54), a_nr(84, *nr))
    return ari(9, message, p)


def a_cur(mcc, mnc, cid, tac, rat, band, lac=0xFFFF, area=0):
    """The reply "current cell" (9/520). area: the kind of area code, 1 = 4G, 2 = 5G; 0 leaves only the field with the technology.
    band: 100 + band for 4G, 284 + band for 5G"""
    b = a_plmn(mcc, mnc) + u32(cid & 0xFFFFFFFF) + u16(lac) + bytes(22) + b"\xff" + bytes(11) + u32(rat) + u32(band) + u32(0) + u16(tac & 0xFFFF if area == 1 else 0xFFFF) + bytes(2) + u32(area)
    assert len(b) == 68
    return ari(9, 520, [SIM, (3, u32(0)), (4, b), (5, u32(0)), (6, u32(1)), (18, u64(cid)), (19, u32(tac)), (20, u32(0))])


def a_new(mcc, mnc, tac, cid, rat, band, whole=True):
    """"The phone changed its cell" (9/769). whole: with the parts that have room for a 5G id and area"""
    return ari(9, 769, [SIM, (2, a_plmn(mcc, mnc)), (3, u32(cid & 0xFFFFFFFF)), (4, u16(0xFFFF)), (13, u32(rat)), (14, u32(band)), (16, u16(tac & 0xFFFF)), (17, u32(0))]
               + ([(23, u64(cid)), (24, u32(tac))] if whole else []))


def a_state(cs, ps, plmn=(262, 1), rat=3):
    """The reply to a question about the registration (7/539). cs, ps: (status[, the network's cause number]). It has no word of the modem and no mark "new" """
    (cs, ce), (ps, pe) = ((*x, 255)[:2] for x in (cs, ps))
    return ari(7, 539, [SIM, (3, u32(cs)), (5, u32(ce)), (6, u32(ps)), (8, u32(pe)), (9, u32(0)), (11, (a_plmn(*plmn) if plmn else NOTHING) + u32(rat)), (13, u32(0)), (26, u32(0)), (32, u32(0))])


def a_reg(cs, ps, plmn=(262, 1), rat=3, new=1):
    """Registration (7/769). cs, ps: (status, the modem's cause[, the network's cause number = 255 for none[, 1 if the phone itself refused]]). new: the mark "cause updated" """
    (cs, cc, ce, ci), (ps, pc, pe, pi) = ((*x, 255, 1 if x[1] == 17 else 0)[:4] if len(x) < 4 else x for x in (cs, ps))
    return ari(7, 769, [SIM, (2, u32(cs)), (3, u32(cc)), (4, u32(ce)), (5, u32(ps)), (6, u32(pc)), (7, u32(pe)), (8, u32(0)), (10, a_plmn(*plmn) + u32(rat)), (11, u32(103)),
                        (12, u32(0)), (13, u32(0)), (16, u32(new)), (17, u32(new)), (19, u32(1)), (20, u32(0)), (25, u32(ci)), (26, u32(pi))])


def a_signal(index, highest, rat, cell=None):
    """Signal (9/772): index of the received power, the highest index of its scale, technology; cell: where it was measured"""
    empty = b"\xff" * 14 + bytes(2) + b"\xff" * 5 + bytes(3) + b"\xff" * 8                   # no 2G or 3G cell
    return ari(9, 772, [SIM, (2, u8(index)), (3, u8(20)), (4, u32(highest)), (5, u32(34)), (6, u32(rat))] + ([(9, empty + cell)] if cell else []) + [(10, u32(0))])


def a_on_lte(cid, arfcn, pci, rb):
    return u32(cid) + u32(arfcn) + u16(pci) + u8(rb) + bytes([41, 20, 41, 20, 255]) + u32(12) + b"\xff" * 7 + b"\0" + b"\xff" * 4 + bytes(4) + b"\xff" + bytes(3)


def a_sms(tpdu, centre=bytes.fromhex("91001011223233"), behind=b""):
    """An incoming message (4/769): number of bytes, address of the service centre with its length in front, message. behind: what stands after its end.
    The centre is +000 111 222 333: no country has a code that begins with 0"""
    tpdu, address = bytes(tpdu), u8(len(centre)) + centre
    return ari(4, 769, [SIM, (2, u8(0x19)), (3, u32(0)), (4, u16(0)), (5, fill(u32(3) + u8(len(address) + len(tpdu)) + address + tpdu + behind, 184)), (6, u32(1)), (7, u8(0)), (8, u32(0))])


CONNECTED = ari(9, 809, [SIM, (2, u32(1)), (3, u32(3))])


OVER = ari(9, 809, [SIM, (2, u32(0)), (3, u32(3))])


def a_link(connected, enciphered):
    """Connection and encryption in one message (9/770)"""
    return ari(9, 770, [SIM, (2, u32(connected)), (3, u32(enciphered)), (5, u32(1))])


def a_lte16(mcc, mnc, tac, cid, arfcn, pci, rb, near=()):
    """The reply 9/519 with the oldest version of the 4G cell only, which has 16 bits for the channel; near: neighbours with the whole channel"""
    return ari(9, 519, [SIM, (3, u32(0) + u32(0)), (15, u32(1)), (16, a_lte_old(mcc, mnc, tac, cid, arfcn, pci, rb))] + ([(24, u32(len(near))), (58, a_near(24, True, near, 4))] if near else []))


# Records as the readers give them, for what no packet here can say
def r_reject(code=None, by="phone", number=None, new=None, area=None, cause=None, plmn=(262, 1)):
    return {"by": by, "domain": None, "cause3gpp": number, "cause": cause, "code": code, "isNew": new, "place": {"mcc": plmn[0], "mnc": plmn[1], "area": area}}


def r_reg(cs=None, ps=None, plmn=(262, 1), tech="4G", state="limited service"):
    """A registration; cs, ps: the reject in the domain"""
    said = {k: {"state": state, "reject": r and dict(r, domain=k.upper())} for k, r in (("cs", cs), ("ps", ps))}
    return {"proto": "ari", "kind": "registration", "label": "7/769 record", "sim": None, "truncated": False, "registered": False, "state": state, "tech": tech, "mcc": plmn[0], "mnc": plmn[1], **said, "cell": None}


def a_data(enciphered, result=0):
    """The reply "is data traffic enciphered" (3/569)"""
    return ari(3, 569, [SIM, (3, u32(result)), (9, u8(enciphered))])


# ---------------------------------------------------------------- the cases
def ev(sec, tech, plmn, area, cid, pci="", arfcn="", bw="", rssi="", nb="", type="cell", cipher="", reject=""):
    mcc, _, mnc = plmn.partition("-")
    return [T0 + round(sec * 1000), tech, mcc, mnc, str(area), str(cid), pci, arfcn, bw, rssi, nb, type, cipher, reject]


def cases(nas, wms):
    IND = "ind"
    LTE = dict(mcc="262", mnc="01", tac=4711, cid=12345678, arfcn=1300, pci=101)
    NR = dict(mcc="262", mnc="01", tac=471100, cid=9876543210, arfcn=636000, pci=501)

    # The packet that names the serving cell in most cases: the reply Get Cell Location Info, without neighbours or a measurement
    def location(**tlvs):
        return nas.message("rsp", "Get Cell Location Info", **tlvs)

    def lte_info(mcc, mnc, tac, cid, arfcn, pci, near=()):
        return {"PLMN": bcd(mcc, mnc), "Tracking Area Code": tac, "Global Cell ID": cid, "EUTRA Absolute RF Channel Number": arfcn & 0xFFFF, "Serving Cell ID": pci, "Cell": list(near)}

    def at_lte(**k):
        return location(Intrafrequency_LTE_Info_v2=lte_info(**{**LTE, **k}))

    def nr_info(mcc, mnc, tac, cid, pci, **more):
        return {"PLMN": bcd(mcc, mnc), "Tracking Area Code": list(tac.to_bytes(3, "big")), "Global Cell ID": cid, "Physical Cell ID": pci, "RSRP": -32768, **more}

    def at_nr(**k):
        c = {**NR, **k}
        return location(NR5G_ARFCN=c.pop("arfcn"), NR5G_Cell_Information=nr_info(**c))

    def at_umts(mcc="262", mnc="01", lac=301, cid=7654321, arfcn=10588, psc=44):
        return location(UMTS_Info_v2={"Cell ID": cid & 0xFFFF, "PLMN": bcd(mcc, mnc), "LAC": lac, "UTRA Absolute RF Channel Number": arfcn, "Primary Scrambling Code": psc, "RSCP": -32768}, UMTS_Cell_ID=cid)

    def at_gsm(mcc, mnc, lac, cid, arfcn):
        return location(GERAN_Info_v2={"Cell ID": cid, "PLMN": bcd(mcc, mnc), "LAC": lac, "GERAN Absolute RF Channel Number": arfcn, "RX Level": 0xFFFF})

    si = dict(Domain_Valid=1, Domain=3, LAC_Valid=1, LAC=0xFFFF, CID_Valid=1, Network_ID_Valid=1, MCC=b"262", MNC=b"01\xff")

    def sysinfo(**k):
        return {a.replace("_", " "): b for a, b in {**si, **k}.items()}

    def status(s):
        return {"Service Status": s, "True Service Status": s}

    def nr_service(cid):
        """System Info has room for 32 bits of the 5G cell id"""
        return nas.message(IND, "System Info", NR5G_Service_Status_Info=status(2), NR5G_System_Info=sysinfo(CID=cid & 0xFFFFFFFF), NR5G_Tracking_Area_Code=[7, 48, 60])

    yield "QMI cell identities", [
        (0, 1, at_lte(mcc="460", mnc="00")),                                                   # MNC 00
        (1, 1, nr_service(NR["cid"])),                                                         # 32 bits of a cell id never seen in full: not a cell
        (2, 1, at_nr()),
        (3, 1, nr_service(NR["cid"])),                                                         # now it is known
        (4, 1, at_gsm("001", "01", 303, 4321, 975)),                                           # test network 001-01
        (5, 1, nr_service(NR["cid"])),                                                         # still known, on another cell
        (6, 1, at_umts(mcc="310", mnc="260")),
        (7, 1, at_lte(cid=1 << 28)),                                                           # no 4G cell id is that long
    ], [
        ev(0, "4G", "460-00", 4711, 12345678, 101, 1300),
        ev(2, "5G", "262-01", 471100, 9876543210, 501, 636000),
        ev(3, "5G", "262-01", 471100, 9876543210, 501, 636000),
        ev(4, "2G", "001-01", 303, 4321, "", 975),
        ev(5, "5G", "262-01", 471100, 9876543210),
        ev(6, "3G", "310-260", 301, 7654321, 44, 10588),
    ], {"dropped:5G cell id cut to 32 bits": 1, "dropped:cell location without a usable cell": 1}

    twin = NR["cid"] + (1 << 32)
    yield "QMI: two 5G cells with the same low 32 bits", [
        (0, 1, at_nr()),
        (1, 1, at_nr(cid=twin, pci=502)),
        (2, 1, nr_service(NR["cid"])),                                                         # the cell the phone is on
        (3, 1, at_lte()),
        (4, 1, nr_service(NR["cid"])),                                                         # could be either
    ], [
        ev(0, "5G", "262-01", 471100, 9876543210, 501, 636000),
        ev(1, "5G", "262-01", 471100, twin, 502, 636000),
        ev(2, "5G", "262-01", 471100, twin, 502, 636000),
        ev(3, "4G", "262-01", 4711, 12345678, 101, 1300),
    ], {"dropped:5G cell id cut to 32 bits": 1}

    whole = location(Intrafrequency_LTE_Info_v2=lte_info(**LTE), NR5G_ARFCN=636000, UMTS_Info_v2={"PLMN": bcd("310", "260"), "LAC": 301})
    yield "QMI: damaged packets and messages nobody has described", [
        (0, 1, whole[:-10]),                                                                   # cut by the log inside the last element
        (1, 1, at_lte(cid=0xFFFFFFFF)),
        (2, 1, qmi(3, IND, 0x7001, [(1, b"\x01\x02\x03")])),
        (3, 1, qmi(3, IND, 0x7001, [])),
        (4, 0, qmi(0, "rsp", 0x23, [(2, bytes(4)), (1, bytes([5, 1]))])),                      # the control service: client 1 of service 5 is released
        (5, 1, nas.message(IND, "System Info")),                                               # nothing in it
    ], [ev(0, "4G", "262-01", 4711, 12345678, 101, 1300)], {"truncated": 1, "dropped:cell location without a usable cell": 1, "qmi:3/0x7001 ind": 2, "qmi:0/0x0023 resp": 1}

    rej = dict(Registration_Reject_Info_Valid=1, Registration_Reject_Domain=2, Registration_Reject_Cause=15)
    yield "QMI system info", [
        (0, 1, nas.message(IND, "System Info", LTE_Service_Status=status(2), LTE_System_Info_v2=sysinfo(CID=12345678, TAC_Valid=1, TAC=4711))),
        (1, 1, nas.message("rsp", "Get System Info", LTE_Service_Status=status(2), LTE_System_Info_v2=sysinfo(CID=12345679, MCC=b"310", MNC=b"260", TAC_Valid=1, TAC=4712))),
        (2, 1, nas.message(IND, "System Info", WCDMA_Service_Status=status(2), WCDMA_System_Info_v2=sysinfo(LAC=301, CID=7654321, Primary_Scrambling_Code_Valid=1, Primary_Scrambling_Code=44), WCDMA_Cipher_Domain=2)),
        (3, 1, nas.message(IND, "System Info", GSM_Service_Status=status(2), GSM_System_Info_v2=sysinfo(LAC=303, CID=4321), GSM_Cipher_Domain=0)),       # no domain enciphered: also an idle phone
        (4, 1, nas.message(IND, "System Info", LTE_Service_Status=status(1), LTE_System_Info_v2=sysinfo(CID=12345678, TAC_Valid=1, TAC=4711, **rej))),
        (5, 1, nas.message(IND, "System Info", LTE_Service_Status=status(1), LTE_System_Info_v2=sysinfo(CID=12345678, TAC_Valid=1, TAC=4711, **rej))),   # still the same reject
        (6, 1, nas.message(IND, "System Info", LTE_Service_Status=status(2), LTE_System_Info_v2=sysinfo(CID=12345678, TAC_Valid=1, TAC=4711))),
        (7, 1, nas.message(IND, "System Info", LTE_Service_Status=status(1), LTE_System_Info_v2=sysinfo(CID=12345678, TAC_Valid=1, TAC=4711, **rej))),   # a new one
        (8, 1, nas.message(IND, "System Info", LTE_Service_Status=status(0), LTE_System_Info_v2=sysinfo(CID=12345678, TAC_Valid=1, TAC=4711))),          # no service: no cell
        (9, 1, nas.message(IND, "System Info", NR5G_Service_Status_Info=status(2), NR5G_System_Info=sysinfo(CID=1286608618), NR5G_Tracking_Area_Code=[7, 48, 60])),
    ], [
        ev(0, "4G", "262-01", 4711, 12345678),
        ev(1, "4G", "310-260", 4712, 12345679),
        ev(2, "3G", "262-01", 301, 7654321, 44, cipher="ENCIPHERED"),
        ev(3, "2G", "262-01", 303, 4321),
        ev(4, "4G", "262-01", 4711, 12345678),
        ev(4, "4G", "262-01", 4711, 12345678, type="reject", reject="PS reject: #15 no suitable cells in area"),
        ev(5, "4G", "262-01", 4711, 12345678),
        ev(6, "4G", "262-01", 4711, 12345678),
        ev(7, "4G", "262-01", 4711, 12345678),
        ev(7, "4G", "262-01", 4711, 12345678, type="reject", reject="PS reject: #15 no suitable cells in area"),
    ], {"dropped:5G cell id cut to 32 bits": 1, "qmi:2G cipher domain none": 1}

    def lte_sig(rsrp):
        return dict(LTE_Signal_Strength={"RSSI": -70, "RSRQ": -11, "RSRP": rsrp, "SNR": 90})
    yield "QMI signal", [
        (0, 1, nas.message(IND, "Signal Info", **lte_sig(-90))),                               # no cell yet: kept for the next cell row
        (1, 1, at_lte()),
        (2, 1, nas.message(IND, "Signal Info", **lte_sig(-101), NR5G_Signal={"RSRP": -84, "SNR": 200})),     # 5G added to LTE: the LTE value
        (3, 1, nas.message("rsp", "Get Signal Info", **lte_sig(-32768))),                      # not measured
        (4, 1, nas.message("rsp", "Get Signal Strength", Signal_Strength={"Strength": -60, "Radio Interface": 8}, LTE_RSRP=-103)),
        (5, 1, at_umts()),                                                                     # the LTE value is not this cell's
        (6, 1, nas.message(IND, "Signal Info", WCDMA_Signal_Strength={"RSSI": -71, "ECIO": 10}, WCDMA_RSCP=-88)),
        (7, 1, nas.message(IND, "Signal Info", WCDMA_Signal_Strength={"RSSI": -72, "ECIO": 10})),            # RSSI is another quantity: it includes the noise
        (8, 1, nas.message(IND, "Signal Info", WCDMA_RSCP=88)),                                # no scale of RSCP has this value
        (400, 1, nas.message(IND, "Signal Info", WCDMA_RSCP=-93)),                             # the cell was named too long ago
    ], [
        ev(1, "4G", "262-01", 4711, 12345678, 101, 1300, "", -90),
        ev(2, "4G", "262-01", 4711, 12345678, 101, 1300, "", -101),
        ev(4, "4G", "262-01", 4711, 12345678, 101, 1300, "", -103),
        ev(5, "3G", "262-01", 301, 7654321, 44, 10588),
        ev(6, "3G", "262-01", 301, 7654321, 44, 10588, "", -88),
    ], {"qmi:signal without a serving cell of that RAT": 2}

    def lc(pci, rsrp):
        return {"Physical Cell ID": pci, "RSRQ": -110, "RSRP": rsrp, "RSSI": -700}
    ps = dict(PLMN=bcd("262", "01"))
    yield "QMI cell location", [
        (1, 1, nas.message("rsp", "Get Cell Location Info", Intrafrequency_LTE_Info_v2=lte_info(**LTE, near=[lc(101, -934), lc(102, -1050), lc(103, -1100)]),
                           Interfrequency_LTE_Info={"Frequency": [{"EUTRA Absolute RF Channel Number": 1300, "Cell": [lc(7, -1000)]}, {"EUTRA Absolute RF Channel Number": 6300, "Cell": []},
                                                                  {"EUTRA Absolute RF Channel Number": 9410, "Cell": [lc(8, -1000), lc(9, -1000)]}]},
                           LTE_Info_Neighboring_GSM={"Frequency": [{"Cell": [{"GERAN Absolute RF Channel Number": 20}]}]},
                           LTE_Info_Neighboring_WCDMA={"Frequency": [{"UTRA Absolute RF Channel Number": 10588, "Cell": [{"Primary Scrambling Code": 5}, {"Primary Scrambling Code": 6}]}]})),
        (2, 1, nas.message("rsp", "Get Cell Location Info", NR5G_Cell_Information=nr_info("262", "01", 471100, 9876543210, 501, RSRQ=-110, RSRP=-876, SNR=100),
                           NR5G_ARFCN=636000)),
        (3, 1, nas.message("rsp", "Get Cell Location Info", UMTS_Info_v2={"Cell ID": 7654321 & 0xFFFF, "PLMN": bcd("310", "260"), "LAC": 301, "UTRA Absolute RF Channel Number": 10588, "Primary Scrambling Code": 44, "RSCP": -85, "ECIO": -5,
                                                                          "Cell": [{"Primary Scrambling Code": 1}, {"Primary Scrambling Code": 2}], "Neighboring GERAN": [{"GERAN Absolute RF Channel Number": 9}]},
                           UMTS_Cell_ID=7654321)),
        (4, 1, nas.message("rsp", "Get Cell Location Info", GERAN_Info_v2={"Cell ID": 4321, **ps, "LAC": 303, "GERAN Absolute RF Channel Number": 975, "Base Station Identity Code": 12, "RX Level": 40,
                                                                           "Cell": [{"Cell ID": 4322, "GERAN Absolute RF Channel Number": 20, "RX Level": 30}, {"Cell ID": 4323, "GERAN Absolute RF Channel Number": 0xFFFF}]})),
        (5, 1, nas.message("rsp", "Get Cell Location Info", GERAN_Info_v2={"Cell ID": 0xFFFFFFFF, "PLMN": [255, 255, 255], "LAC": 0xFFFF})),
        (6, 1, nas.message("rsp", "Get Cell Location Info",                                    # 5G added to an LTE cell: a 5G cell without an identity
                           Intrafrequency_LTE_Info_v2={**ps, "Tracking Area Code": 4711, "Global Cell ID": 12345679, "EUTRA Absolute RF Channel Number": 1300, "Serving Cell ID": 102, "Cell": [lc(102, -1000)]},
                           NR5G_Cell_Information={"PLMN": [255, 255, 255], "Physical Cell ID": 502, "RSRP": -800})),
    ], [
        ev(1, "4G", "262-01", 4711, 12345678, 101, 1300, "", -93, 8),
        ev(2, "5G", "262-01", 471100, 9876543210, 501, 636000, "", -88),
        ev(3, "3G", "310-260", 301, 7654321, 44, 10588, "", -85, 3),
        ev(4, "2G", "262-01", 303, 4321, "", 975, "", -71, 2),
        ev(6, "4G", "262-01", 4711, 12345679, 102, 1300, "", -100),
    ], {"qmi:3/0x0043 resp": 6}

    def reject(cause, plmn=(262, 1), rat=8, dom=2):
        return nas.message(IND, "Network Reject", Radio_Interface=rat, Service_Domain=dom, Reject_Cause=cause, PLMN={"MCC": plmn[0], "MNC": plmn[1]})
    yield "QMI network reject", [
        (0, 1, reject(17)),                                                                    # before any cell: the network is known
        (1, 1, at_lte()),
        (2, 1, reject(11, (901, 70))),
        (3, 1, reject(8, dom=3)),
        (4, 1, nas.message(IND, "System Info", LTE_Service_Status=status(1),
                           LTE_System_Info_v2=sysinfo(CID=12345678, TAC_Valid=1, TAC=4711, Registration_Reject_Info_Valid=1, Registration_Reject_Domain=3, Registration_Reject_Cause=8))),       # the same reject again
        (5, 1, reject(0)),
        (6, 1, reject(200)),                                                                   # in no list of causes, but refused is refused
        (7, 1, nas.message(IND, "Network Reject", Radio_Interface=8, Service_Domain=1)),       # no cause
        (20, 1, reject(20)),                                                                   # the phone turns the network down: it failed the authentication
        (21, 1, reject(23)),                                                                   # … or its security does not fit
        (22, 1, reject(71)),                                                                   # the phone too, but an ordinary clash of key numbers
        (23, 1, reject(21)),
        (24, 1, reject(24)),
        (25, 1, reject(26, dom=1)),
    ], [
        ev(0, "4G", "262-01", "", 0, type="reject", reject="PS reject: #17 network failure"),
        ev(1, "4G", "262-01", 4711, 12345678, 101, 1300),
        ev(2, "4G", "901-70", "", 0, type="reject", reject="PS reject: #11 PLMN not allowed"),
        ev(3, "4G", "262-01", 4711, 12345678, 101, 1300, type="reject", reject="CS+PS reject: #8 PS and CS services not allowed"),
        ev(4, "4G", "262-01", 4711, 12345678, 101, 1300),
        ev(6, "4G", "262-01", 4711, 12345678, 101, 1300, type="reject", reject="PS reject: #200 see 3GPP TS 24.301"),
        ev(20, "4G", "262-01", 4711, 12345678, 101, 1300, type="reject", reject="PS reject by the phone: #20 MAC failure"),
        ev(21, "4G", "262-01", 4711, 12345678, 101, 1300, type="reject", reject="PS reject by the phone: #23 security capabilities mismatch"),
        ev(23, "4G", "262-01", 4711, 12345678, 101, 1300, type="reject", reject="PS reject by the phone: #21 synch failure"),
        ev(24, "4G", "262-01", 4711, 12345678, 101, 1300, type="reject", reject="PS reject by the phone: #24 security mode rejected"),
        ev(25, "4G", "262-01", 4711, 12345678, 101, 1300, type="reject", reject="CS reject by the phone: #26 authentication unacceptable"),
    ], {"qmi:reject reported by two messages": 1, "qmi:network reject cause 200": 1, "qmi:network reject cause none": 1,
        "qmi:network reject cause NGKSI_ALREADY_IN_USE": 1}

    def tpdu(first, pid):
        """SMS-DELIVER (TS 23.040): first octet, originating address of 11 digits (+000 12345678, a country code that does not exist), PID, DCS, time stamp, length, text"""
        return [first, 11, 0x91, 0x00, 0x10, 0x32, 0x54, 0x76, 0xF8, pid, 0, 0x62, 0x11, 0x60, 0x11, 0, 0, 0x40, 0]

    def report(fmt, data):
        return wms.message(IND, "Event Report", Transfer_Route_MT_Message={"Ack Indicator": 1, "Transaction ID": 5, "Format": fmt, "Raw Data": data})
    yield "QMI silent SMS", [
        (0, 1, report(6, tpdu(4, 0x40))),                                                      # no cell known: counted
        (1, 1, at_lte()),
        (2, 1, report(6, tpdu(4, 0x40))),
        (3, 1, report(6, tpdu(4, 0x00))),                                                      # an ordinary message
        (4, 1, report(0, tpdu(4, 0x40))),                                                      # CDMA
        (5, 1, report(6, tpdu(6, 0x40))),                                                      # a status report, not a message
        (6, 1, report(6, tpdu(4, 0x40)[:9])),
    ], [
        ev(1, "4G", "262-01", 4711, 12345678, 101, 1300),
        ev(2, "4G", "262-01", 4711, 12345678, 101, 1300, type="silent_sms"),
    ], {"dropped:silent SMS without a cell": 1}

    def serving(kind, name, radio, **k):
        return nas.message(kind, name, Serving_System={"Registration State": 1, "CS Attach State": 1, "PS Attach State": 1, "Selected Network": 1, "Radio Interfaces": radio},
                           Current_PLMN={"MCC": 262, "MNC": 1, "Description": "Test"}, **k)
    def told(cause, dom=2):
        """The NAS Event Report names neither technology nor network"""
        return nas.message(IND, "Event Report", Registration_Reject_Reason={"Service Domain": dom, "Reject Cause": cause})

    def refused(cause, dom=2, **k):
        """System Info of the cell with a reject"""
        return nas.message(IND, "System Info", LTE_Service_Status=status(1), LTE_System_Info_v2=sysinfo(**{**dict(CID=12345678, TAC_Valid=1, TAC=4711, Registration_Reject_Info_Valid=1, Registration_Reject_Domain=dom, Registration_Reject_Cause=cause), **k}))

    def on(sec, text="", plmn="262-01", **k):
        """An event on the cell of at_lte(); text: a reject"""
        return ev(sec, "4G", plmn, 4711, 12345678, 101, 1300, **({"type": "reject", "reject": text} if text else {}), **k)
    yield "QMI: one reject in three kinds of messages", [
        (0, 1, at_lte()),
        (1, 1, told(11)),                                                                      # the first one counts, although the others say more
        (1.1, 1, reject(11)),
        (1.2, 1, refused(11)),
        (3, 1, refused(11)),                                                                   # repeated until it is over
        (12, 1, reject(11)),                                                                   # 11 s later: the next one
        (12.1, 1, told(11)),
        (15, 1, reject(11)),                                                                   # the same kind of message again is another reject
        (15.1, 1, told(11)),
        (30, 1, told(8)),
        (40, 1, reject(8, dom=3)),                                                             # 10 s later, calls and data
        (60, 1, told(3)),
        (70.1, 1, reject(3)),                                                                  # a moment too late
        (100, 1, reject(12, dom=1)),                                                           # calls, then data: two rejects
        (100.1, 1, told(12)),
        (120, 1, reject(13, (262, 2))),                                                        # two networks: two rejects
        (120.1, 1, refused(13)),
        (140, 1, told(15)),
        (140.1, 1, reject(15, (262, 2))),                                                      # the same as far as anybody can tell, and now its network is known
        (140.2, 1, refused(15)),                                                               # … which is not this one
        (160, 1, reject(14, rat=4)),                                                           # on 2G: not by the 4G cell the phone is on
        (165, 1, reject(22)),
        (174, 1, told(22)),
        (183, 1, refused(22)),                                                                 # 18 s after the first one, whatever came in between
        (500, 1, told(6)),                                                                     # the cell was named too long ago: told with the network named last
        (500.1, 1, reject(6)),
        (520, 1, reject(7)),
        (530, 1, at_lte()),
        (531, 1, reject(5, rat=3)),                                                            # a technology that is in no list
        (540, 2, told(11)),                                                                    # another SIM, nothing known
    ], [
        on(0), on(1, "PS reject: #11 PLMN not allowed"), on(1.2), on(3),
        on(12, "PS reject: #11 PLMN not allowed"),
        on(15, "PS reject: #11 PLMN not allowed"),
        on(30, "PS reject: #8 PS and CS services not allowed"),
        on(60, "PS reject: #3 illegal UE"),
        on(70.1, "PS reject: #3 illegal UE"),
        on(100, "CS reject: #12 area not allowed"),
        on(100.1, "PS reject: #12 area not allowed"),
        ev(120, "4G", "262-02", "", 0, type="reject", reject="PS reject: #13 roaming not allowed in area"),
        on(120.1), on(120.1, "PS reject: #13 roaming not allowed in area"),
        on(140, "PS reject: #15 no suitable cells in area"),
        on(140.2), on(140.2, "PS reject: #15 no suitable cells in area"),
        ev(160, "2G", "262-01", "", 0, type="reject", reject="PS reject: #14 PS services not allowed in PLMN"),
        on(165, "PS reject: #22 congestion"), on(183), on(183, "PS reject: #22 congestion"),
        ev(500, "?", "262-01", "", 0, type="reject", reject="PS reject: #6 illegal ME"),
        ev(520, "4G", "262-01", "", 0, type="reject", reject="PS reject: #7 PS services not allowed"),
        on(530), on(531, "PS reject: #5 IMEI not accepted"),
    ], {"qmi:reject reported by two messages": 8, "dropped:reject without a cell": 1, "qmi:event report cause 11": 4, "qmi:network reject cause 11": 3, "qmi:system info cause 11": 1}

    three = dict(WCDMA_Service_Status=status(2), WCDMA_System_Info_v2=sysinfo(LAC=301, CID=7654321))
    three_refuses = dict(WCDMA_Service_Status=status(2), WCDMA_System_Info_v2=sysinfo(LAC=301, CID=7654321, Registration_Reject_Info_Valid=1, Registration_Reject_Domain=1, Registration_Reject_Cause=2))
    four = dict(LTE_Service_Status=status(2), LTE_System_Info_v2=sysinfo(CID=12345678, TAC_Valid=1, TAC=4711))
    both = nas.message(IND, "System Info", **three, LTE_Service_Status=status(1), LTE_System_Info_v2=sysinfo(CID=12345678, TAC_Valid=1, TAC=4711, Registration_Reject_Info_Valid=1, Registration_Reject_Domain=2, Registration_Reject_Cause=11))
    yield "QMI system info: which reject is a new one", [
        (0, 1, refused(11)),
        (60, 1, refused(11)),
        (61, 1, refused(11, MCC=b"310", MNC=b"260", CID=222333, TAC=99)),                      # by another network
        (120, 1, refused(13)),
        (180, 1, refused(11)),                                                                 # the cause has changed and changed back
        (240, 1, nas.message(IND, "System Info", **three)),                                    # 4G is gone
        (300, 1, refused(11)),
        (360, 1, nas.message(IND, "System Info", **four, **three_refuses)),                    # two technologies: one serving cell, and a reject on the other
        (361, 1, nas.message(IND, "System Info", **four, **three_refuses)),
        (362, 1, refused(11, dom=1)),
        (363, 1, refused(11)),                                                                 # another domain
        (364, 1, both),
        (365, 1, both[:-12]),                                                                  # cut by the log inside the 4G part: that says nothing about the reject in it
        (366, 1, both),
    ], [
        ev(0, "4G", "262-01", 4711, 12345678), ev(0, "4G", "262-01", 4711, 12345678, type="reject", reject="PS reject: #11 PLMN not allowed"),
        ev(60, "4G", "262-01", 4711, 12345678),
        ev(61, "4G", "310-260", 99, 222333), ev(61, "4G", "310-260", 99, 222333, type="reject", reject="PS reject: #11 PLMN not allowed"),
        ev(120, "4G", "262-01", 4711, 12345678), ev(120, "4G", "262-01", 4711, 12345678, type="reject", reject="PS reject: #13 roaming not allowed in area"),
        ev(180, "4G", "262-01", 4711, 12345678), ev(180, "4G", "262-01", 4711, 12345678, type="reject", reject="PS reject: #11 PLMN not allowed"),
        ev(240, "3G", "262-01", 301, 7654321),
        ev(300, "4G", "262-01", 4711, 12345678), ev(300, "4G", "262-01", 4711, 12345678, type="reject", reject="PS reject: #11 PLMN not allowed"),
        ev(360, "4G", "262-01", 4711, 12345678), ev(360, "3G", "262-01", 301, 0, type="reject", reject="CS reject: #2 IMSI unknown in HSS"),
        ev(361, "4G", "262-01", 4711, 12345678),
        ev(362, "4G", "262-01", 4711, 12345678), ev(362, "4G", "262-01", 4711, 12345678, type="reject", reject="CS reject: #11 PLMN not allowed"),
        ev(363, "4G", "262-01", 4711, 12345678), ev(363, "4G", "262-01", 4711, 12345678, type="reject", reject="PS reject: #11 PLMN not allowed"),
        ev(364, "4G", "262-01", 4711, 12345678), ev(365, "3G", "262-01", 301, 7654321), ev(366, "4G", "262-01", 4711, 12345678),
    ], {"truncated": 1}

    no_cell = dict(CID_Valid=0)
    no_net = dict(Network_ID_Valid=0, CID_Valid=0, TAC_Valid=0)
    silent = report(6, tpdu(4, 0x40))
    yield "QMI: a network that is named before or after the alert", [
        (0, 1, at_lte()),
        (1, 1, refused(3, **no_net)),                                                          # by the serving cell, as far as anybody can tell
        (3, 1, refused(3, **no_cell)),                                                         # the same reject, now with its network
        (60, 1, refused(3, **no_cell)),
        (100, 2, refused(3, **no_net)),                                                        # nothing known about this SIM
        (101, 2, told(3)),
        (103, 2, refused(3, **no_cell)),                                                       # now there is a network
        (104, 2, told(3)),
        (160, 2, refused(3, **no_cell)),
        (170, 3, refused(3, **no_net)),                                                        # nobody ever names the network: counted once
        (171, 3, told(3)),
        (180, 3, refused(3, **no_net)),
        (200, 4, at_lte()),
        (201, 4, told(3)),
        (202, 4, refused(3, **no_net)),                                                        # told by the Event Report already
        (230, 4, refused(3, **no_net)),
        (400, 1, silent),                                                                      # the cell was named too long ago, its network counts
        (500, 1, at_lte(mcc="310", mnc="260", tac=99, cid=222333)),
        (900, 1, silent),
        (901, 1, told(8)),
        (1000, 1, nas.message(IND, "System Info", LTE_Service_Status=status(2), LTE_System_Info_v2=sysinfo(MCC=b"001", **no_cell))),      # a network without a cell
        (1001, 1, silent),
        (1100, 1, nas.message(IND, "System Info", LTE_Service_Status=status(0), LTE_System_Info_v2=sysinfo(**no_cell))),      # no service there
        (1101, 1, silent),
    ], [
        on(0), on(1, "PS reject: #3 illegal UE"),
        ev(103, "4G", "262-01", 4711, 0, type="reject", reject="PS reject: #3 illegal UE"),
        on(200), on(201, "PS reject: #3 illegal UE"),
        ev(400, "?", "262-01", "", 0, type="silent_sms"),
        ev(500, "4G", "310-260", 99, 222333, 101, 1300),
        ev(900, "?", "310-260", "", 0, type="silent_sms"), ev(901, "?", "310-260", "", 0, type="reject", reject="PS reject: #8 PS and CS services not allowed"),
        ev(1001, "?", "001-01", "", 0, type="silent_sms"), ev(1101, "?", "001-01", "", 0, type="silent_sms"),
    ], {"dropped:reject without a cell": 1}

    def here(sec, tac=4711, cid=12345678, text=""):
        return ev(sec, "4G", "262-01", tac, cid, **({"type": "reject", "reject": "PS reject: #11 PLMN not allowed"} if text else {}))
    there = dict(TAC=4712, CID=12345679)
    yield "QMI: how long a reject is remembered", [
        *((1200 * i, 1, refused(11)) for i in range(10)),                                      # hours in one place
        (14400, 1, refused(11)),                                                               # an hour without a packet: remembered
        (18001, 1, refused(11)),                                                               # a second more: nobody knows whether it was over
        (18001.2, 1, told(11)),                                                                # the same one
        (18060, 1, refused(11, **there)),                                                      # another area
        (18060.2, 1, told(11)),
        *((18100 + 60 * i, 1, refused(11, **(there if i % 2 else {}))) for i in range(6)),     # to and fro between the two: told in both already
        (20000, 2, at_lte()),
        (20010, 2, refused(11, TAC=4712, CID_Valid=0)),                                        # refused in another area than the one of the cell named last
        (20030, 2, at_lte(tac=4712, cid=12345679)),                                            # which is named only now
        (20031, 2, refused(11, **there)),                                                      # the same one
        (20060, 2, refused(11)),                                                               # refused in the first area as well
    ], [
        here(0), here(0, text="R"), *(here(1200 * i) for i in range(1, 10)), here(14400), here(18001), here(18001, text="R"), here(18060, 4712, 12345679), here(18060, 4712, 12345679, "R"),
        *(here(18100 + 60 * i, *((4712, 12345679) if i % 2 else ())) for i in range(6)),
        on(20000), ev(20010, "4G", "262-01", 4712, 0, type="reject", reject="PS reject: #11 PLMN not allowed"), ev(20030, "4G", "262-01", 4712, 12345679, 101, 1300),
        ev(20031, "4G", "262-01", 4712, 12345679, 101, 1300), here(20060), here(20060, text="R"),
    ], {"event:reject": 5, "qmi:reject reported by two messages": 2}

    yield "QMI: details of a cell stay in its network, and the limits of a power", [
        (0, 1, at_nr()),
        (1, 1, nas.message(IND, "System Info", NR5G_Service_Status_Info=status(2), NR5G_System_Info=sysinfo(CID=NR["cid"] & 0xFFFFFFFF, MCC=b"310", MNC=b"260"), NR5G_Tracking_Area_Code=[7, 48, 60])),      # the same 32 bits under another network: another cell
        (2, 1, at_lte()),
        (3, 1, nas.message(IND, "System Info", LTE_Service_Status=status(2), LTE_System_Info_v2=sysinfo(CID=12345678, MCC=b"001", MNC=b"01\xff", TAC_Valid=1, TAC=77))),      # a copy of the cell id: PCI and channel of the first one are not known for it
        (4, 1, nas.message(IND, "System Info", LTE_Service_Status=status(2), LTE_System_Info_v2=sysinfo(CID=12345678, TAC_Valid=1, TAC=4711))),
        (5, 1, serving(IND, "Serving System", [5], LAC_3GPP=301, CID_3GPP=12345678, UMTS_Primary_Scrambling_Code=44)),      # already 3G, still the 4G cell: a scrambling code is no PCI
        (10, 2, nas.message(IND, "Signal Info", NR5G_Signal={"RSRP": -157, "SNR": 0})),        # no scale begins that low
        (11, 2, at_nr()),
        (12, 2, nas.message(IND, "Signal Info", NR5G_Signal={"RSRP": -156, "SNR": 0})),
    ], [
        ev(0, "5G", "262-01", 471100, 9876543210, 501, 636000),
        ev(2, "4G", "262-01", 4711, 12345678, 101, 1300),
        ev(3, "4G", "001-01", 77, 12345678),
        ev(4, "4G", "262-01", 4711, 12345678),
        ev(5, "4G", "262-01", 4711, 12345678),
        ev(11, "5G", "262-01", 471100, 9876543210, 501, 636000),
        ev(12, "5G", "262-01", 471100, 9876543210, 501, 636000, "", -156),
    ], {"dropped:5G cell id cut to 32 bits": 1, "corrected:rat": 1}

    month13 = tpdu(4, 0x40)
    month13[12] = 0x31
    lte = (262, 1, 4711, 12345678, 66700, 101, 100)
    yield "ARI silent SMS", [
        (0, 0, a_sms(tpdu(4, 0x40))),                                                          # no cell known: counted
        (1, 0, a_info(519, lte=lte)),
        (2, 0, a_sms(tpdu(4, 0x40))),
        (3, 0, a_sms(tpdu(0x84, 0x40))),                                                       # TP-Reply-Path set: a legal value
        (4, 0, a_sms(tpdu(0x84, 0x00))),                                                       # an ordinary message
        (5, 0, a_sms(month13)),                                                                # a time stamp that is none: the lengths in front say where the message is
        (6, 0, a_sms(tpdu(4, 0x00), behind=bytes(tpdu(4, 0x40)))),                             # what stands behind the end is no message
        (7, 0, a_sms(tpdu(4, 0x40), centre=b"")),                                              # without a service centre the message begins earlier
        (8, 0, a_sms(tpdu(6, 0x40))),                                                          # a status report
    ], [
        ev(1, "4G", "262-01", 4711, 12345678, 101, 66700, 20),
        ev(2, "4G", "262-01", 4711, 12345678, 101, 66700, 20, type="silent_sms"),
        ev(3, "4G", "262-01", 4711, 12345678, 101, 66700, 20, type="silent_sms"),
        ev(5, "4G", "262-01", 4711, 12345678, 101, 66700, 20, type="silent_sms"),
        ev(7, "4G", "262-01", 4711, 12345678, 101, 66700, 20, type="silent_sms"),
    ], {"dropped:silent SMS without a cell": 1, "sms_pid:0x40": 5, "sms_pid:0x0": 2, "sms_pid:None": 1}

    yield "QMI serving system and a handover", [
        (0, 1, serving("rsp", "Get Serving System", [8], LAC_3GPP=0xFFFE, CID_3GPP=12345678, LTE_TAC=4711)),
        (1, 1, at_lte()),
        (2, 1, at_nr()),
        (3, 1, serving(IND, "Serving System", [12], LAC_3GPP=0xFFFE, CID_3GPP=12345678, LTE_TAC=4711)),      # the new RAT with the old cell
        (4, 1, serving(IND, "Serving System", [5], LAC_3GPP=301, CID_3GPP=7654321)),
        (5, 1, serving(IND, "Serving System", [], CID_3GPP=7654321)),
    ], [
        ev(0, "4G", "262-01", 4711, 12345678),
        ev(1, "4G", "262-01", 4711, 12345678, 101, 1300),
        ev(2, "5G", "262-01", 471100, 9876543210, 501, 636000),
        ev(4, "3G", "262-01", 301, 7654321),
    ], {"dropped:5G cell id cut to 32 bits": 1}

    yield "QMI two SIMs and packets that say nothing", [
        (0, 1, at_lte()),
        (1, 2, at_lte(mcc="310", mnc="260", cid=222333, tac=99)),
        (2, 1, nas.message(IND, "Signal Info", **lte_sig(-90))),
        (3, 2, nas.message(IND, "Signal Info", **lte_sig(-110))),
        (5, 3, nas.message(IND, "Signal Info", **lte_sig(-110))),                              # a SIM without a cell
        (6, 1, nas.message("rsp", "Get Signal Info", result=74, **lte_sig(-80))),              # a failed reply
        (7, 1, qmi(3, "req", 0x43, [])),
        (8, 1, qmi(1, "rsp", 0x43, [(2, bytes(4)), (0x20, bytes(4))])),                                    # the same number in another service
        (9, 1, qmi(3, IND, 0x43, [])),
    ], [
        ev(0, "4G", "262-01", 4711, 12345678, 101, 1300),
        ev(1, "4G", "310-260", 99, 222333, 101, 1300),
        ev(2, "4G", "262-01", 4711, 12345678, 101, 1300, "", -90),
        ev(3, "4G", "310-260", 99, 222333, 101, 1300, "", -110),
    ], {"qmi:failed replies": 1, "qmi:signal without a serving cell of that RAT": 1}

    # ---- ARI: what goes wrong around a handover, and the cases the captures do not contain
    nr = (262, 1, 471100, 9876543210, 636000, 501, 90)
    yield "ARI handover: the new RAT with the old cell", [
        (0, 0, CONNECTED),
        (0, 0, a_cur(262, 1, 12345680, 4711, 8, 103)),                                         # before anything has tied this id to LTE
        (1, 0, a_info(519, lte=lte)),
        (2, 0, a_signal(53, 126, 8)),                                                          # already the new cell's signal
        (3, 0, a_cur(262, 1, 12345678, 4711, 8, 103)),
        (4, 0, a_data(1)),
        (5, 0, a_info(775, nr=nr)),
        (6, 0, a_cur(262, 1, 9876543210, 471100, 3, 78)),                                      # too long for a 4G id
        (7, 0, a_cur(262, 1, 9876543210, 471100, 8, 78)),
        (8, 0, a_info(519, lte=(262, 1, 4711, 12345680, 66700, 102, 100))),
        (9, 0, a_cur(262, 1, 12345681, 4711, 8, 103, area=1)),                                 # kind of area and band both say 4G: the reader puts it right
    ], [
        ev(0, "4G", "262-01", 4711, 12345680),                                                 # put right once the last packet has named the cell
        ev(1, "4G", "262-01", 4711, 12345678, 101, 66700, 20),
        ev(3, "4G", "262-01", 4711, 12345678, 101, 66700, 20),
        ev(4, "4G", "262-01", 4711, 12345678, 101, 66700, 20, cipher="ENCIPHERED"),
        ev(5, "5G", "262-01", 471100, 9876543210, 501, 636000, 90, -104),
        ev(6, "5G", "262-01", 471100, 9876543210, 501, 636000, 90, -104),
        ev(7, "5G", "262-01", 471100, 9876543210, 501, 636000, 90, -104),
        ev(8, "4G", "262-01", 4711, 12345680, 102, 66700, 20),
        ev(9, "4G", "262-01", 4711, 12345681),
    ], {"corrected:rat": 2}

    yield "ARI handover within one RAT: the signal belongs to the cell it names", [
        (0, 0, CONNECTED),
        (0, 0, a_info(519, lte=(262, 1, 4711, 555001, 1300, 77, 50))),
        (1, 0, a_signal(60, 97, 3, a_on_lte(555001, 1300, 77, 50))),
        (2, 0, a_info(519, lte=(262, 1, 4711, 555002, 1300, 78, 50))),
        (3, 0, a_signal(30, 97, 3)),                                                           # names no cell: the serving one is meant
        (4, 0, a_data(1)),
    ], [
        ev(0, "4G", "262-01", 4711, 555001, 77, 1300, 10),
        ev(1, "4G", "262-01", 4711, 555001, 77, 1300, 10, -81),
        ev(2, "4G", "262-01", 4711, 555002, 78, 1300, 10),
        ev(4, "4G", "262-01", 4711, 555002, 78, 1300, 10, -111, cipher="ENCIPHERED"),
    ], {}

    ok = (0, 17)
    yield "ARI rejects", [
        (0, 0, a_reg(ok, (2, 9))),                                                             # before any cell: the network is known
        (1, 0, a_info(519, lte=lte)),
        (2, 0, a_reg(ok, (2, 9))),                                                             # still the same
        (3, 0, a_reg((2, 14), (2, 9))),                                                        # CS too
        (4, 0, a_reg((2, 14), (2, 9))),
        (5, 0, a_reg(ok, ok)),
        (6, 0, a_reg(ok, (2, 9))),                                                             # a new one after the phone was registered
        (7, 0, a_reg(ok, (2, 14), plmn=(262, 2))),                                             # by another network than that of the serving cell
        (8, 0, a_reg(ok, (2, 9))),                                                             # the first one is not over, and marked as new too soon
        (9, 0, ari(9, 808, [SIM, (2, u32(4))])),
        (10, 0, a_reg(ok, (2, 10, 15))),                                                       # with the network's own number
        (11, 0, a_reg(ok, (2, 10, 13))),                                                       # the modem's word is the same, the number is not
        (12, 0, a_reg(ok, (2, 9, 255, 1))),                                                    # what the phone itself gives up is no reject and ends none
        (13, 0, a_reg(ok, (3, 4, 255, 1))),
        (14, 0, a_reg(ok, (2, 10, 13), new=0)),
        (15, 0, ari(8, 774, [SIM])),
        (16, 0, a_reg(ok, (2, 7))),                                                            # failed authentication, and nobody says who gave up
        (17, 0, a_reg(ok, ok)),
        (18, 0, a_reg(ok, (2, 7, 255, 1))),                                                    # the phone itself
    ], [
        ev(0, "4G", "262-01", "", 0, type="reject", reject="PS registration reject: forbidden PLMN (ARI FORB_PLMN, limited service)"),
        ev(1, "4G", "262-01", 4711, 12345678, 101, 66700, 20),
        ev(3, "4G", "262-01", 4711, 12345678, 101, 66700, 20, type="reject", reject="CS registration reject: rejected by the network (ARI REJ_BY_NETWORK, limited service)"),
        ev(6, "4G", "262-01", 4711, 12345678, 101, 66700, 20, type="reject", reject="PS registration reject: forbidden PLMN (ARI FORB_PLMN, limited service)"),
        ev(7, "4G", "262-02", "", 0, type="reject", reject="PS registration reject: rejected by the network (ARI REJ_BY_NETWORK, limited service)"),
        ev(9, "4G", "262-01", 4711, 12345678, 101, 66700, 20, type="reject", reject="RRC connection reject (rrc cause 0x4)"),
        ev(10, "4G", "262-01", 4711, 12345678, 101, 66700, 20, type="reject", reject="PS registration reject: #15 no suitable cells in area (limited service)"),
        ev(11, "4G", "262-01", 4711, 12345678, 101, 66700, 20, type="reject", reject="PS registration reject: #13 roaming not allowed in area (limited service)"),
        ev(15, "4G", "262-01", 4711, 12345678, 101, 66700, 20, type="reject", reject="RRC connection reject"),
        ev(16, "4G", "262-01", 4711, 12345678, 101, 66700, 20, type="reject", reject="PS registration reject: authentication failure (ARI AUTH_FAILURE, limited service)"),
        ev(18, "4G", "262-01", 4711, 12345678, 101, 66700, 20, type="reject", reject="PS registration reject: authentication failure (ARI AUTH_FAILURE, limited service)"),
    ], {"reg_cause:FORB_PLMN": 7, "reg_cause:NO_CARRIER": 1, "reg_cause:none": 16, "reg_cause:AUTH_FAILURE": 2}

    L = ("4G", "262-01", 4711, 12345678, 101, 66700, 20)

    def no(sec, text, *cell, dom="PS", end=" (limited service)", **k):
        """The row of a registration reject, on the cell lte unless another one is named"""
        return ev(sec, *(cell or L), type="reject", reject=f"{dom} registration reject{text}{end}", **k)
    N11, N12, N13 = ": #11 PLMN not allowed", ": #12 area not allowed", ": #13 roaming not allowed in area"
    yield "ARI: one reject, whoever tells it and however often", [
        (0, 0, a_info(519, lte=lte)),
        (1, 0, a_reg(ok, (2, 10, 11))),
        (2, 0, a_state((0,), (2, 11))),                                                        # the reply to a question: the number without a word
        (3, 0, a_reg(ok, (4, 10, 11), new=0)),                                                 # the state of the registration goes its way
        (4, 0, a_state((0,), (10, 11))),
        (5, 0, a_reg(ok, (2, 10), new=0)),                                                     # the word without the number
        (6, 0, a_reg(ok, (2, 9, 11), new=0)),                                                  # another word, but the number decides
        (8, 0, a_reg(ok, (2, 10, 11))),                                                        # marked as new, but too soon
        (9, 0, a_reg(ok, (3, 4, 255, 1))),                                                     # what the phone tries in between ends nothing
        (10, 0, a_reg(ok, (2, 10, 11), new=0)),
        (11, 0, a_reg(ok, (2, 10, 11))),                                                       # new, 10 s after the first row
        (20, 0, a_state((0,), (2, 11))),
        (20.9, 0, a_reg(ok, (2, 10, 11))),
        (21, 0, a_reg(ok, (2, 10, 11))),                                                       # new, 10 s after the second row
        (60, 0, a_state((0,), (2, 11))),                                                       # without the mark never, as long as it lasts
        (61, 0, a_state((0,), (0,))),                                                          # normal service: over
        (62, 0, a_state((0,), (2, 11))),
        (63, 0, a_reg(ok, (3, 17), new=0)),                                                    # "no reject": over, also without service
        (64, 0, a_reg(ok, (2, 10, 11), new=0)),
        (65, 0, a_reg(ok, (2, 10, 13), new=0)),                                                # another number under the same word
        (66, 0, a_reg(ok, (2, 10, 11), new=0)),                                                # the first one is not over
        (67, 0, a_reg((2, 10, 11), (2, 10, 11), new=0)),                                       # calls too
        (68, 0, a_state((0,), (2, 11))),                                                       # calls are over, data not
        (69, 0, a_reg((2, 10, 11), (2, 10, 11), new=0)),
        (80, 0, a_state((0,), (0,))),
        (81, 0, a_state((0,), (2, 12))),                                                       # the number first …
        (82, 0, a_reg(ok, (2, 10), new=0)),                                                    # … then a word: nothing speaks against it
        (83, 0, a_reg(ok, (2, 9), new=0)),                                                     # another word: another reject
        (84, 0, a_reg(ok, (2, 9, 12), new=0)),
        (85, 0, a_reg(ok, (0, 10, 13), new=0)),                                                # normal service with a reject beside it: told once
        (86, 0, a_reg(ok, (0, 10, 13), new=0)),
        (86.5, 0, a_reg(ok, (0, 10, 13), new=0)),
        (87, 0, a_reg(ok, (2, 9, 12), new=0)),                                                 # the one before was over with the normal service
        (88, 0, a_reg((2, 10, 14), (0, 10, 13), new=0)),                                       # normal service for data …
        (89, 0, a_reg((2, 10, 14), (0, 10, 13), new=0)),                                       # … ends nothing for calls
        (90, 0, a_reg(ok, ok)),
        (91, 0, a_reg(ok, (2, 9), new=0)),
        (92, 0, a_reg(ok, (2, 10), new=0)),
        (93, 0, a_state((0,), (2, 15))),                                                       # the number of the last one, as far as anybody can tell
        (94, 0, a_reg(ok, (2, 10, 13), new=0)),                                                # so this is another one
    ], [
        ev(0, *L), no(1, N11), no(11, N11), no(21, N11), no(62, N11), no(64, N11), no(65, N13), no(67, N11, dom="CS"), no(69, N11, dom="CS"),
        no(81, N12), no(83, ": forbidden PLMN (ARI FORB_PLMN, limited service)", end=""), no(85, N13, end=" (normal service)"), no(87, N12), no(88, ": #14 PS services not allowed in PLMN", dom="CS"),
        no(91, ": forbidden PLMN (ARI FORB_PLMN, limited service)", end=""), no(92, ": forbidden location area (ARI FORB_LAI, limited service)", end=""), no(94, N13),
    ], {"event:reject": 16}

    many = [*range(150, 171)]                                                                  # 21 numbers that no table explains
    yield "ARI: the last 20 rejects are remembered", [
        (0, 0, a_info(519, lte=lte)), *((1 + i, 0, a_reg(ok, (2, 10, n), new=0)) for i, n in enumerate(many + [many[-1], many[1], many[0]])),
    ], [ev(0, *L), *(no(1 + i, f": #{n} see 3GPP TS 24.301") for i, n in enumerate(many)), no(24, ": #150 see 3GPP TS 24.301")], {}

    yield "ARI: where a reject comes from", [
        (0, 0, a_info(519, lte=lte)),
        (1, 0, a_reg(ok, (2, 10, 11), plmn=(262, 2))),                                         # another network
        (2, 0, a_reg(ok, (2, 10, 11))),                                                        # that of the serving cell
        (3, 0, a_reg(ok, (2, 10, 11), plmn=(262, 2), new=0)),                                  # the first one is not over
        (4, 0, a_reg(ok, (2, 10, 11), rat=1, new=0)),                                          # on 2G: not by the 4G cell the phone is on
        (5, 0, a_reg(ok, (2, 10, 11), rat=0, new=0)),                                          # no technology: any of these
        (5.5, 0, a_reg(ok, (2, 10, 11), rat=6, new=0)),                                        # a number for several technologies at once: not known either
        (6, 0, a_state((0,), (2, 12), rat=0)),
        (7, 0, a_state((0,), (2, 14), plmn=None)),                                             # no network
        (8, 0, r_reg(ps=r_reject("REJ_BY_NETWORK", "network", 13, area=4999))),                # another area
        (9, 0, r_reg(ps=r_reject("REJ_BY_NETWORK", "network", 15, area=4711))),
        (9.2, 0, a_reg(ok, (2, 10, 22), rat=7)),
        (9.5, 0, a_reg(ok, ok)),
        (10, 0, a_reg((2, 9), (2, 9), plmn=(262, 2))),                                         # refused in both domains: not the network the phone is registered in
        (11, 0, a_signal(60, 97, 3, a_on_lte(555001, 1300, 77, 50))),                          # so a cell without a network is thought to be in 262-01
        (20, 1, of_sim(1, a_signal(60, 97, 3, a_on_lte(555002, 1300, 78, 50)))),               # another SIM: the network of its cell is not known
        (21, 1, of_sim(1, a_reg((2, 3), (2, 10, 11), plmn=(310, 260)))),                       # the network that refuses is taken for it
        (22, 1, of_sim(1, a_reg((2, 3), (2, 10, 11), plmn=(310, 260), new=0))),
        (30, 2, of_sim(2, a_state((2,), (2, 11), plmn=None))),                                 # neither cell nor network: counted, until the network is named
        (31, 2, of_sim(2, a_state((2,), (2, 11), plmn=None))),
        (32, 2, of_sim(2, a_state((2,), (2, 11)))),                                            # the same with the network
        (33, 2, of_sim(2, a_state((2,), (2, 12)))),
        (34, 3, of_sim(3, a_state((2,), (2, 11), plmn=None))),                                 # nobody ever names the network
        (35, 3, of_sim(3, a_state((2,), (2, 11), plmn=None))),
        (40, 4, of_sim(4, a_signal(60, 97, 3, a_on_lte(555003, 1300, 79, 50)))),               # a cell whose network is never named:
        (41, 4, of_sim(4, a_sms(tpdu(4, 0x40)))),                                              # its alert is counted like one without a cell
    ], [
        ev(0, *L), no(1, N11, "4G", "262-02", "", 0), no(2, N11), no(4, N11, "2G", "262-01", "", 0), no(6, N12), no(7, ": #14 PS services not allowed in PLMN"),
        no(8, N13, "4G", "262-01", 4999, 0), no(9, ": #15 no suitable cells in area"), no(9.2, ": #22 congestion"),
        no(10, ": forbidden PLMN (ARI FORB_PLMN, limited service)", "4G", "262-02", "", 0, dom="CS", end=""), no(10, ": forbidden PLMN (ARI FORB_PLMN, limited service)", "4G", "262-02", "", 0, end=""),
        ev(11, "4G", "262-01", "", 555001, 77, 1300, 10, -81),
        no(21, N11, "4G", "310-260", "", 555002, 78, 1300, 10, -81),
        no(32, N11, "4G", "262-01", "", 0), no(33, N12, "4G", "262-01", "", 0),
    ], {"dropped:reject without a cell": 1, "dropped:silent SMS without a cell": 1, "dropped:no identity": 2}

    def phone(code, **k):
        return r_reg(ps=r_reject(code, **k))
    yield "ARI: the phone turns the network down (records)", [
        (0, 0, a_info(519, lte=lte)),
        (1, 0, phone("MAC_FAILURE", new=True)),
        (2, 0, phone("MAC_FAILURE")),                                                          # told again
        (3, 0, phone("SYNCH_FAILURE", new=True)),
        (4, 0, phone("UE_SECURITY_CAP_MISMATCH", new=True)),
        (5, 0, phone("SECURITY_MODE_REJECTED", new=True)),
        (6, 0, phone("NON_EPS_AUTH_UNACCEPTABLE", new=True)),
        (7, 0, phone("NGKSI_ALREADY_IN_USE", new=True)),                                       # an ordinary clash of key numbers: counted
        (8, 0, phone("NO_CELL", new=True)),
        (9, 0, r_reg(cs=r_reject("MAC_FAILURE", new=True), ps=r_reject("MAC_FAILURE", new=True), tech="2G")),      # in both domains, on 2G
        (12, 0, phone("MAC_FAILURE", new=True)),                                               # new, 11 s after the first
        (13, 0, r_reg(ps=r_reject(None, "none"), state="limited service")),
        (14, 0, phone("MAC_FAILURE")),
        (15, 0, phone("AUTH_FAILURE")),                                                        # the modem's word for it, without the number
        (16, 0, r_reg(ps=r_reject(None, "none"), state="limited service")),
        (17, 0, phone("AUTH_FAILURE", cause="authentication failure")),                        # the word first …
        (18, 0, phone("MAC_FAILURE")),                                                         # … then the number
        (19, 0, phone("SYNCH_FAILURE")),                                                       # another number
        (20, 0, phone("FORB_PLMN", by="network", cause="forbidden PLMN")),                     # a word that does not mean this
    ], [
        ev(0, *L), no(1, " by the phone: #20 MAC failure"), no(3, " by the phone: #21 synch failure"), no(4, " by the phone: #23 security capabilities mismatch"),
        no(5, " by the phone: #24 security mode rejected"), no(6, " by the phone: #26 authentication unacceptable"),
        no(9, " by the phone: #20 MAC failure", "2G", "262-01", "", 0, dom="CS"), no(9, " by the phone: #20 MAC failure", "2G", "262-01", "", 0),
        no(12, " by the phone: #20 MAC failure"), no(14, " by the phone: #20 MAC failure"), no(17, ": authentication failure (ARI AUTH_FAILURE, limited service)", end=""),
        no(19, " by the phone: #21 synch failure"), no(20, ": forbidden PLMN (ARI FORB_PLMN, limited service)", end=""),
    ], {"reg_cause:MAC_FAILURE": 7, "reg_cause:NGKSI_ALREADY_IN_USE": 1, "reg_cause:NO_CELL": 1}

    yield "ARI: the phone turns the network down", [
        (0, 0, a_info(519, lte=lte)),
        (1, 0, a_reg(ok, (2, 15, 20))),                                                        # the word does not say it, the number does
        (2, 0, a_state((0,), (2, 20))),                                                        # told again in the reply to a question
        (3, 0, a_reg(ok, (2, 9, 21, 1))),                                                      # the same with the mark "the phone itself"
        (4, 0, a_state((0,), (2, 23))),
        (5, 0, a_reg(ok, (2, 15, 24))),
        (6, 0, a_state((2, 26), (0,))),                                                        # in the calls domain
        (7, 0, a_reg(ok, (2, 15, 71))),                                                        # an ordinary clash of key numbers: counted only
        (8, 0, a_reg((2, 15, 20), (2, 15, 20), rat=1)),                                        # in both domains, on 2G
        (12, 0, a_reg(ok, (2, 15, 20))),                                                       # new, more than 10 s after the first one
        (13, 0, a_state((0,), (0,))),                                                          # normal service: over
        (14, 0, a_state((0,), (2, 20))),
        (15, 0, a_reg(ok, (2, 15, 15))),                                                       # a cause that only a network gives
    ], [
        ev(0, *L), no(1, " by the phone: #20 MAC failure"), no(3, " by the phone: #21 synch failure"), no(4, " by the phone: #23 security capabilities mismatch"),
        no(5, " by the phone: #24 security mode rejected"), no(6, " by the phone: #26 authentication unacceptable", dom="CS"),
        no(8, " by the phone: #20 MAC failure", "2G", "262-01", "", 0, dom="CS"), no(8, " by the phone: #20 MAC failure", "2G", "262-01", "", 0),
        no(12, " by the phone: #20 MAC failure"), no(14, " by the phone: #20 MAC failure"), no(15, ": #15 no suitable cells in area"),
    ], {"reg_cause:MAC_FAILURE": 6, "reg_cause:SYNCH_FAILURE": 1, "reg_cause:UE_SECURITY_CAP_MISMATCH": 1, "reg_cause:SECURITY_MODE_REJECTED": 1, "reg_cause:NON_EPS_AUTH_UNACCEPTABLE": 1, "reg_cause:NGKSI_ALREADY_IN_USE": 1}

    rrc = ari(9, 808, [SIM, (2, struct.pack("<i", -5))])
    silent = a_sms(tpdu(4, 0x40))
    yield "ARI: what holds only for a while: the serving cell and the connection", [
        (0, 0, a_info(519, lte=lte)),
        (0, 0, CONNECTED),
        (300, 0, a_data(0)),
        (301, 0, a_data(0)),                                                                   # the cell and the connection were named too long ago
        (302, 0, CONNECTED),
        (303, 0, a_data(0)),                                                                   # a connection to a cell nobody has named
        (304, 0, a_data(1)),
        (305, 0, a_link(1, 0)),
        (306, 0, silent),                                                                      # told with the network that the cell was in
        (307, 0, rrc),
        (308, 0, a_reg(ok, (2, 10, 11))),                                                      # names the network at least
        (309, 0, rrc),                                                                         # by a cell of the network the phone is registered in, as far as anybody knows
        (310, 0, a_cur(262, 1, 12345678, 4711, 0, 0)),                                         # a cell without a technology, and no serving cell that would tell it
        (311, 0, silent),                                                                      # told with the network alone
        (320, 0, a_info(519, lte=lte)),
        (321, 0, a_cur(262, 1, 12345678, 4711, 0, 0)),
        (322, 0, a_data(0)),
        (322.2, 0, a_link(1, 1)),
        (322.4, 0, ari(9, 770, [SIM, (3, u32(0)), (5, u32(1))])),                              # does not say whether there is a connection
        (323, 0, OVER),
        (324, 0, a_data(0)),                                                                   # no connection any more
        (325, 0, silent),
        (326, 0, rrc),
        (330, 0, CONNECTED),
        (629, 0, a_info(519, lte=lte)),
        (630, 0, a_data(0)),
        (631, 0, a_data(0)),                                                                   # the cell is recent, the connection is not
        (632, 0, a_link(1, 0)),                                                                # says both itself
        (700, 0, a_info(519, lte=lte)),
        (695, 0, silent),                                                                      # out of order by a moment
        (680, 0, silent),                                                                      # … by more than that
    ], [
        ev(0, *L), ev(300, *L, type="cipher", cipher="EEA0"),
        ev(306, "?", "262-01", "", 0, type="silent_sms"), ev(307, "?", "262-01", "", 0, type="reject", reject="RRC connection reject (rrc cause 0xFFFFFFFB)"),
        no(308, N11, "4G", "262-01", "", 0), ev(309, "?", "262-01", "", 0, type="reject", reject="RRC connection reject (rrc cause 0xFFFFFFFB)"), ev(311, "?", "262-01", "", 0, type="silent_sms"),
        ev(320, *L), ev(321, *L), ev(322, *L, type="cipher", cipher="EEA0"), ev(322.2, *L, type="cipher", cipher="ENCIPHERED"), ev(325, *L, type="silent_sms"), ev(326, *L, type="reject", reject="RRC connection reject (rrc cause 0xFFFFFFFB)"),
        ev(629, *L), ev(630, *L, type="cipher", cipher="EEA0"), ev(632, *L, type="cipher", cipher="EEA0"), ev(680, "?", "262-01", "", 0, type="silent_sms"), ev(695, *L, type="silent_sms"), ev(700, *L),
    ], {"dropped:missing encryption without a cell": 2}

    nobody = 0xFFFFFFFF                                                                        # no SIM has such a number
    yield "ARI: the network named last", [
        (0, 1, of_sim(1, silent)),                                                             # nothing known: only counted
        (1, 0, a_reg(ok, ok)),
        (2, 0, silent),
        (10, 0, a_info(519, lte=(310, 260, 99, 222333, 1300, 77, 50))),                        # newer than the registration
        (400, 0, silent),                                                                      # the cell was named too long ago, its network counts
        (401, 0, rrc),
        (410, 0, a_reg(ok, ok, plmn=(1, 1))),
        (411, 0, silent),
        (420, 0, r_reg(plmn=(901, 70))),                                                       # refused there: the phone is not in that network
        (421, 0, silent),
        (430, 0, a_new(262, 1, 471, 9876543210, 8, 0, whole=False)),                           # 32 bits of a 5G id: no cell, but a network
        (431, 0, silent),
        (440, 0, a_info(519, nr=(1, 1, 471100, 1 << 40, 636000, 501, 90))),                    # an impossible cell in a network
        (441, 0, silent),
        *((500 + 5 * i, nobody, of_sim(nobody, a_reg(ok, (2, 10, 11), new=0))) for i in range(5)),      # one reject told five times: these packets share one state
        (600, 2, of_sim(2, a_reg(ok, ok))),
        (601, 2, of_sim(2, a_signal(60, 97, 3, a_on_lte(555009, 1300, 80, 50)))),              # a cell without its network: this one, as far as anybody knows
        (602, 2, of_sim(2, a_reg(ok, ok, plmn=(310, 260)))),
        (603, 2, of_sim(2, silent)),                                                           # now rather the newer one
    ], [
        ev(2, "?", "262-01", "", 0, type="silent_sms"), ev(10, "4G", "310-260", 99, 222333, 77, 1300, 10),
        ev(400, "?", "310-260", "", 0, type="silent_sms"), ev(401, "?", "310-260", "", 0, type="reject", reject="RRC connection reject (rrc cause 0xFFFFFFFB)"),
        ev(411, "?", "001-01", "", 0, type="silent_sms"), ev(421, "?", "001-01", "", 0, type="silent_sms"), ev(431, "?", "262-01", "", 0, type="silent_sms"), ev(441, "?", "001-01", "", 0, type="silent_sms"),
        no(500, N11, "4G", "262-01", "", 0),
        ev(601, "4G", "262-01", "", 555009, 80, 1300, 10, -81), ev(603, "4G", "310-260", "", 555009, 80, 1300, 10, -81, type="silent_sms"),
    ], {"dropped:silent SMS without a cell": 1}

    def told_again(new=0):
        return a_reg(ok, (2, 10, 12), new=new)
    def area(tac, cid):
        return a_info(519, lte=(262, 1, tac, cid, 1300, 77, 50))
    def at(sec, tac, cid):
        return ev(sec, "4G", "262-01", tac, cid, 77, 1300, 10)
    yield "ARI: how long a reject is remembered", [
        (0, 0, area(4711, 555001)),
        (1, 0, told_again()),
        *((60 * i, 0, x) for i in range(1, 61) for x in (area(4711, 555001 + i % 2), told_again())),      # an hour in one place, on two cells
        (7200, 0, told_again()),                                                               # an hour without a packet: remembered
        (10801, 0, told_again()),                                                              # a second more: nobody knows whether it was over
        (10900, 0, area(4711, 555001)),                                                        # nobody knew where that was: the area is no news
        (10901, 0, told_again()),
        (11000, 0, area(4712, 555003)),                                                        # another area
        (11001, 0, told_again()),
        (11002, 0, told_again()),
        *((11100 + 100 * i, 0, x) for i in range(8) for x in (area(4711 + i % 2, 555001 + 2 * (i % 2)), told_again())),      # to and fro between the two: told in both already
        (12000, 0, a_info(775, nr=(262, 1, 471100, 9876543210, 636000, 501, 90))),             # the area of another technology says nothing
        (12001, 0, told_again()),
        (12100, 0, area(4713, 555005)),
        (12101, 0, told_again()),
        (12105, 0, area(4714, 555007)),
        (12106, 0, told_again()),                                                              # a moment later, …
        (12112, 0, told_again()),                                                              # … so it is told now
        (12200, 0, a_reg(ok, ok)),
        (12201, 0, told_again()),                                                              # it was over: a new one, in an area that has seen one before
    ], [
        at(0, 4711, 555001), ev(1, "4G", "262-01", 4711, 555001, 77, 1300, 10, type="reject", reject="PS registration reject" + N12 + " (limited service)"),
        *(at(60 * i, 4711, 555001 + i % 2) for i in range(1, 61)),
        no(10801, N12, "4G", "262-01", "", 0),
        at(10900, 4711, 555001),
        at(11000, 4712, 555003), no(11001, N12, "4G", "262-01", 4712, 555003, 77, 1300, 10),
        *(at(11100 + 100 * i, 4711 + i % 2, 555001 + 2 * (i % 2)) for i in range(8)),
        ev(12000, "5G", "262-01", 471100, 9876543210, 501, 636000, 90),
        at(12100, 4713, 555005), no(12101, N12, "4G", "262-01", 4713, 555005, 77, 1300, 10),
        at(12105, 4714, 555007), no(12112, N12, "4G", "262-01", 4714, 555007, 77, 1300, 10),
        no(12201, N12, "4G", "262-01", 4714, 555007, 77, 1300, 10),
    ], {"event:reject": 6}

    X = 12345678
    yield "ARI: one cell id in several networks", [
        (0, 0, a_info(519, lte=lte)),
        (1, 0, a_new(1, 1, 77, X, 3, 103)),                                                    # a copy: what is known about the first one is not known about this one
        (2, 0, a_signal(60, 97, 3, a_on_lte(X, 1444, 240, 50))),                               # names no network: the one this SIM saw last. Its power is not that of the other one
        (3, 0, a_info(519, lte=lte)),
        (4, 0, a_lte16(1, 1, 77, X, 66700, 101, 100)),                                         # 16 bits of the channel, and nobody knows the rest for this network; the power was that of another physical id
        (5, 0, a_info(519, lte=lte)),
        (6, 1, of_sim(1, a_info(519, lte=(310, 260, 99, X, 1300, 77, 50)))),                   # the other SIM is on a third one
        (7, 0, a_signal(60, 97, 3, a_on_lte(X, 66700, 101, 100))),
        (8, 1, of_sim(1, a_signal(50, 97, 3, a_on_lte(X, 1300, 77, 50)))),
        (400, 0, a_signal(60, 97, 3, a_on_lte(X, 66700, 101, 100))),                           # also after a long time
        (401, 2, of_sim(2, a_reg(ok, ok, plmn=(262, 2)))),
        (402, 2, of_sim(2, a_signal(60, 97, 3, a_on_lte(X, 1300, 55, 50)))),                   # a SIM that never saw it: only a guess, and no area
        (410, 0, a_info(775, nr=(310, 260, 471100, 222333, 636000, 501, 90))),
        (411, 0, a_cur(262, 1, 222333, 4712, 3, 0)),                                           # a 5G id there says nothing about the 4G id here
        (412, 0, a_cur(310, 260, 222333, 471100, 3, 0)),
        (420, 0, a_info(775, nr=(262, 1, 471100, 9876543210, 636000, 501, 90))),
        (421, 0, a_new(310, 260, 88, 9876543210, 8, 0, whole=False)),                          # 32 bits of a 5G id, in another network
        (422, 0, a_new(262, 1, 471, 9876543210, 8, 0, whole=False)),
        (423, 0, a_info(519, lte=lte)),
        (424, 0, a_new(262, 1, 471, 9876543210, 8, 0, whole=False)),
        (425, 0, a_info(519, lte=lte)),
        (426, 0, a_new(310, 260, 88, 9876543210, 8, 0, whole=False)),
    ], [
        ev(0, *L), ev(1, "4G", "001-01", 77, X), ev(2, "4G", "001-01", 77, X, 240, 1444, 10, -81), ev(3, *L),
        ev(4, "4G", "001-01", 77, X, 101, 1164, 20), ev(5, *L), ev(6, "4G", "310-260", 99, X, 77, 1300, 10),
        ev(7, *L, -81), ev(8, "4G", "310-260", 99, X, 77, 1300, 10, -91), ev(400, *L, -81), ev(402, "4G", "262-02", "", X, 55, 1300, 10, -81),
        ev(410, "5G", "310-260", 471100, 222333, 501, 636000, 90), ev(411, "4G", "262-01", 4712, 222333), ev(412, "5G", "310-260", 471100, 222333),
        ev(420, "5G", "262-01", 471100, 9876543210, 501, 636000, 90), ev(422, "5G", "262-01", 471, 9876543210, 501, 636000, 90),
        ev(423, *L), ev(424, "5G", "262-01", 471, 9876543210), ev(425, *L),
    ], {"dropped:5G cell id cut to 32 bits": 2, "corrected:rat": 1}

    yield "ARI: a guess is not learned", [
        (0, 0, a_reg(ok, ok)),
        (1, 1, of_sim(1, a_reg(ok, ok, plmn=(262, 2)))),
        (2, 0, a_cur(0xFFFF, 0xFFFF, 555009, 4711, 3, 103)),                                   # a cell without a network: 262-01, where the SIM is registered
        (3, 1, of_sim(1, a_cur(0xFFFF, 0xFFFF, 555009, 4711, 3, 103))),                        # the other SIM knows no more about it
    ], [ev(2, "4G", "262-01", 4711, 555009), ev(3, "4G", "262-02", 4711, 555009)], {}

    yield "ARI: a row is put right once its cell has been named", [
        (1, 0, a_signal(53, 126, 8)),
        (2, 0, a_cur(262, 1, 12345680, 4711, 8, 0)),                                           # the new RAT with the old cell
        (3, 0, a_link(1, 0)),
        (4, 0, a_info(519, lte=(262, 1, 4711, 12345680, 1300, 102, 100))),                     # a 4G cell: the signal was not its own, and the missing cipher has another name
        (20, 0, a_info(519, lte=(262, 1, 4711, 12345690, 1300, 103, 100))),
        (21, 0, a_info(775, nr=(262, 1, 471100, 12345690, 636000, 501, 90))),                  # one id under two RATs
        (22, 0, a_cur(262, 1, 12345690, 0xFFFFFFFF, 2, 50, lac=301)),                          # … does not decide about a third
        (30, 0, a_info(519, lte=(262, 1, 4711, 12345680, 1300, 102, 100))),
        (31, 0, a_info(519, lte=(262, 1, 0, 12345680, 1300, 102, 100))),                       # without the area, which is known
    ], [
        ev(2, "4G", "262-01", 4711, 12345680), ev(3, "4G", "262-01", 4711, 12345680, type="cipher", cipher="EEA0"),
        ev(4, "4G", "262-01", 4711, 12345680, 102, 1300, 20), ev(20, "4G", "262-01", 4711, 12345690, 103, 1300, 20),
        ev(21, "5G", "262-01", 471100, 12345690, 501, 636000, 90), ev(22, "3G", "262-01", 301, 12345690),
        ev(30, "4G", "262-01", 4711, 12345680, 102, 1300, 20), ev(31, "4G", "262-01", 4711, 12345680, 102, 1300, 20),
    ], {"corrected:rat": 2}

    yield "ARI: a row that waits takes the first network and area told for its cell", [
        (0, 0, a_signal(60, 97, 3, a_on_lte(X, 66700, 101, 100))),
        (1, 0, a_info(519, lte=lte)),
        (5, 0, a_info(519, lte=(1, 1, 77, X, 1444, 240, 100))),                                # a copy of the id
        (20, 0, a_signal(60, 97, 3, a_on_lte(555001, 1300, 77, 50))),
        (21, 0, a_info(519, lte=(262, 1, 4711, 555001, 1300, 77, 50))),
        (22, 0, a_info(519, lte=(262, 1, 99, 555001, 1300, 77, 50))),                          # the same id in another area
        (23, 0, a_info(519, lte=(262, 1, 0, 555001, 1300, 77, 50))),                           # no area: the last one
    ], [
        ev(0, *L, -81), ev(1, *L, -81), ev(5, "4G", "001-01", 77, X, 240, 1444, 20), *(ev(s, "4G", "262-01", a, 555001, 77, 1300, 10, -81) for s, a in ((20, 4711), (21, 4711), (22, 99), (23, 99))),
    ], {}

    yield "ARI: a reject while the network of the serving cell is not known", [
        (0, 0, a_signal(60, 97, 3, a_on_lte(555001, 1300, 77, 50))),
        (1, 0, a_reg((2, 3), (2, 10, 11), plmn=(1, 1))),
        (2, 0, a_reg((2, 3), (2, 10, 12))),
        (3, 0, a_info(519, lte=(262, 1, 4711, 555001, 1300, 77, 50))),                         # so the first reject did not come from this cell
    ], [
        ev(0, "4G", "262-01", 4711, 555001, 77, 1300, 10, -81), no(1, N11, "4G", "001-01", "", 0), no(2, N12, "4G", "262-01", 4711, 555001, 77, 1300, 10, -81),
        ev(3, "4G", "262-01", 4711, 555001, 77, 1300, 10, -81),
    ], {"corrected:plmn": 1}

    yield "ARI: which signal belongs to which row", [
        (0, 0, a_signal(60, 97, 3)),
        (10, 0, a_info(519, lte=lte)),
        (10.1, 0, a_info(519, lte=lte)),                                                       # too old
        (20, 0, a_signal(50, 97, 3)),
        (19, 0, a_info(519, lte=lte)),                                                         # measured after this packet
        (30, 0, a_signal(60, 97, 3, a_on_lte(555002, 1300, 78, 50))),                          # names its cell: that is the serving one now
        (31, 0, a_info(519, lte=(262, 1, 4711, 555002, 1300, 78, 50))),
        (32, 0, silent),
        (33, 0, a_signal(60, 97, 3)),
        (34, 0, a_reg(ok, (2, 10, 11), plmn=(1, 1))),                                          # by a cell that nobody named: the power is not that one's
        (40, 1, of_sim(1, a_signal(50, 97, 3))),
        (41, 1, of_sim(1, ari(9, 772, [SIM, (2, u8(20)), (4, u32(31))]))),                     # newer, but nobody knows for which technology
        (42, 1, of_sim(1, a_info(519, lte=lte))),
        (50, 16, of_sim(16, a_signal(50, 97, 3))),                                             # no SIM has this number: all such packets share one state
        (51, 16, of_sim(16, a_info(519, lte=lte))),
        (60, 15, of_sim(15, a_signal(50, 97, 3))),
        (61, 15, of_sim(15, a_info(519, lte=lte))),
        (70, 0, a_info(519, lte=(262, 1, 4711, 555003, 1300, 79, 50)), "req"),                 # a question of the phone states nothing
    ], [
        ev(10, *L, -81), ev(10.1, *L), ev(19, *L), ev(30, "4G", "262-01", 4711, 555002, 78, 1300, 10, -81), ev(31, "4G", "262-01", 4711, 555002, 78, 1300, 10, -81),
        ev(32, "4G", "262-01", 4711, 555002, 78, 1300, 10, -81, type="silent_sms"), no(34, N11, "4G", "001-01", "", 0), ev(42, *L), ev(51, *L, -91), ev(61, *L, -91),
    ], {}

    yield "ARI 2G and 3G (layouts from the definitions, never seen in a capture)", [
        (0, 0, a_info(519, gsm=(262, 1, 303, 4321, 975))),
        (1, 0, a_signal(20, 31, 1)),
        (2, 0, a_info(519, umts=(1, 1, 301, 7654321, 10588, 44))),
        (3, 0, a_signal(20, 31, 2)),
        (4, 0, a_cur(1, 1, 7654321, 0xFFFFFFFF, 2, 50, lac=301)),
        (5, 0, a_signal(20, 31, 1)),                                                           # a GSM value while the phone is on UMTS
        (6, 0, ari(9, 770, [SIM, (2, u32(1)), (3, u32(0)), (5, u32(1))])),
        (400, 0, a_signal(20, 31, 2)),                                                         # the cell was named too long ago
    ], [
        ev(0, "2G", "262-01", 303, 4321, "", 975),
        ev(1, "2G", "262-01", 303, 4321, "", 975, "", -73),
        ev(2, "3G", "001-01", 301, 7654321, 44, 10588),
        ev(3, "3G", "001-01", 301, 7654321, 44, 10588, "", -73),
        ev(4, "3G", "001-01", 301, 7654321, 44, 10588, "", -73),
        ev(6, "3G", "001-01", 301, 7654321, 44, 10588, type="cipher", cipher="UEA0"),
    ], {}

    yield "ARI identities: guessed network, MNC 00, impossible values", [
        (0, 0, a_reg(ok, ok, plmn=(262, 1))),
        (1, 0, a_signal(50, 97, 3, a_on_lte(555001, 1300, 77, 50))),                           # the cell is not named yet: the registered network is a guess
        (2, 0, a_signal(50, 97, 3, a_on_lte(555002, 1300, 78, 50))),
        (2, 0, a_signal(50, 97, 3)),                                                           # names no cell: counts for whichever is named next
        (3, 0, a_info(519, lte=(262, 2, 5000, 555001, 1300, 77, 50))),                         # it belongs to another one
        (4, 0, a_info(519, lte=(460, 0, 5001, 555003, 1300, 79, 50))),
        (5, 0, a_info(519, lte=(262, 1, 5001, 1 << 28, 1300, 79, 50))),
        (6, 0, a_info(519, lte=(262, 1000, 5001, 555004, 1300, 79, 50))),
        (7, 0, a_cur(262, 1, 1 << 40, 5001, 8, 78)),
        (8, 0, a_info(519, lte=(262, 1, 5001, 555005, 1300, 80, 50), sim=3524731760)),         # no SIM number
    ], [
        ev(1, "4G", "262-02", 5000, 555001, 77, 1300, 10, -91),
        ev(2, "4G", "262-01", "", 555002, 78, 1300, 10, -91),
        ev(3, "4G", "262-02", 5000, 555001, 77, 1300, 10, -91),
        ev(4, "4G", "460-00", 5001, 555003, 79, 1300, 10, -91),
        ev(8, "4G", "262-01", 5001, 555005, 80, 1300, 10),
    ], {"corrected:plmn": 1, "dropped:cell location without a usable cell": 2}

    lte_nb, nr_nb = [(1300, 7, 40), (1475, 8, 30)], [(636000, 501, 60), (640000, 9, 50)]
    yield "ARI neighbour lists: several struct versions of one list count once", [
        (0, 0, a_info(519, lte=lte, lte_near=lte_nb, nr_near=nr_nb[1:], every=True)),
        (1, 0, a_info(775, nr=nr, nr_near=nr_nb, every=True)),                                 # its list repeats the serving cell
        (2, 0, a_info(775, lte=lte, lte_near=lte_nb, old=True)),                               # an older baseband
        (3, 0, a_info(519, lte=lte)),
        (4, 0, a_info(519, lte=lte, lte_near=lte_nb, counts={"lte": 1})),                      # what stands behind the counted entries is left over from before
        (5, 0, a_info(519, lte=lte, lte_near=lte_nb, counts={"lte": 5000})),
    ], [
        ev(0, "4G", "262-01", 4711, 12345678, 101, 66700, 20, nb=3),
        ev(1, "5G", "262-01", 471100, 9876543210, 501, 636000, 90, nb=1),
        ev(2, "4G", "262-01", 4711, 12345678, 101, 66700, 20, nb=2),
        ev(3, "4G", "262-01", 4711, 12345678, 101, 66700, 20),
        ev(4, "4G", "262-01", 4711, 12345678, 101, 66700, 20, nb=1),
        ev(5, "4G", "262-01", 4711, 12345678, 101, 66700, 20, nb=2),
    ], {}

    cut = a_info(519, lte=lte, lte_near=lte_nb, every=True)
    later = ari(9, 519, [(1, u32(0)), (3, bytes(8)), (15, u32(1)), (24, u32(2)), (57, a_lte(52, *lte)), (58, a_near(24, True, lte_nb, 4)), (63, bytes(40))])
    yield "ARI neighbour lists: a cut packet, and channels in 16 bits", [
        (0, 0, cut),
        (1, 0, cut[:-80]),                                                                     # the log has cut the list: how many there are is not known
        (2, 0, later),
        (3, 0, later[:-10]),                                                                   # cut behind the list: the record does not say so, so this is not known either
        (4, 0, a_lte16(262, 1, 4711, 12345699, 66700, 101, 100, near=[(66700, 101, 40), (66700, 102, 40), (2050, 101, 30)])),      # the first one is the serving cell, whose channel came with 16 bits
        (5, 0, a_info(519, lte=lte)),
        (6, 0, a_lte16(*lte)),                                                                 # 16 bits, but the rest is known
        (7, 0, a_lte16(262, 1, 4711, 12345678, 1300, 101, 100)),                               # another channel
        (8, 0, a_info(519, lte=lte, lte_near=[(1164, 101, 40), (66700, 101, 40)])),            # two whole channel numbers: another cell, and the serving one
    ], [
        ev(0, *L, nb=2), ev(1, *L), ev(2, *L, nb=2), ev(3, *L), ev(4, "4G", "262-01", 4711, 12345699, 101, 1164, 20, nb=2),
        ev(5, *L), ev(6, *L), ev(7, "4G", "262-01", 4711, 12345678, 101, 1300, 20), ev(8, *L, nb=1),
    ], {"truncated": 2}

    waiting = [(1, 0, a_signal(60, 97, 3, a_on_lte(555011, 1300, 81, 50))), (2, 0, a_signal(60, 97, 3, a_on_lte(555012, 1300, 82, 50))), (3, 0, a_signal(60, 97, 3, a_on_lte(555013, 1300, 83, 50)))]

    def named(sec, cid, pci, rssi="", area="", **k):
        return ev(sec, "4G", "262-01", area, cid, pci, 1300, 10, rssi, **k)
    # The last item: the rows as they come out live, each with the number of packets seen until then
    yield "live: a cell row waits 120 s for its area, an alert does not wait", [
        (0, 0, a_reg(ok, ok)), waiting[0], (2, 0, silent), (30, 0, CONNECTED), (120.9, 0, CONNECTED), (121, 0, CONNECTED), (122, 0, waiting[1][2]),
        (123, 0, a_info(519, lte=(262, 1, 4711, 555012, 1300, 82, 50))), (124, 0, waiting[2][2]),
    ], [
        named(1, 555011, 81, -81), named(2, 555011, 81, -81, type="silent_sms"), named(122, 555012, 82, -81, 4711), named(123, 555012, 82, -81, 4711), named(124, 555013, 83, -81),
    ], {}, {"keep": 2000, "rows": [
        [3, named(2, 555011, 81, -81, type="silent_sms")], [6, named(1, 555011, 81, -81)], [8, named(122, 555012, 82, -81, 4711)], [8, named(123, 555012, 82, -81, 4711)], [9, named(124, 555013, 83, -81)]]}
    yield "live: more rows wait than there is room for", waiting + [
        (5, 0, a_info(519, lte=(262, 1, 4711, 555011, 1300, 81, 50))), (6, 0, a_info(519, lte=(262, 1, 4711, 555012, 1300, 82, 50))), (7, 0, a_info(519, lte=(262, 1, 4711, 555013, 1300, 83, 50))),
    ], [
        named(1, 555011, 81, -81, 4711), named(2, 555012, 82, -81, 4711), named(3, 555013, 83, -81, 4711), named(5, 555011, 81, "", 4711), named(6, 555012, 82, "", 4711), named(7, 555013, 83, -81, 4711),
    ], {}, {"keep": 2, "rows": [                                                              # the oldest one is given up
        [4, named(5, 555011, 81, "", 4711)], [5, named(2, 555012, 82, -81, 4711)], [5, named(6, 555012, 82, "", 4711)], [6, named(3, 555013, 83, -81, 4711)], [6, named(7, 555013, 83, -81, 4711)]]}

    yield "ARI replies that failed, and what an idle phone says about encryption", [
        (0, 0, a_info(519, lte=lte)),
        (1, 0, a_info(519, sim=1, result=1)),                                                  # the usual answer about a SIM without service
        (2, 0, a_data(1)),                                                                     # no connection: no statement about the cell
        (3, 0, a_data(0)),
        (4, 0, CONNECTED),
        (5, 0, a_data(0, result=5)),
        (6, 0, a_data(0)),
        (7, 0, ari(9, 770, [SIM, (2, u32(0)), (3, u32(0)), (5, u32(2))])),                     # the normal end of a connection
    ], [
        ev(0, "4G", "262-01", 4711, 12345678, 101, 66700, 20),
        ev(6, "4G", "262-01", 4711, 12345678, 101, 66700, 20, type="cipher", cipher="EEA0"),
    ], {"ari:failed replies": 2}


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    nas, wms = Service(sys.argv[1] + "/qmi-service-nas.json", 3), Service(sys.argv[1] + "/qmi-service-wms.json", 5)
    out = []
    for name, packets, events, stats, *live in cases(nas, wms):
        out.append({"name": name, "stats": stats, "events": events, **({"live": live[0]} if live else {}),
                    "packets": [[T0 + round(s * 1000), sim, raw if isinstance(raw, dict) else base64.b64encode(raw).decode()] + (["ARI", *word] if word else []) for s, sim, raw, *word in packets]})
    print('{"about":"Made by scripts/make-decoder-vectors.py. Made-up identities. packets: [ms, SIM, base64 or a record as a reader gives it, category and direction in the log if not an indication]; events: [ms, tech, mcc, mnc, area, cell, pci, arfcn, bandwidth, rssi, neighbours, type, cipher, reject]; live: the rows one by one, [packets seen until then, event], with room for keep waiting rows","cases":[')
    print(",\n".join("{" + ",\n ".join(f"{json.dumps(k)}:" + (json.dumps(c[k], separators=(",", ":")) if k in ("name", "stats", "live") else "[\n  " + ",\n  ".join(json.dumps(x, separators=(",", ":")) for x in c[k]) + "]")
                                        for k in ("name", "stats", "packets", "events", "live") if k in c) + "}" for c in out))
    print("]}")


if __name__ == "__main__":
    main()
