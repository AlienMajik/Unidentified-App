#!/usr/bin/env python3
"""ari2cells.py — decode the baseband packets (ARI, QMI) of an iPhone sysdiagnose into cells.csv for Unidentified.

Input : the CSV written by mandiant/macos-UnifiedLogs `unifiedlog_iterator --format csv` (full or pre-filtered;
        columns Timestamp, Subsystem, Category, Process, Message are used), or a CSV with the same columns whose
        Timestamp counts nanoseconds (CellGuard's export looks like that).
Output: cells.csv with the columns Unidentified auto-detects:
        timestamp,tech,mcc,mnc,tac,cell,pci,earfcn,bandwidth,rsrp,neighbors,event,cipher,reject

With Apple's "Baseband for iOS" debug profile installed, CommCenter logs every packet exchanged with an Apple/Intel
baseband under categories `ARI.<group>_<name>` (subsystem com.apple.telephony.bb) as
    `... ind: Bin=[<bytes>]`   (also `req:` / `rsp:`), the bytes as base64 or as hex pairs, with or without quotes.
Without the profile the payload is `Bin=[<private>]` and nothing can be decoded. An iPhone with a Qualcomm modem logs
QMI packets the same way under the categories `qmux`, `qmux1`, …; that part is untested on a real capture.

The file has two layers. The packet readers, the blocks between "BEGIN packet reader" and "END packet reader", turn the
bytes of one packet into a record that says what the packet means; each block names its sources. Everything else is this
project's own: it sees only those records, keeps the state of each SIM and makes the rows. www/index.html has the same
two layers in JavaScript, and scripts/decoder-parity.js compares the two. How the readers were made, and from what:
docs/decoder-provenance.md. This file is GPL-3.0 like the rest of the repository, see NOTICE.

Usage:
    scripts/ari2cells.py logs.csv -o cells.csv [--filtered sysdiagnose.commcenter.csv] [--samples 30] [--dump packets.txt]
    scripts/ari2cells.py --selftest

The input is streamed (it can be many GB); only the packets and the decoded rows are kept in memory. The packets
are decoded in time order, each log entry once: the CSV is in the order of the log files (hours apart between files),
the same entry can be stored in two of them, and the decoder keeps state (serving cell, signal, connection).
"""
import argparse
import base64
import copy
import csv
import datetime as dt
import json
import os
import re
import struct
import sys
from collections import defaultdict

csv.field_size_limit(1 << 30)


# BEGIN packet reader: ARI
def _ari_packet_reader():
    # Packets of Apple and Intel modems, side by side with the JavaScript reader. Written from the sheet docs/decoder-facts-ari.md and its sources:
    # - aristoteles, MIT licence, Copyright (c) 2021 Tobias Kröll, commit 25cb9bb5c35993ed0c74248b96f0065d5479f447: messages and parts. dylib:N = line N of types/structure/libari_dylib.lua,
    #   enum:N = types/asstring/ari_tlv_as_string_data.lua, codec/X = parsers/codec/X.lua
    # - 3GPP documents (TS ...): limits, power scales, short messages, reject causes
    # - measurements and notes of this project on its own iPhone (4G, 5G)
    # [M] measured, [P] in public examples only, [D] documented only.

    # Little-endian number. val(): only one bits = not available, in 8 bytes also 00000000FFFFFFFF [M]
    def le(d, at, size):
        return int.from_bytes(d[at:at + size], 'little')

    def val(d, at, size):
        v = le(d, at, size)
        return None if v == 256 ** size - 1 or size == 8 and v == 0xFFFFFFFF else v

    def up_to(v, top):
        return v if v is not None and v <= top else None

    def flag(v):
        return True if v == 1 else False if v == 0 else None

    # Head of 12 bytes, then parts with 4 bytes of head each: ari.lua:280-420, 85-165 [M].
    # -> error text or None, group, message, cut, list of (number, data)
    def open_packet(b):
        n, parts = len(b) if b else 0, []
        if n < 12:
            return 'shorter than a packet head', 0, 0, False, parts
        if le(b, 0, 4) != 0xAB7EC0DE:
            return 'no ARI packet', 0, 0, False, parts
        end = 12 + (b[6] >> 1) + (b[7] << 7)
        if n > end:
            return 'longer than its head says', 0, 0, False, parts
        at = 12
        while at < end:
            following = end + 1 if end - at < 4 else n + 1 if n - at < 4 else at + 4 + (b[at + 2] >> 2) + (b[at + 3] << 6)
            if following > end:
                return 'part beyond the end', 0, 0, False, parts
            if following > n:
                break  # cut here
            parts.append(((b[at] >> 1) + ((b[at + 1] & 31) << 7), b[at + 4:following]))
            at = following
        return None, (b[4] >> 3) + ((b[5] & 1) << 5), (b[8] >> 6) + (b[9] << 2), n < end, parts

    def part(p, number, size):
        d = p.get(number)
        return d if d is not None and len(d) == size else None

    def num(p, number, size=4):
        d = part(p, number, size)
        return None if d is None else val(d, 0, size)

    # Technology, enum:1927. 3 and 8 [M], 1 and 2 [P], others [D]; 0 = none [M]; 6 and 7 are mixed forms
    RAT = {1: '2G', 2: '3G', 3: '4G', 4: 'cdma1x', 5: 'evdo', 8: '5G'}

    def tech_of(n):
        return RAT.get(n, 'other') if n else None

    # Highest cell id, area code (0 and the two highest are reserved), channel, physical id. TS 23.003 4.1, 4.3.1, 19.4.2.3, 19.6,
    # 19.6A, 28.6; TS 38.104 table 5.4.2.1-1; TS 36.355 maxEARFCN2; TS 36.211, 38.211, 25.213; 3G id [P]
    LIMITS = {
        '5G': (2 ** 36 - 1, 0xFFFFFD, 3279165, 1007),
        '4G': (2 ** 28 - 1, 0xFFFD, 262143, 503),
        '3G': (2 ** 28 - 1, 0xFFFD, 0xFFFE, 511),
        '2G': (0xFFFF, 0xFFFD, 0xFFFE, 0)}
    # Width in MHz: 4G from resource blocks, TS 36.101 table 5.6-1 [M]; 5G as it is, TS 38.104 tables 5.3.5-1, 5.3.5-2 [M]
    BLOCKS = {6: 1.4, 15: 3, 25: 5, 50: 10, 75: 15, 100: 20}
    MHZ = (5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 60, 70, 80, 90, 100, 200, 400)

    def network(mcc, mnc):
        return (None, None) if up_to(mcc, 999) is None or up_to(mnc, 999) is None else (mcc, mnc)

    # Raw values -> cell; None if nothing is known about it
    def new_cell(tech, v):
        known, old = tech in LIMITS, tech in ('2G', '3G')
        cell_max, area_max, channel_max, pci_max = LIMITS[tech if known else '5G']
        mcc, mnc = network(v.get('mcc'), v.get('mnc'))
        cell, channel = up_to(v.get('cell'), cell_max), up_to(v.get('channel'), channel_max)
        tac = None if old else up_to(v.get('tac'), area_max) or None
        lac = up_to(v.get('lac'), 0xFFFD) or None if old or not known else None
        pci = None if tech == '2G' else up_to(v.get('pci'), pci_max)
        width = v.get('width')
        mhz = BLOCKS.get(width) if tech == '4G' else width if tech == '5G' and width in MHZ else None
        if all(x is None for x in (mcc, tac, lac, cell, channel, pci, mhz)):
            return None
        return {'tech': tech, 'mcc': mcc, 'mnc': mnc, 'tac': tac, 'lac': lac, 'cell': cell, 'cellPart': cell is not None and bool(v.get('cellPart')),
                'channel': channel, 'channelPart': channel is not None and bool(v.get('channelPart')), 'pci': pci, 'bandwidthMHz': mhz, 'dbm': None}

    # Where a field stands in an entry: (byte, size) or 0. 4G channels of 16 bits are only the lower part
    LAYOUT = {  #    mcc     mnc     area     cell     channel  pci      width, strength index
        'nr':      ((4, 2), (6, 2), (12, 4), (16, 8), (24, 4), (28, 4), (40, 4)),  # codec/IBINrCellInfoT, _V2 [M]
        'lte':     ((2, 2), (4, 2), (8, 4), (12, 4), (16, 4), (20, 4), (32, 1)),   # codec/IBILteCellInfoR15, _V2 [M], V1T [P]
        'lteOld':  ((2, 2), (4, 2), (8, 4), (12, 4), (16, 2), (18, 2), (28, 1)),   # codec/IBILteCellInfoT [M]
        'umts':    ((2, 2), (4, 2), (8, 2), (12, 4), (16, 2), (18, 2), 0),         # codec/IBIUmtsCellInfoT [P], IBITdsCellInfoT [D]
        'gsm':     ((2, 2), (4, 2), (8, 2), (10, 2), (12, 2), 0, 0),               # codec/IBIGsmCellInfoT [P]
        'near4':   (0, 0, 0, 0, (0, 4), (4, 2), 0, 6),                             # neighbours: 5G, 4G [M]
        'near2':   (0, 0, 0, 0, (0, 2), (2, 2), 0, 4),                             # 4G oldest [M], 3G [P]
        'nearGsm': (0, 0, 0, 0, (0, 2), 0, 0, 2),                                  # [P]
        'nearTds': (0, 0, 0, 0, 0, 0, 0),                                          # TD-SCDMA: layout unknown
        'signal4': (0, 0, 0, (32, 4), (36, 4), (40, 2), (42, 1)),                  # 9/772 parts 8 [P], 9 [M]
        'signal5': (0, 0, 0, (60, 8), (52, 4), (56, 2), 0)}                        # 9/772 part 9 [M]

    def read_cell(tech, layout, d):
        fields = LAYOUT[layout]
        mcc, mnc, area, cell, channel, pci, width = [val(d, *f) if f else None for f in fields[:7]]
        if layout.startswith('signal'):
            cell = cell or None  # id 0: not known [M]
        return new_cell(tech, {'mcc': mcc, 'mnc': mnc, 'tac': area, 'lac': area, 'cell': cell, 'channel': channel,
                               'channelPart': tech == '4G' and fields[4][1] == 2, 'pci': pci, 'width': width})

    # Newest form first; of each list the first form that is not empty counts (all agree [M]). [M] if not marked. Bytes per entry, then
    # (part with the count, part with the entries) in 9/519, 9/775, 9/521, 9/776: dylib:13804, 15123, 14292, 15507
    SERVING = (
        ('5G', 'nr', 84, (53, 62), (45, 54)),  # room for two entries, the second always empty
        ('5G', 'nr', 68, (53, 61), (45, 53)),
        ('5G', 'nr', 60, (53, 59), (45, 51)),
        ('5G', 'nr', 52, (53, 54), (45, 46)),
        ('4G', 'lte', 52, (15, 57), (13, 49)),
        ('4G', 'lte', 36, (15, 52), (13, 44)),
        ('4G', 'lte', 36, (15, 50), (13, 42), (10, 28), (8, 26)),  # [P]
        ('4G', 'lteOld', 32, (15, 16), (13, 14), (10, 11), (8, 9)),
        ('3G', 'umts', 28, (9, 10), (7, 8), (6, 7), (4, 5)),  # [P]
        ('3G', 'umts', 28, (27, 28), (25, 26), (18, 19), (16, 17)),  # TD-SCDMA [D]
        ('2G', 'gsm', 24, (12, 13), (10, 11), (8, 9), (6, 7)))  # [P]
    NEIGHBOURS = (
        ('5G', 'near4', 32, (55, 60), (47, 52)),
        ('5G', 'near4', 24, (55, 56), (47, 48)),
        ('4G', 'near4', 24, (24, 58), (22, 50), (16, 30), (14, 28)),
        ('4G', 'near4', 12, (24, 51), (22, 43), (16, 29), (14, 27)),
        ('4G', 'near2', 8, (24, 25), (22, 23), (16, 17), (14, 15)),
        ('3G', 'near2', 8, (18, 19), (16, 17), (12, 13), (10, 11)),  # [P]
        ('TDS', 'nearTds', 8, (30, 31), (28, 29), (20, 21), (18, 19)),  # [D]
        ('2G', 'nearGsm', 4, (21, 22), (19, 20), (14, 15), (12, 13)))  # [P]

    # Entries that are not all zero, as many as are counted and there
    def entries(p, ids, size, many):
        count_id, data_id = ids or (None, None)
        d, count = p.get(data_id), num(p, count_id)
        if d is None or len(d) < size or (len(d) % size if many else len(d) != size):
            return []
        n = len(d) // size if count is None else min(count, len(d) // size)
        return [e for e in (d[i * size:i * size + size] for i in range(n)) if any(e)]

    # Strength or quality of a neighbour there? Highest index of each, 0 = not measured [M]; 3G: level -5 to 91 [P]. TD-SCDMA: not only ones
    TOP = {'5G': (126, 127), '4G': (97, 34), '3G': (91,), '2G': (63,)}

    def measured(tech, layout, e):
        if layout == 'nearTds':
            return any(x < 255 for x in e)
        found = [(top, le(e, LAYOUT[layout][7] + 2 * i, 2)) for i, top in enumerate(TOP[tech])]
        return any(0 < x <= top or tech == '3G' and 65530 < x < 65535 for top, x in found)

    def cells(p, column):
        found, neighbours, done = [], [], set()
        for tech, layout, size, *ids in SERVING:
            if tech in done:
                continue
            e = entries(p, ids[column] if column < len(ids) else None, size, tech == '5G')
            c = read_cell(tech, layout, e[0]) if e else None
            if c:
                found.append(c)
                done.add(tech)
        for name, layout, size, *ids in NEIGHBOURS:
            if 'near' + name in done:
                continue
            tech = '3G' if name == 'TDS' else name
            for e in entries(p, ids[column] if column < len(ids) else None, size, True):
                c = read_cell(tech, layout, e)
                if not c and not measured(tech, layout, e):
                    continue
                c = c or {'channel': None, 'channelPart': False, 'pci': None}
                neighbours.append({'tech': tech, 'channel': c['channel'], 'channelPart': c['channelPart'], 'pci': c['pci']})
                done.add('near' + name)
        return {'kind': 'cells', 'cells': found, 'neighbours': neighbours} if found or neighbours else None

    # Technology beside the id. Kind of area (enum:1304) and band decide if they agree (1 and 100+band: 4G, 2 and 284+band: 5G),
    # then an id of more than 28 bits (5G), then the technology field: it can already name the other cell [M]
    def place(kind, v):
        number, band = v['low'] if v['whole'] is None else v['whole'], v['band'] or 0
        tech = ('4G' if v['area'] == 1 and 100 < band < 284 else '5G' if v['area'] == 2 and band > 284 else
                '5G' if (v['rat'] or 0) < 4 and 2 ** 28 <= (number or 0) < 2 ** 36 else tech_of(v['rat']))
        tac = up_to(v['tac_whole'], LIMITS[tech if tech in LIMITS else '5G'][1]) or up_to(v['tac'], 0xFFFD)
        cell = new_cell(tech, {'mcc': v['mcc'], 'mnc': v['mnc'], 'tac': tac, 'lac': v['lac'], 'cell': number,
                               'cellPart': v['whole'] is None and tech not in ('4G', '3G', '2G')})
        return cell and {'kind': kind, 'cell': cell}

    def cell_update(p):
        d = part(p, 2, 8)
        return place('cellUpdate', {'mcc': d and val(d, 0, 2), 'mnc': d and val(d, 2, 2), 'low': num(p, 3), 'lac': num(p, 4, 2), 'rat': num(p, 13),
                                    'band': num(p, 14), 'tac': num(p, 16, 2), 'area': num(p, 17), 'whole': num(p, 23, 8), 'tac_whole': num(p, 24)})

    def current_cell(p):  # inside of part 4 [M], in no source
        d = part(p, 4, 68)

        def f(at, size):
            return d and val(d, at, size)
        return place('currentCell', {'mcc': f(0, 2), 'mnc': f(2, 2), 'low': f(8, 4), 'lac': f(12, 2), 'rat': f(48, 4),
                                     'band': f(52, 4), 'tac': f(60, 2), 'area': f(64, 4), 'whole': num(p, 18, 8), 'tac_whole': num(p, 19)})

    # Power index -> dBm (lower edge of the step): index from, to, technology, factor, offset. TS 27.007: 0 is open below, no value
    SCALES = (
        (1, 126, '5G', 1, -157),  # TS 27.007 8.69 ss_rsrp [M]
        (1, 97, '4G', 1, -141),  # TS 27.007 8.69 rsrp [M]
        (1, 96, '3G', 1, -121),  # TS 27.007 8.69 rscp [D]
        (0, 91, '3G', 1, -116),  # TS 25.133 9.1.1.3, -5 to 91 [D]
        (1, 63, '2G', 1, -111),  # TS 27.007 8.69 rxlev [P]
        (1, 31, None, 2, -113))  # TS 27.007 8.5 rssi, any technology [D]

    def signal(p):
        rat, index, highest, power, nine = num(p, 6), num(p, 2, 1), num(p, 4), {}, p.get(9)
        tech = tech_of(rat)
        for t in LIMITS if rat is None else (tech,):
            for low, top, only, factor, offset in SCALES:
                if top == highest and (only or t) == t and t in LIMITS and index is not None and low <= index <= top:
                    power[t] = factor * index + offset
        d = nine if nine is not None and len(nine) >= 72 else part(p, 8, 52) if tech == '4G' else None
        layout = {'4G': 'signal4', '5G': 'signal5'}.get(tech)
        c = read_cell(tech, layout, d) if d and layout else None
        if c:
            c['dbm'] = power.get(tech)
        return {'kind': 'signal', 'tech': tech, 'power': power, 'cells': [c] if c else []} if tech or power else None

    # Registration status, enum:1715: words, registered? 0, 3, 6 [M], others [D]
    STATES = {
        0: ('normal service', True), 1: ('failure', False), 2: ('limited service', False), 3: ('no service', False), 4: ('not registered', False),
        5: ('service disabled', False), 6: ('detached', False), 7: ('emergency calls only', False), 8: ('limited emergency service', False),
        9: ('registered for SMS only', True), 10: ('registration in progress', None)}
    # Reject cause, enum:1689: name, words, who refused if "internal" is 0, who if it is missing. 4, 17 [M], 10 [P], others judged by name [D].
    # 9, 10: a network's own refusal puts it on these lists, TS 24.008 4.4.4.7. 15: no source says that a network gave it
    N, P = 'network', 'phone'
    CAUSES = {
        0: ('NOT_REGISTERED', 'not registered', None, None),
        1: ('INVALID_SIM', 'invalid SIM', N, None),
        2: ('N_REG_REQ', 'unclear cause', None, None),
        3: ('NO_CELL', 'no cell found', P, P),
        4: ('NO_CARRIER', 'no carrier found', P, P),
        5: ('PLMN_SEARCH', 'searching for networks', P, P),
        6: ('PLMN_SEARCH_ENDED', 'network search ended', P, P),
        7: ('AUTH_FAILURE', 'authentication failure', N, None),
        8: ('POWER_DOWN', 'switched off', P, P),
        9: ('FORB_PLMN', 'forbidden PLMN', N, N),
        10: ('FORB_LAI', 'forbidden location area', N, N),
        11: ('DETACHED', 'detached from the network', None, None),
        12: ('DISABLED', 'service disabled', P, P),
        13: ('INVALID_PARAMETER', 'invalid parameter', P, P),
        14: ('REJ_BY_NETWORK', 'rejected by the network', N, N),
        15: ('INTERNAL_FAILURE', 'internal failure', P, P),
        16: ('ATTACH_TEMP_BARRED', 'attach temporarily barred', N, None),
        17: (None, None, 'none', 'none'),  # NO_CAUSE
        18: ('ATTACH_NOT_ALLOWED', 'attach not allowed', N, None),
        19: ('REGISTRATION_IN_PROGRESS', 'registration in progress', P, P),
        20: ('USER_ABORT', 'aborted by the user', P, P),
        21: ('DUAL_SIM_CONFLICT', 'conflict between two SIMs', P, P),
        22: ('NO_CARRIER_DUAL_SIM_CONFLICT', 'no carrier, two SIMs conflict', P, P),
        23: ('CSG_UNAUTHORIZED', 'not allowed in closed cell', N, None)}

    # 3GPP causes that only the phone gives decide, words as in the QMI reader: TS 24.008 annex G, 24.301, 24.501 annex A [D]
    BY_PHONE = {
        20: ('MAC_FAILURE', 'authentication code wrong'),
        21: ('SYNCH_FAILURE', 'authentication out of step'),
        23: ('UE_SECURITY_CAP_MISMATCH', 'security not acceptable to phone'),
        24: ('SECURITY_MODE_REJECTED', 'phone refused security mode'),
        26: ('NON_EPS_AUTH_UNACCEPTABLE', 'authentication of wrong generation'),
        71: ('NGKSI_ALREADY_IN_USE', 'key number already in use')}

    # ids: parts with status, cause, 3GPP cause number (1 to 254 [P]), "cause is new", "reject is internal" [M]
    def registration(p, network_id, cs_ids, ps_ids):
        d = part(p, network_id, 12)  # codec/IBIPlmnWAcT
        mcc, mnc = network(val(d, 0, 2), val(d, 2, 2)) if d else (None, None)
        tech = tech_of(val(d, 8, 4)) if d else None

        def service(domain, ids):
            status, cause, error, news, internal = [num(p, i) for i in ids]
            number = error if error is not None and 1 <= error <= 254 else None
            state, registered = (None, None) if status is None else STATES.get(status) or ('status %d' % status, None)
            reject = None
            if cause is not None or number is not None:
                own = BY_PHONE.get(number)
                code, words, if0, if_missing = own + (P, P) if own else (None,) * 4 if cause is None else CAUSES.get(cause) or (str(cause), 'unlisted cause', None, None)
                by = ('none' if cause == 17 and number is None else P if own or internal == 1 else N if number is not None else
                      if0 if internal == 0 else if_missing)
                reject = {'by': by, 'domain': domain, 'cause3gpp': number if by == N else None, 'cause': words, 'code': code,
                          'isNew': None if news is None else news % 2 == 1,
                          'place': None if by == 'none' or mcc is None else {'mcc': mcc, 'mnc': mnc, 'area': None}}
            return state, registered, None if status is None and not reject else {'state': state, 'reject': reject}
        cs, ps = service('CS', cs_ids), service('PS', ps_ids)
        on = ps if ps[1] else cs if cs[1] else None
        if not cs[2] and not ps[2] and not tech and mcc is None:
            return None
        return {'kind': 'registration', 'registered': True if on else False if cs[1] is False and ps[1] is False else None,
                'state': (on or (ps if ps[0] else cs))[0], 'tech': tech, 'mcc': mcc, 'mnc': mnc, 'cs': cs[2], 'ps': ps[2], 'cell': None}

    def security(about, connected, enciphered):
        return {'kind': 'security', 'about': about, 'connected': flag(connected), 'enciphered': flag(enciphered)}

    def rrc_reject(p, number):
        d = part(p, number, 4)
        return {'kind': 'rrcReject', 'cause': None if d is None else int.from_bytes(d, 'little', signed=True)}

    # Part 5 [P]: @4 length, @5 length of the service centre, then the TPDU, TS 23.040 9.2.2.1: @0 type (0, 3 = delivered), @1 digits
    # of the sender (at most 20, 9.1.2.5), @3 sender, then TP-PID. Part 8: 1 = 3GPP2, enum:1191
    def sms(p):
        d, pid = p.get(5), None
        if d is not None and len(d) >= 184 and num(p, 8) != 1:
            end, t = 5 + d[4], 6 + d[5]
            if end <= len(d) and t + 1 < end and (d[t] & 3) % 3 == 0 and d[t + 1] <= 20:
                at = t + 3 + (d[t + 1] + 1 >> 1)
                if at < end:
                    pid = d[at]
        return {'kind': 'sms', 'pid': pid}

    # Name without its prefix IBI, reader, (part with the result of a request, its size): not 0 = failed
    MESSAGES = {
        '3/569': ('CallPsSecurityStatusRspCb', lambda p: security('data', None, num(p, 9, 1) if num(p, 3) == 0 and num(p, 4) != 0 else None), (3, 4)),  # dylib:5842; 1 [M], 0 [D]; valid_mask 0: no statement
        '3/786': ('CallPsSecurityStatusInd', lambda p: security('data', None, num(p, 7, 1) if num(p, 2) != 0 else None), None),  # dylib:7358 [D], mask likewise
        '4/769': ('SmsIncomingIndCb', sms, None),  # dylib:8666 [P]
        '7/539': ('NetGetRegistrationInfoRspCb', lambda p: registration(p, 11, (3, None, 5, None, 32), (6, None, 8, None, 26)), None),  # dylib:11055 [M]
        '7/769': ('NetRegistrationInfoIndCb', lambda p: registration(p, 10, (2, 3, 4, 16, 25), (5, 6, 7, 17, 26)), None),  # dylib:11581 [M]
        '8/774': ('NetRRCRejectInd', lambda p: rrc_reject(p, None), None),  # dylib:13366, in group 8 [D]
        '9/515': ('NetSingleShotRadioSignalReportingRspCb', lambda p: None, None),  # dylib:13742, says no more than 9/772
        '9/519': ('NetGetCellInfoRespCb', lambda p: cells(p, 0), (3, 8)),  # [M]
        '9/520': ('NetGetCurrCellInfoRspCb', current_cell, (3, 4)),  # dylib:14195 [M]
        '9/521': ('NetGetCellInfoRespCbV1', lambda p: cells(p, 2), (3, 8)),  # [D]
        '9/769': ('NetCellInfoIndCb', cell_update, None),  # dylib:14825 [M]
        '9/770': ('NetConnectionInfoIndCb', lambda p: security('connection', num(p, 2), num(p, 3)), None),  # dylib:15006 [M]
        '9/772': ('NetRadioSignalIndCb', signal, None),  # dylib:15040 [M]
        '9/775': ('NetGetCellInfoIndCb', lambda p: cells(p, 1), None),  # [M]
        '9/776': ('NetGetCellInfoIndCbV1', lambda p: cells(p, 3), None),  # [D]
        '9/808': ('NetRrcConnectionRejectIndCb', lambda p: rrc_reject(p, 2), None),  # dylib:16030 [D]
        '9/809': ('NetRadioConnectionStateIndCb', lambda p: {'kind': 'connection', 'connected': flag(num(p, 2))}, None)}  # dylib:16050 [M]

    def ari_read(raw):
        error, group, message, cut, parts = open_packet(raw)
        if error:
            return {'proto': 'ari', 'kind': 'error', 'label': '', 'sim': None, 'truncated': False, 'error': error}
        p = {}
        for number, d in parts:
            p.setdefault(number, d)  # if a part occurs twice, the first counts
        key = '%d/%d' % (group, message)
        name, read, result = MESSAGES.get(key, (None, None, None))
        one, answer = part(p, 1, 4) if name else None, part(p, *result) if result else None
        r = {'kind': 'failed'} if answer and any(answer) else read and read(p) or {'kind': 'other'}
        record = {'proto': 'ari', 'kind': r['kind'], 'label': (key + ' ' + name if name else key)[:40],
                  'sim': None if one is None else le(one, 0, 4), 'truncated': cut}  # part 1: SIM [M]
        record.update(r)
        return record

    # For developers: the head, then every part as it stands. Direction by message number [M]
    def ari_dump(raw):
        error, group, message, cut, parts = open_packet(raw)
        if error:
            return ['no packet: ' + error]
        key = '%d/%d' % (group, message)
        way = 'request' if 256 <= message < 512 else 'reply' if 512 <= message < 768 else 'indication' if message >= 768 else 'direction unknown'
        name = 'IBI' + MESSAGES[key][0] if key in MESSAGES else 'no name listed'
        return ['ARI %s %s, %s, %s' % (key, name, way, 'cut: %d bytes of %d' % (len(raw), 12 + (raw[6] >> 1) + (raw[7] << 7)) if cut
                                       else 'whole: %d bytes' % len(raw))] + \
               ['part %d, %d bytes: %s' % (number, len(d), bytes(d).hex() or '-') for number, d in parts]

    return ari_read, ari_dump


ari_read, ari_dump = _ari_packet_reader()
# END packet reader: ARI


# BEGIN packet reader: QMI
# Turns one QMI packet (log of an iPhone with a Qualcomm modem) into one record. The JavaScript twin has the same functions in the same order.
# Written for this project from published facts, no code taken over; the facts and their sources stand in docs/decoder-facts-qmi.md:
# - libqmi, commit 1cad48593c8335b9b18992f97bf5320b110a112a (LGPL version 2 or later; facts only: numbers, layouts, names). "nas:N", "wms:N",
#   "common:N", "enas:N", "ewms:N" = line N of qmi-service-nas.json, qmi-service-wms.json, qmi-common.json, qmi-enums-nas.h, qmi-enums-wms.h
# - API reference of libqmi-glib 1.30.8 (freedesktop.org): mark of the outer frame, size of transaction numbers, filling of texts of fixed length
# - gobi3k-sdk, commit 825fc302e0e0ffeb2aa925da70ebc32bc5377c2b (BSD-3-Clause, Code Aurora Forum 2011): frame, headers, parts, when to refuse, largest
#   message, numbers of services, messages, errors and values, layouts of parts, unit of the older signal strength. "Gobi F:N" = line N of its file F
# - mcm_nw_v01.h, mcm_sms_v01.h (BSD-3-Clause, Linux Foundation 2013; git.codelinaro.org/clo/le/mdm/mcm, branch caf_migration/master, commit
#   5ee10fc6f0323441d591d62bcc957615a9cd8de5 on 2026-12-30): -125 dBm = no signal, longest short message, length of a service centre address
# - Qualcomm Telematics SDK, public pages (docs.qualcomm.com/doc/80-PF458-12, class_a00683, class_a00685, class_a00687, phone): units of signal values
# - 3GPP TS 23.003, 23.040, 24.008, 24.011, 24.301, 24.501 and the radio documents named below: identities, ranges, causes, short messages
# - measurements and notes of this project: form of the log line, how the log prints packets and that it did not cut them (phone that speaks ARI, not QMI)
# - aristoteles (MIT, Copyright (c) 2021 Tobias Kröll) is a source of the ARI reader; nothing in this block rests on it
# No log of a Qualcomm iPhone was at hand: every number and layout below is documented only, none is measured.
def _qmi_reader():
    # Numbers: least significant byte first, except the network and the 5G area in 3 bytes
    def number(v, at, size, signed=False): return int.from_bytes(v[at:at + size], 'little', signed=signed)
    def u16(v, at): return number(v, at, 2)
    def u32(v, at): return number(v, at, 4)
    def i8(v, at): return number(v, at, 1, True)
    def i16(v, at): return number(v, at, 2, True)
    def up_to(x, most): return x if x is not None and x <= most else None

    # ---- Lists of values
    WORDS = {0: 'req', 2: 'resp', 4: 'ind'}  # Gobi Core_QMIBuffers.h:174-197
    TECHS = {1: 'cdma1x', 2: 'evdo', 4: '2G', 5: '3G', 8: '4G', 9: '3G', 12: '5G'}  # enas:62-74 (9: TD-SCDMA)
    def technology(x): return None if x in (0, 255) else TECHS.get(x, 'other')  # 0 none, 255 unknown
    DOMAINS = {1: 'CS', 2: 'PS', 3: 'CS+PS'}  # enas:396-402
    CIPHERS = {0: 'none', **DOMAINS}
    SERVICE = {0: False, 1: True, 2: True, 3: True, 4: True}  # enas:698-704 (1: emergency calls only, but on a cell)
    STATES = {0: (False, 'not registered'), 1: (True, 'registered'), 2: (False, 'searching'), 3: (False, 'registration denied')}  # enas:593-599 (4: unknown)
    ATTACHED = {1: 'attached', 2: 'detached'}  # enas:611-615 (0: unknown)
    # Cell id: TS 23.003 4.3.1, 19.6, 19.6A, TS 25.401 6.1.5. Channel: TS 45.005 2, 25.331 11.3, 36.104 5.7.3, 38.104 5.4.2.1. Physical id:
    # TS 25.213 5.2.2, 36.211 6.11, 38.211 7.4.2.1. All ones (in 2G 65535) as "not available" is an inference
    MOST = {'5G': {'cell': 2**36 - 1, 'channel': 3279165, 'pci': 1007}, '4G': {'cell': 2**28 - 1, 'channel': 65534, 'pci': 503},
            '3G': {'cell': 2**28 - 1, 'channel': 16383, 'pci': 511}, '2G': {'cell': 65534, 'channel': 1023, 'pci': -1}}

    # ---- Parts: (content, least length, number); where two messages share a table: number in the answer, number in the indication
    SYSTEM_INFO = (  # nas:2332-3088, nas:3099-3805
        ('5G state', 3, 0x4a, 0x4c), ('5G', 29, 0x4b, 0x4d), ('5G area', 3, 0x50, 0x52), ('4G state', 3, 0x14, 0x14), ('4G', 29, 0x19, 0x19),
        ('3G state', 3, 0x13, 0x13), ('3G', 33, 0x18, 0x18), ('3G cipher', 1, 0x23, 0x23), ('TD state', 3, 0x24, 0x25), ('TD', 50, 0x25, 0x26),
        ('2G state', 3, 0x12, 0x12), ('2G', 30, 0x17, 0x17), ('2G cipher', 1, 0x22, 0x22))
    SERVING_SYSTEM = (  # nas:753-956, nas:977-1209
        ('state', 5, 0x01, 0x01), ('network', 5, 0x12, 0x12), ('lac', 2, 0x1c, 0x1d), ('cell', 4, 0x1d, 0x1e), ('4G tac', 2, 0x24, 0x25), ('3G code', 2, 0x26, 0x28))
    CELL_LOCATION = (  # nas:1813-2116
        ('2G', 19, 0x10), ('3G', 17, 0x11), ('4G', 19, 0x13), ('4G others', 2, 0x14), ('2G near 4G', 2, 0x15), ('3G near 4G', 2, 0x16), ('3G id', 4, 0x17),
        ('4G near 3G', 5, 0x18), ('5G channel', 4, 0x2e), ('5G', 22, 0x2f))
    SIGNAL_INFO = (('2G', 1, 0x12), ('4G', 6, 0x14), ('5G', 4, 0x17), ('3G', 2, 0x19))  # nas:3843-3902, nas:4240-4286
    SIGNAL_STRENGTH = (('one', 2, 0x01), ('list', 2, 0x10), ('4G', 2, 0x18))  # nas:533, 544, 622
    NETWORK_REJECT = (('tech', 1, 0x01), ('domain', 1, 0x02), ('cause', 1, 0x03), ('network', 5, 0x10))  # nas:4445-4482
    EVENT_REPORT = (('reject', 3, 0x12),)  # nas:322
    SMS_REPORT = (('message', 8, 0x11),)  # wms:61

    # ---- Layouts
    # System parts: (part, technology, offset of the area's "valid?", of the physical id's, highest physical id). nas:2534, 2603, 2677, 2836, 3015
    SYSTEMS = (('5G', '5G', 26, 0, 0), ('4G', '4G', 26, 0, 0), ('3G', '3G', 8, 30, 511), ('TD', '3G', 8, 30, 127), ('2G', '2G', 8, 0, 0))  # 127: TS 25.331 11.3

    # ---- Networks: (mcc, mnc) or None
    def network(mcc, mnc): return (mcc, mnc) if 0 < mcc < 1000 and mnc < 1000 else None
    def network_numbers(v, at): return network(u16(v, at), u16(v, at + 2))
    def network_text(v, at):  # two texts of 3 characters, filled up with 0xFF (libqmi API reference)
        mcc, mnc = (v[start:start + 3].rstrip(b'\xff\0 ') for start in (at, at + 3))
        return network(int(mcc), int(mnc)) if len(mcc) == 3 and len(mnc) > 1 and all(48 <= c <= 57 for c in mcc + mnc) else None
    def network_bcd(v, at):  # half bytes, TS 24.008 10.5.1.3; the last digit is 15 if the network code has two
        a, b, c = v[at:at + 3]
        digits, last = (a & 15, a >> 4, b & 15, c & 15, c >> 4), b >> 4
        if any(d > 9 for d in digits) or 9 < last < 15: return None
        mcc, mnc = digits[0] * 100 + digits[1] * 10 + digits[2], digits[3] * 10 + digits[4]
        return network(mcc, mnc if last == 15 else mnc * 10 + last)

    # ---- Areas: 0 and all ones less one are reserved (TS 23.003 4.1, 19.4.2.3, 28.6), all ones = not available
    def area16(x): return x if 0 < x < 0xfffe else None
    def area24(v, at, low):  # byte order not documented: high byte first as in 3GPP, unless the 16-bit area beside it (low; all ones: none) fits only the other order
        a, b, c = v[at:at + 3]
        high, other = a << 16 | b << 8 | c, c << 16 | b << 8 | a
        x = other if low != 0xffff and high & 0xffff != low and other & 0xffff == low else high
        return x if 0 < x < 0xfffffe else None

    # ---- Power in dBm. The unit of the 16-bit values is not documented: the ranges of TS 36.133 9.1.4, 38.133 10.1.6.1 (RSRP) and
    # 25.133 table 9.4 (RSCP) tell whole dBm from tenths. A whole number stays one, as in JavaScript
    def scaled(x, low, high): return x if low <= x <= high else (x / 10 if x % 10 else x // 10) if low * 10 <= x <= high * 10 else None
    def rsrp(v, at): return scaled(i16(v, at), -157, -30)
    def rscp(v, at): return scaled(i16(v, at), -125, -20)
    def strength(v, at): return i8(v, at) if -125 < i8(v, at) < 0 else None  # dBm: Gobi Database_QMI_Field.txt:358; -125 and lower: no signal
    def rxlev(v, at): return u16(v, at) - 111 if u16(v, at) < 64 else None  # TS 45.008 8.1.4

    # ---- Lists of neighbours in a part: (technology, bytes before the entries (the last one counts them), bytes of an entry, offset of the channel before
    # the entries, of the channel in an entry, of the physical id in an entry, what else an entry says about its cell: (offset, function that gives nothing
    # if the value is not available)). nas:1818, 1858, 1922, 1965, 2001, 2041, 2080. Quality, selection level and the marks for a band or TDD are left out:
    # without a power nothing tells whether they are available
    def cell2(v, at): return u32(v, at) <= MOST['2G']['cell']
    def lac_at(v, at): return area16(u16(v, at))
    def colours(v, at): return v[at] < 64  # BSIC: TS 23.003 4.3.2
    def colour(v, at): return v[at] < 8
    def marked_colours(v, at): return v[at] > 0 and colours(v, at + 1)  # a byte "valid?" stands before it
    rssi = rscp  # the same range
    def float_rsrp(v, at): return 0xc1f00000 <= u32(v, at) <= 0xc31d0000  # IEEE 754 single: -30 to -157, negative numbers rise as their bits do
    LISTS = {'2G': (('2G', 19, 14, None, 9, None, ((0, cell2), (4, network_bcd), (7, lac_at), (11, colours), (12, rxlev))),),
             '3G': (('3G', 16, 8, None, 0, 2, ((4, rscp),)), ('2G', 1, 6, None, 0, None, ((2, colour), (3, colour), (4, rssi)))),
             '4G': (('4G', 19, 10, 10, None, 0, ((4, rsrp), (6, rssi))),), '4G others': (('4G', 6, 10, 0, None, 0, ((4, rsrp), (6, rssi))),),
             '2G near 4G': (('2G', 5, 9, None, 0, None, ((3, marked_colours), (5, rssi))),), '3G near 4G': (('3G', 8, 8, 0, None, 0, ((2, rscp),)),),
             '4G near 3G': (('4G', 5, 15, None, 0, 2, ((4, float_rsrp),)),)}
    REPEATED = ('4G others', '2G near 4G', '3G near 4G')  # byte 1 says how often the list comes, the first one begins at 2

    # ---- Cells
    def make_cell(tech, net, area, cell_id, channel, pci, dbm):  # 4G channels have 16 bits in all these messages
        (mcc, mnc), most, late = net or (None, None), MOST[tech], tech in ('5G', '4G')
        channel = up_to(channel, most['channel'])
        return {'tech': tech, 'mcc': mcc, 'mnc': mnc, 'tac': area if late else None, 'lac': None if late else area, 'cell': up_to(cell_id, most['cell']),
                'cellPart': False, 'channel': channel, 'channelPart': tech == '4G' and channel is not None, 'pci': up_to(pci, most['pci']), 'bandwidthMHz': None, 'dbm': dbm}
    def cell_of_32(tech, net, area, cell_id, pci):  # cell id in 32 bits, 4 too few for 5G
        cell = make_cell(tech, net, area, None if cell_id == 0xffffffff else cell_id, None, pci, None)
        cell['cellPart'] = tech == '5G' and cell['cell'] is not None
        return cell

    # ---- Rejects. TS 24.008 annex G, 24.301 annex A, 24.501 annex A say who sends a cause; 95 to 111, protocol errors, may come from both sides:
    # there enas:1795 decides, which defines the whole list as reasons why the network rejects
    BY_NETWORK = ((2, 19), (22, 22), (25, 25), (27, 28), (31, 36), (38, 40), (42, 43), (48, 63), (65, 65), (67, 67), (69, 69), (72, 83), (90, 101), (111, 111))
    BY_PHONE = {20: ('authentication code wrong', 'MAC_FAILURE'), 21: ('authentication out of step', 'SYNCH_FAILURE'),  # names: enas:1822-1828, shortened; 71: TS 24.501
                23: ('security not acceptable to phone', 'UE_SECURITY_CAP_MISMATCH'), 24: ('phone refused security mode', 'SECURITY_MODE_REJECTED'),
                26: ('authentication of wrong generation', 'NON_EPS_AUTH_UNACCEPTABLE'), 71: ('key number already in use', 'NGKSI_ALREADY_IN_USE')}
    def make_reject(domain, cause, net):
        phone = BY_PHONE.get(cause)
        listed = not phone and any(low <= cause <= high for low, high in BY_NETWORK)
        return {'by': 'none' if cause == 0 else 'phone' if phone else 'network' if listed else None, 'domain': DOMAINS.get(domain),
                'cause3gpp': cause if listed else None, 'cause': phone[0] if phone else None,
                'code': phone[1] if phone else None if listed or cause == 0 else str(cause), 'isNew': None,
                'place': net and {'mcc': net[0], 'mnc': net[1], 'area': None}}

    # ---- One function per kind of message: takes the parts by content, returns the fields of the record, or None if nothing is usable
    def service(got):
        systems = []
        for part, tech, area_at, pci_at, most_pci in SYSTEMS:
            v, state, cipher = got[part], got.get(part + ' state'), got.get(part + ' cipher')
            if not v: continue
            net = network_text(v, 20) if v[19] else None  # a byte "valid?" stands before each value
            low = u16(v, area_at + 1) if v[area_at] else 0xffff
            area = area16(low)
            if tech == '5G' and got['5G area']: area = area24(got['5G area'], 0, low) or area  # 0 and 0xfffe are reserved in 16 bits only, not as half of 24
            entry = cell_of_32(tech, net, area, u32(v, 12) if v[11] else 0xffffffff, up_to(u16(v, pci_at + 1), most_pci) if pci_at and v[pci_at] else None)
            entry['service'] = SERVICE.get(state[0]) if state else None
            entry['cipherDomains'] = (CIPHERS.get(v[49]) if v[48] else None) if part == 'TD' else CIPHERS.get(cipher[0]) if cipher else None  # TD-SCDMA has it inside, nas:2836
            entry['reject'] = make_reject(v[17], v[18], net) if v[16] else None
            systems.append(entry)
        return {'systems': systems} if systems else None

    def registration(got):
        v, n = got['state'], got['network']
        if not v or 5 + v[4] > len(v): return None
        techs = {technology(x) for x in v[5:5 + v[4]] if x}
        tech = techs.pop() if len(techs) == 1 else None  # with several in use, also an unknown one, the message does not say whose the cell is
        net = network_numbers(n, 0) if n and 5 + n[4] <= len(n) else None
        mcc, mnc = net or (None, None)
        area, code = got['4G tac'] if tech == '4G' else None if tech == '5G' else got['lac'], got['3G code'] if tech == '3G' else None
        registered, state = STATES.get(v[0], (None, None))
        def attached(x): return {'state': ATTACHED[x], 'reject': None} if x in ATTACHED else None
        return {'registered': registered, 'state': state, 'tech': tech, 'mcc': mcc, 'mnc': mnc, 'cs': attached(v[1]), 'ps': attached(v[2]),
                'cell': cell_of_32(tech, net, area16(u16(area, 0)) if area else None, u32(got['cell'], 0), u16(code, 0) if code else None)
                if tech in MOST and got['cell'] else None}

    def neighbours_in(v, lists, repeated):  # None if a count promises more entries than there are
        found, at = [], 2 if repeated else 0
        for _ in range(v[1] if repeated else 1):
            for tech, head, size, channel_before, channel_in, pci_in, more in lists:
                first = at + head
                if first > len(v) or first + v[first - 1] * size > len(v): return None
                end = first + v[first - 1] * size
                for entry in range(first, end, size):
                    channel = up_to(u16(v, at + channel_before if channel_in is None else entry + channel_in), MOST[tech]['channel'])
                    pci = None if pci_in is None else up_to(u16(v, entry + pci_in), MOST[tech]['pci'])
                    # an entry without any value of its own is no neighbour; a channel that stands before the entries belongs to none of them
                    if channel_in is not None and channel is not None or pci is not None or any(has(v, entry + offset) for offset, has in more):
                        found.append({'tech': tech, 'channel': channel, 'pci': pci})
                at = end
        return found
    def cells(got):
        near, found = {}, []
        for part in LISTS:
            if got[part]:
                near[part] = neighbours_in(got[part], LISTS[part], part in REPEATED)
                if near[part] is None: got[part] = None  # the count or the bytes are wrong: nothing of this part is trusted
        five, channel, four, three, whole, two = (got[part] for part in ('5G', '5G channel', '4G', '3G', '3G id', '2G'))
        if five:
            found.append(make_cell('5G', network_bcd(five, 0), area24(five, 3, 0xffff), number(five, 6, 8), u32(channel, 0) if channel else None, u16(five, 14), rsrp(five, 18)))
        if four:
            pci, power = up_to(u16(four, 12), MOST['4G']['pci']), None
            if pci is not None:  # the serving cell stands among the entries: its power is there, and it is no neighbour
                for entry in range(19, 19 + four[18] * 10, 10):
                    if power is None and u16(four, entry) == pci: power = rsrp(four, entry + 4)
                near['4G'] = [n for n in near['4G'] if n['pci'] != pci]
            found.append(make_cell('4G', network_bcd(four, 1), area16(u16(four, 4)), u32(four, 6), u16(four, 10), pci, power))
        if three:  # holds the low 16 bits of the cell id, the whole id is a part of its own
            cell_id = u32(whole, 0) if whole and u16(whole, 0) == u16(three, 0) else None
            found.append(make_cell('3G', network_bcd(three, 2), area16(u16(three, 5)), cell_id, u16(three, 7), u16(three, 9), rscp(three, 11)))
        if two:
            found.append(make_cell('2G', network_bcd(two, 4), area16(u16(two, 7)), u32(two, 0), u16(two, 9), None, rxlev(two, 16)))
        named = [c for c in found if any(c[field] is not None for field in ('mcc', 'tac', 'lac', 'cell', 'pci'))]
        neighbours = [n for part in near.values() for n in part or ()]
        return {'cells': named, 'neighbours': neighbours} if named or neighbours else None

    def powers(values):
        power = {tech: x for tech, x in values.items() if x is not None}
        return {'power': power} if power else None
    def signal_info(got):
        five, four, three, two = got['5G'], got['4G'], got['3G'], got['2G']
        return powers({'5G': rsrp(five, 0) if five else None, '4G': rsrp(four, 2) if four else None, '3G': rscp(three, 0) if three else None,
                       '2G': strength(two, 0) if two else None})
    def signal_strength(got):  # pairs of strength and technology; only in 2G is this the wanted quantity (RSSI)
        one, pairs_of, four = got['one'], got['list'], got['4G']
        pairs, count = [(one, 0)] if one else [], u16(pairs_of, 0) if pairs_of else 0
        if pairs_of and 2 + 2 * count <= len(pairs_of): pairs += [(pairs_of, 2 * i) for i in range(1, count + 1)]
        found = next((strength(v, at) for v, at in pairs if v[at + 1] == 4 and strength(v, at) is not None), None)
        return powers({'4G': rsrp(four, 0) if four else None, '2G': found})

    def network_reject(got):
        tech, domain, cause, n = got['tech'], got['domain'], got['cause'], got['network']
        if not (tech and domain and cause): return None
        net = network_numbers(n, 0) if n else None
        mcc, mnc = net or (None, None)
        return {'tech': technology(tech[0]), 'mcc': mcc, 'mnc': mnc, 'reject': make_reject(domain[0], cause[0], net)}
    def event_report(got):
        v = got['reject']
        return {'tech': None, 'mcc': None, 'mnc': None, 'reject': make_reject(v[0], u16(v, 1), None)} if v else None

    # Protocol identifier of a delivered message, or None: TS 23.040 9.2.2.1; address 9.1.2.5, time 9.2.3.11, length of the text 9.2.3.16
    TIME = ((0, 99), (1, 12), (1, 31), (0, 23), (0, 59), (0, 59))
    def is_delivered(m): return m[0] & 3 in (0, 3)  # TS 23.040 9.2.3.1: 0 delivered message; 3 reserved, the same; 1 and 2 other kinds
    def delivered_pid(m):
        if len(m) < 13 or not is_delivered(m) or m[1] > 20 or m[2] < 128: return None
        pid = 3 + (m[1] + 1 >> 1)
        rest = len(m) - pid - 10
        if rest < 0: return None
        time = all(x >> 4 < 10 and low <= (x & 15) * 10 + (x >> 4) <= high for x, (low, high) in zip(m[pid + 2:pid + 8], TIME))
        return m[pid] if time and m[pid + 8] >> 4 < 10 and rest in (m[pid + 9], m[pid + 9] * 7 + 7 >> 3) else None
    def sms(got):  # wms:61-77; format 6 = one 3GPP message (ewms:84-89)
        v = got['message']
        size = u16(v, 6) if v else 0
        if size < 13 or 8 + size > len(v) or v[5] != 6: return None  # 13: shortest delivered message
        whole = v[8:8 + size]
        address, forms = whole[0], [whole]
        # Not documented: whether the address of the service centre (TS 24.011 8.2.5.1) stands in front. Both forms can never fit
        if address == 0 or (1 < address < 12 and whole[1] > 127): forms.append(whole[1 + address:])
        pid = next((x for x in map(delivered_pid, forms) if x is not None), None)
        return {'pid': pid} if pid is not None or all(map(is_delivered, forms)) else None

    # ---- The messages that are read: (kind, function, table of parts, column of the part number)
    MESSAGES = {'3/0x004d resp': ('service', service, SYSTEM_INFO, 2), '3/0x004e ind': ('service', service, SYSTEM_INFO, 3),
                '3/0x0024 resp': ('registration', registration, SERVING_SYSTEM, 2), '3/0x0024 ind': ('registration', registration, SERVING_SYSTEM, 3),
                '3/0x0043 resp': ('cells', cells, CELL_LOCATION, 2), '3/0x0020 resp': ('signals', signal_strength, SIGNAL_STRENGTH, 2),
                '3/0x004f resp': ('signals', signal_info, SIGNAL_INFO, 2), '3/0x0051 ind': ('signals', signal_info, SIGNAL_INFO, 2),
                '3/0x0068 ind': ('reject', network_reject, NETWORK_REJECT, 2), '3/0x0002 ind': ('reject', event_report, EVENT_REPORT, 2),
                '5/0x0001 ind': ('sms', sms, SMS_REPORT, 2)}

    # ---- Frame, headers, parts: Gobi Core_QMIBuffers.h:161-220; when to refuse: Core_QMIBuffers.cpp:266-357
    def part_of(parts, wanted, least): return next((v for n, v in parts if n == wanted and len(v) >= least), None)  # the first one that is long enough counts
    def split(b):
        framed = b[:1] == b'\x01'  # the outer frame may be missing; what its length counts is not documented
        start = 6 if framed else 0
        control = framed and b[4:5] == b'\0'
        head = start + (2 if control else 3)
        body = head + 4
        if len(b) < body: return {'error': 'too short'}
        flags = b[start] << 1 if control else b[start]  # the control service lacks the lowest flag (several messages in one)
        word = WORDS.get(flags & 7 if framed else flags)
        if not word: return {'error': 'flags'}
        name = '/0x%04x %s' % (u16(b, head), word)
        svc = b[4] if framed else next((s for s in (3, 5) if str(s) + name in MESSAGES), '?')  # without frame only the message can tell; those read here do not overlap
        end, parts, at = body + u16(b, head + 2), [], body
        while at < end:
            following = at + 3 if at + 3 > len(b) else at + 3 + u16(b, at + 1)
            if following > end: return {'error': 'part longer than the packet'}
            if following > len(b): break  # cut
            parts.append((b[at], b[at + 3:following]))
            at = following
        result = part_of(parts, 2, 4) if word == 'resp' else None  # common:2-11: 0 = success
        unclear = word == 'resp' and result is None
        if unclear and end <= len(b): return {'error': 'answer without result'}
        return {'label': str(svc) + name, 'truncated': end > len(b), 'parts': parts, 'failed': bool(result) and u16(result, 0) != 0, 'unclear': unclear,
                'framed': framed, 'length': end, 'rest': b[at:end]}  # the last three only for qmi_dump

    def qmi_read(raw):
        p = split(raw)
        def record(kind, fields=()):
            return {'proto': 'qmi', 'kind': kind, 'label': p.get('label', ''), 'sim': None, 'truncated': p.get('truncated', False), **dict(fields)}
        if 'error' in p: return record('error', {'error': p['error']})
        if p['failed']: return record('failed')
        if p['unclear'] or p['label'] not in MESSAGES: return record('other')
        kind, read, table, column = MESSAGES[p['label']]
        fields = read({row[0]: part_of(p['parts'], row[column], row[1]) for row in table})
        return record(kind, fields) if fields else record('other')

    # ---- Only for people: names as in libqmi (nas:293-4445, wms:48); a question has the name of its answer
    NAMES = {'3/0x0002 ind': 'Event Report', '3/0x0002 resp': 'Set Event Report', '3/0x0020 resp': 'Get Signal Strength', '3/0x0024 resp': 'Get Serving System',
             '3/0x0024 ind': 'Serving System', '3/0x0043 resp': 'Get Cell Location Info', '3/0x004d resp': 'Get System Info', '3/0x004e ind': 'System Info',
             '3/0x004f resp': 'Get Signal Info', '3/0x0051 ind': 'Signal Info', '3/0x0068 ind': 'Network Reject', '5/0x0001 ind': 'Event Report',
             '5/0x0001 resp': 'Set Event Report'}
    def qmi_dump(raw):
        p = split(raw)
        if 'error' in p: return ['no QMI packet: ' + p['error']]
        lines = ['QMI %s (%s), %s outer frame, %s' % (p['label'], NAMES.get(p['label'].replace('req', 'resp'), 'name not known'), 'with' if p['framed'] else 'without',
                                                      'cut: %d of %d bytes' % (len(raw), p['length']) if p['truncated'] else '%d bytes, whole' % p['length'])]
        lines += ['0x%02x, %d bytes: %s' % (n, len(v), v.hex()) for n, v in p['parts']]
        rest = p['rest']
        if len(rest) > 2: lines.append('0x%02x, %d bytes, cut after %d: %s' % (rest[0], u16(rest, 1), len(rest) - 3, rest[3:].hex()))
        return lines

    return qmi_read, qmi_dump


qmi_read, qmi_dump = _qmi_reader()
# END packet reader: QMI


# ---------------------------------------------------------------- log lines
# CommCenter logs the packets of a Qualcomm modem, with the same Baseband profile, under the categories qmux, qmux1, qmux2, … of
# com.apple.telephony.bb as `QMI: Svc=0x03(NAS) Ind MsgId=0x004e Sim=1 Bin=[<bytes>]` (the format string is in the log
# archive's own string tables).

PAYLOAD_RE = re.compile(r"\bBin=\['?([A-Za-z0-9+/= ]+)'?\]")       # base64, or hex pairs with spaces
DIRECTION_RE = re.compile(r"\b(?:ind|req|rsp|Ind|Req|Rsp)\b")
QMI_SIM_RE = re.compile(r"\bSim=(-?\d+)\b")


def is_qmi(cat, msg=""):
    return "qmux" in cat.lower() or cat.startswith("QMI") or msg.startswith("QMI: Svc=")


def bin_bytes(s):
    """The payload of a Bin=[…]: base64 (macos-UnifiedLogs) or hex pairs (`log show`, idevicesyslog). The base64 of a packet
    always has characters that are no hex digits: it begins with 3sB+ (ARI) or AQ to AX (QMI)."""
    h = s.replace(" ", "")
    if re.fullmatch(r"(?:[0-9A-Fa-f]{2}){5,}", h):
        return bytes.fromhex(h)
    return base64.b64decode(s)


def bin_text(msg, qmi=False):
    """The first packet in a log message as text: (direction word, payload), for QMI (start of the message, which names the
    SIM, payload); payload None when there is none. In two steps, because one expression for both starts over at every "ind": a
    made-up message of 32 KB kept it busy for 3 seconds."""
    m = PAYLOAD_RE.search(msg)
    if not m:
        return "?", None
    if qmi:
        return msg[:min(m.start(), 300)], m.group(1)
    d = DIRECTION_RE.search(msg, msg.rfind("\n", 0, m.start()) + 1, m.start())
    return d.group(0).lower() if d else "?", m.group(1)


def read_packet(raw, qmi=False, head=""):
    """The bytes of a packet and what bin_text() found in front of them → record for Decoder.packet(). Only the text of a log
    line says which SIM a QMI packet is about."""
    if not qmi:
        return ari_read(raw)
    sim = QMI_SIM_RE.search(head)
    return {**qmi_read(raw), "sim": int(sim.group(1)) if sim else 0}


def used(rec):
    """Can Decoder.packet() make anything of this record? (What the live bridge forwards to the app.) A reply that failed is only counted."""
    return rec["kind"] not in ("other", "error", "failed")


# ---------------------------------------------------------------- what the records mean for this project

NULL_CIPHER = {"2G": "A5/0", "3G": "UEA0", "4G": "EEA0", "5G": "NEA0"}
SIG_MAX_AGE_S = 10          # a signal sample is attached to a cell row only if this recent and of the same RAT
MAX_SIM = 16                # SIM numbers above this are not SIM numbers
CELL_MAX_AGE_S = 300        # a message that names no cell counts for the serving cell only if that was named this recently; a connection state is as short-lived
DISORDER_S = 10             # lines of a live log can be out of order by moments: a cell named just after a packet still counts for it
SILENCE_S = 3600            # after a pause this long in the log of a SIM nobody knows whether an older reject still holds
SAME_REJECT_S = 10          # messages of different kinds this close together tell one reject; one marked as new counts again after this time
MOST_REJECTS = 20           # as many are remembered; a phone has a few at a time
CID_LIMIT = {"2G": 1 << 16, "3G": 1 << 28, "4G": 1 << 28, "5G": 1 << 36}     # bits of a cell id per RAT (3GPP TS 23.003)
RATS = ("5G", "4G", "3G", "2G")     # the order in which a serving cell is looked for when a message carries several
SILENT_PID = 0x40           # TP-PID of a type 0 short message (3GPP TS 23.040, 9.2.3.9)
# The causes of 3GPP TS 24.008 / 24.301 / 24.501. Kept short: the app stores 64 characters.
CAUSE_3GPP = {2: "IMSI unknown in HSS", 3: "illegal UE", 4: "IMSI unknown in VLR", 5: "IMEI not accepted", 6: "illegal ME",
              7: "PS services not allowed", 8: "PS and CS services not allowed", 9: "identity not derived by network", 10: "implicitly detached",
              11: "PLMN not allowed", 12: "area not allowed", 13: "roaming not allowed in area", 14: "PS services not allowed in PLMN",
              15: "no suitable cells in area", 16: "MSC temporarily not reachable", 17: "network failure", 18: "CS domain not available",
              19: "ESM failure", 20: "MAC failure", 21: "synch failure", 22: "congestion", 23: "security capabilities mismatch",
              24: "security mode rejected", 25: "not authorized for CSG", 26: "authentication unacceptable", 27: "N1 mode not allowed",
              28: "SMS via GPRS in area", 31: "redirection to 5GC required", 32: "service option not supported", 33: "service option not subscribed",
              34: "service option out of order", 35: "service option not authorized", 38: "call cannot be identified",
              39: "CS service temporarily not available", 40: "no EPS bearer context", 42: "severe network failure", 95: "incorrect message",
              96: "invalid mandatory information", 97: "message type unknown", 98: "message type not compatible", 99: "information element unknown",
              100: "conditional IE error", 101: "message not compatible with state", 111: "protocol error"}
# Causes with which the phone turns the network down (the same standards): it could not prove that it knows the SIM's key, or the
# security it asked for does not fit. A false cell fails in just this way, so these are reported although the phone gave them.
PHONE_REFUSES = {"MAC_FAILURE": 20, "SYNCH_FAILURE": 21, "UE_SECURITY_CAP_MISMATCH": 23, "SECURITY_MODE_REJECTED": 24, "NON_EPS_AUTH_UNACCEPTABLE": 26}


def parse_ts(s):
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:  # noqa: BLE001
        return None


# ---------------------------------------------------------------- decoder state machine

OUT_COLS = ["timestamp", "tech", "mcc", "mnc", "tac", "cell", "pci", "earfcn", "bandwidth", "rsrp", "neighbors", "event", "cipher", "reject"]


def mcc3(mcc):
    """MCC for a row: always three digits (001 is a test network), otherwise the number as it is."""
    return mcc if mcc >= 100 else f"{mcc:03d}"


def fits(a, b):
    """Nothing speaks against a and b being the same: None = unknown."""
    return a is None or b is None or a == b


class Slot:
    """Per-SIM (nInstance) decoder state."""
    def __init__(self):
        self.cur = None            # last serving cell dict
        self.cur_t = None          # when it was named (epoch seconds)
        self.sig = None            # (dbm, datetime, tech, the cell it was measured on or None when the message names none)
        self.connected = None      # is there a radio connection
        self.connected_t = None    # when that was said
        self.heard = None          # time of the last packet
        self.net = None            # (mcc, mnc) named last as the network the phone is in: by a registration, a serving cell or System Info
        self.names = {}            # (tech, cid) -> the networks (mcc, mnc) this SIM saw the cell id under, the first and the last
        self.lasting = []          # ARI: the rejects that are not over, see same_reject() and anew()
        self.in_system = []        # QMI: the rejects in the last System Info
        self.told = []             # QMI: the rejects of the last seconds, with the kinds of messages that told them


class Decoder:
    def __init__(self, out):
        self.out = out
        self.rows = []             # decoded rows; written sorted at the end (rows made from a signal message get their TAC back-filled)
        # Two networks can use the same cell id, and a false cell can copy one: nothing learned about a cell counts for another network's
        self.ident = {}            # (tech, cid) -> {(mcc, mnc): (first area, last area)} learned from cell-info messages
        self.tied = {}             # (tech, cid) seen in a message whose layout ties the id to the RAT (see rat_of) -> the networks, as far as known
        self.nr32 = defaultdict(set)     # low 32 bits of the 5G cell ids among them -> the whole ids
        self.slots = defaultdict(Slot)
        self.stats = defaultdict(int)
        self.now = None            # time of the newest packet seen (epoch seconds), the clock drain() holds rows by
        self._t = None             # time of the packet being decoded

    # -- output
    def emit(self, ts, c, event="cell", cipher="", reject="", neighbors="", slot=None):
        rsrp = ""
        if slot and slot.sig and c and c.get("cid"):       # (an unnamed cell, id 0, is not the one the phone measured)
            dbm, t0, tech, of = slot.sig           # of: the cell it was measured on, if the message says that
            t1 = parse_ts(ts)
            # after a handover the newest sample is still that of the cell the phone has left
            if tech == c.get("tech") and (of is None or self.alike(of, c)) and t0 is not None and t1 is not None and 0 <= (t1 - t0).total_seconds() <= SIG_MAX_AGE_S:
                rsrp = dbm
        mnc = c.get("mnc") if c else None
        row = {"timestamp": ts, "tech": c.get("tech", "") if c else "", "mcc": mcc3(c["mcc"]) if c and c.get("mcc") else "",
               "mnc": f"{mnc:02d}" if isinstance(mnc, int) else (mnc or ""),
               "tac": c.get("area") if c and c.get("area") is not None else "", "cell": c.get("cid", "") if c else "",
               "pci": c.get("pci") if c and c.get("pci") is not None else "",
               "earfcn": c.get("arfcn") if c and c.get("arfcn") is not None else "",
               "bandwidth": c.get("bw") if c and c.get("bw") is not None else "",
               "rsrp": rsrp, "neighbors": neighbors, "event": event, "cipher": cipher, "reject": reject,
               "_key": (c.get("tech"), c.get("cid")) if c else None, "_net": self.net_of(c) if c else None, "_names": slot.names if slot else {}, "_t": self._t,
               "_loose": bool(c and c.get("loose")), "_guess": bool(c and c.get("guess")), "_by": c.get("by") if c else None}
        self.rows.append(row)
        self.stats["event:" + event] += 1

    def _fill(self, r):
        """Give a row the RAT, PLMN and TAC that a cell-info message has since reported for its cell: the first one that did, because
        from then on a row has them at once. A later one can be about a false cell that copies the id."""
        if r["_loose"]:
            tech, cid = r["_key"]
            t = self.rat_of(tech, cid, r["_net"])
            if t != tech:
                # the signal and cipher name attached to the row belong to the RAT the phone was moving to
                self.stats["corrected:rat"] += 1
                r.update(tech=t, rsrp="", cipher=NULL_CIPHER[t] if r["cipher"] in NULL_CIPHER.values() else r["cipher"], _key=(t, cid), _loose=False)
        if r["_key"] and (r["tac"] == "" or r["_net"] is None):
            net = r["_net"] or self.named(r["_names"], r["_key"], 0)
            if net and r["_by"] and net != r["_by"]:
                # the cell belongs to another network than the one that refused the phone: it was not this cell, and nobody named the other
                self.stats["corrected:plmn"] += 1
                r.update(tac="", cell=0, pci="", earfcn="", bandwidth="", rsrp="", _key=None, _loose=False)
                return
            if net and r["_net"] is None:
                name = (mcc3(net[0]), f"{net[1]:02d}")
                if r["_guess"] and (r["mcc"], r["mnc"]) != name:
                    self.stats["corrected:plmn"] += 1
                (r["mcc"], r["mnc"]), r["_net"], r["_guess"] = name, net, False
            area = self.area_of(r["_key"], net, 0)
            if r["tac"] == "" and area is not None:
                r["tac"] = area

    def drain(self, keep_max=2000, hold_s=120.0, flush=False):
        """Live use (scripts/iphone-bridge.py): hand out the rows decoded so far that are complete and keep the others
        queued until a later cell-info message names their cell. finish() is the batch equivalent; a port of this
        decoder (the app's ARI.Decoder) must hold rows back the same way.

        A row needs PLMN and cell id. A plain `cell` row also waits for its TAC: the app keys a cell by
        PLMN-TAC-cell id, so a row handed out without TAC shows up there as a second cell (seen in real captures). It waits until the TAC is known, or until `hold_s` seconds of
        capture time have passed (the clock is the time of the newest packet, so a replay behaves like the live
        stream). Rejects, cipher changes and silent SMS are never held back for a TAC: an alert must not wait.
        `flush=True` hands out every row that has PLMN and cell id (end of a stream). More than `keep_max` waiting
        rows: the oldest are dropped and counted in stats["dropped:no identity"]."""
        ready, keep = [], []
        for r in self.rows:
            self._fill(r)
            if r["mcc"] == "" or r["cell"] == "":
                keep.append(r)
            elif (r["tac"] == "" and r["event"] == "cell" and not flush and self.now is not None and r["_t"] is not None
                  and 0 <= self.now - r["_t"] < hold_s):
                keep.append(r)
            else:
                ready.append(r)
        over = max(len(keep) - keep_max, 0)
        for r in keep[:over]:
            self.nameless(r)
        self.rows = keep[over:]
        return ready

    def finish(self):
        for r in self.rows:
            self._fill(r)
        self.rows.sort(key=lambda r: r["timestamp"])
        w = csv.DictWriter(self.out, fieldnames=OUT_COLS, extrasaction="ignore")
        w.writeheader()
        n = 0
        for r in self.rows:
            if r["mcc"] == "" or r["cell"] == "":
                self.nameless(r)
                continue
            w.writerow(r)
            n += 1
        return n

    @staticmethod
    def net_of(c):
        """(MCC, MNC) of a cell, None when it is unknown or only guessed."""
        return (c["mcc"], c["mnc"]) if c.get("mcc") and not c.get("guess") else None

    def is_tied(self, tech, cid, net):
        """Has a message that ties the two together named this id under this RAT, in this network as far as that is known?"""
        nets = self.tied.get((tech, cid))
        return nets is not None and (not nets or net is None or net in nets)

    def rat_of(self, tech, cid, net):
        """The RAT of a cell id that arrived next to a separate RAT field. Around a handover the baseband updates that
        field first: the reply to "current cell info" then pairs the new RAT with the id, area and band of the old cell. An id
        too long for the RAT is a 5G id; otherwise the id keeps the RAT under which a message whose layout ties the two
        together has named it, unless it was seen that way under both."""
        if self.is_tied(tech, cid, net):
            return tech
        if tech != "5G" and cid >= CID_LIMIT["4G"]:
            return "5G"
        known = [t for t in RATS if self.is_tied(t, cid, net)]
        return known[0] if len(known) == 1 else tech

    def tie(self, c):
        nets = self.tied.setdefault((c["tech"], c["cid"]), set())
        if self.net_of(c):
            nets.add(self.net_of(c))
        if c["tech"] == "5G":
            self.nr32[c["cid"] & 0xFFFFFFFF].add(c["cid"])

    def loose(self, tech, cid, net):
        """RAT for an identity from a message with separate RAT and id fields, None when the id is impossible."""
        t = self.rat_of(tech, cid, net)
        if not 0 < cid < CID_LIMIT.get(t, 0):
            self.stats["dropped:impossible cell id"] += 1
            return None
        if t != tech:
            self.stats["corrected:rat"] += 1
        return t

    def serve(self, slot, c):
        """c is the serving cell from now on."""
        slot.cur, slot.cur_t = c, self._t
        slot.net = self.net_of(c) or slot.net

    def in_net(self, slot, x):
        """x names the network that the phone is in. That counts even if the cell named with it cannot be used."""
        slot.net = x and self.net_in(x) or slot.net

    def recent(self, t):
        """Does what was said at the time t still hold for the packet being decoded?"""
        return t is None or self._t is None or -DISORDER_S <= self._t - t <= CELL_MAX_AGE_S

    def serving(self, slot):
        """The serving cell, None when it was not named recently enough to attach a message to it that does not name one: the log
        can have a gap of days, and the phone is somewhere else then."""
        return slot.cur if slot.cur and self.recent(slot.cur_t) else None

    def orphan(self, what):
        """An alert-worthy packet without a serving cell or a network: no row can be written, but it is counted."""
        self.stats["dropped:" + what + " without a cell"] += 1

    def nameless(self, r):
        """A row for whose cell nobody named the network is left out. An alert counts like one without a cell."""
        what = {"reject": "reject", "silent_sms": "silent SMS", "cipher": "missing encryption"}.get(r["event"])
        if what and r["cipher"] != "enciphered":
            self.orphan(what)
        else:
            self.stats["dropped:no identity"] += 1

    def no_cell_cipher(self, enciphered):
        """Nothing is lost when a SIM without a cell reports that encryption is on: the empty second SIM of a phone does so."""
        if enciphered:
            self.stats["enciphered without a cell"] += 1
        else:
            self.orphan("missing encryption")

    def learn(self, slot, c):
        net, k = self.net_of(c), (c["tech"], c["cid"])
        if net and c["cid"]:
            first, last = self.area_of(k, net, 0), c["area"] if c.get("area") is not None else self.area_of(k, net)
            self.ident.setdefault(k, {})[net] = (last if first is None else first, last)
            slot.names[k] = (slot.names.get(k, (net,))[0], net)
            c["area"] = last

    def area_of(self, k, net, which=-1):
        """The area a cell was seen in: the last one (-1) or the first one (0)."""
        return self.ident.get(k, {}).get(net, (None,))[which]

    def named(self, names, k, which=-1):
        """The network of a cell id that came without one: the one under which the same SIM (names) saw it last (-1) or first (0),
        otherwise the only one known."""
        nets = self.ident.get(k, ())
        return names[k][which] if k in names else next(iter(nets)) if len(nets) == 1 else None

    def alike(self, a, b):
        """Are a (or None) and b the same cell, as far as the messages tell? Not when their networks or physical ids are known and differ."""
        return a is not None and (a["tech"], a["cid"]) == (b["tech"], b["cid"]) and fits(self.net_of(a), self.net_of(b)) and fits(a.get("pci"), b.get("pci"))

    def complete(self, c, slot):
        """Fill PLMN / TAC / PCI / ARFCN / bandwidth of a partial identity from what is already known about that cell."""
        k, cur = (c["tech"], c["cid"]), self.serving(slot)
        if c.get("mcc") is None:
            net = self.named(slot.names, k)
            if net:
                c["mcc"], c["mnc"] = net
            elif slot.net:
                c["mcc"], c["mnc"] = slot.net
                c["guess"] = True      # the phone may be camped on a cell of another network: a cell-info message overrides this
        if c.get("area") is None:
            c["area"] = self.area_of(k, self.net_of(c))
        if self.alike(cur, c):
            for f in ("pci", "arfcn", "bw", "area"):
                if c.get(f) is None:
                    c[f] = cur.get(f)
        return c

    # -- records
    def packet(self, ts, cat, direction, rec):
        """One record of ari_read() or qmi_read() (see read_packet()). direction: the word in front of an ARI packet in the log
        line; a QMI packet says itself what it is."""
        d = parse_ts(ts)
        try:
            self._t = d.timestamp() if d is not None else None
        except (OverflowError, OSError, ValueError):
            self._t = None
        if self._t is not None and (self.now is None or self._t > self.now):
            self.now = self._t
        kind, qmi, sim = rec["kind"], rec["proto"] == "qmi", rec["sim"] or 0
        self.stats[f"qmi:{rec['label']}" if qmi else f"pkt:{cat}:{rec['label']} {kind}"] += 1
        if rec["truncated"]:
            self.stats["truncated"] += 1
        if kind == "failed":
            self.stats[rec["proto"] + ":failed replies"] += 1
        if not used(rec) or (direction == "req" and not qmi):      # a question of the phone states nothing
            return
        slot = self.slots[sim if 0 <= sim < MAX_SIM else -1]      # one state for whatever has no usable SIM number
        if None not in (self._t, slot.heard) and self._t - slot.heard > SILENCE_S:
            slot.lasting, slot.in_system = [], []
        slot.heard = self._t
        getattr(self, "_on_" + kind)(ts, rec, slot)

    def usable(self, x):
        """Has this cell of a record an identity: a possible network and a possible cell id?"""
        return x["tech"] in RATS and self.plmn(x)[0] is not None and x["cell"] is not None and 0 < x["cell"] < CID_LIMIT[x["tech"]]

    @staticmethod
    def plmn(x):
        """Any MCC is taken, not only the 200..799 of countries: 001 is the test network that base station software comes
        configured with (srsRAN, OpenBTS, OpenAirInterface), exactly what must not be skipped here, and 901/999 are
        international and private networks. MNC 00 is a real network code (460-00 serves hundreds of millions of phones)."""
        mcc, mnc = x["mcc"], x["mnc"]
        return (mcc, mnc) if mcc is not None and mnc is not None and 0 < mcc <= 999 and 0 <= mnc <= 999 else (None, None)

    def net_in(self, x):
        """The network that a record or one of its cells names, or None."""
        return self.plmn(x) if self.plmn(x)[0] is not None else None

    def own(self, x, cid, tech=None, **k):
        """A cell of a record → the dict this class works with. tech: the corrected one, which also decides which area code counts."""
        tech = tech or x["tech"]
        mcc, mnc = self.plmn(x)
        return dict(tech=tech, mcc=mcc, mnc=mnc, area=x["tac"] if tech in ("4G", "5G") else x["lac"], cid=cid, pci=x["pci"], arfcn=x["channel"], bw=x["bandwidthMHz"], **k)

    def whole(self, slot, x):
        """The cell id. Several messages have only 32 bits for the 36-bit 5G cell id. They count only for a cell of the same network
        (if the message names one) whose whole id is known."""
        cid, cur = x["cell"], self.serving(slot)
        if not cid or not x["cellPart"]:
            return cid
        net = self.net_in(x)
        if cur and cur["tech"] == "5G" and cur["cid"] & 0xFFFFFFFF == cid and fits(self.net_of(cur), net):
            return cur["cid"]
        known = [i for i in self.nr32.get(cid, ()) if self.is_tied("5G", i, net)]
        if len(known) == 1:
            return known[0]
        self.stats["dropped:5G cell id cut to 32 bits"] += 1
        return None

    @staticmethod
    def neighbours(rec, x):
        """How many neighbours a record names. The lists often repeat the serving cell x: that one is not a neighbour. A channel known
        in 16 bits only is compared in 16 bits.
        "" = unknown. Always so for a packet cut by the log: the record does not say which part is missing, and a list that is too short
        would point to a false cell. A whole packet without a neighbour is unknown too, on purpose: an idle phone with a good signal
        may measure none (3GPP TS 36.304; about one in five cell lists of our recordings), so "none" says nothing about the network."""
        def same(n):
            a, b, cut = n["channel"], x["channel"], n.get("channelPart") or x["channelPart"]
            return n["tech"] == x["tech"] and n["pci"] is not None and n["pci"] == x["pci"] and (fits(a, b) or bool(cut) and a % 65536 == b % 65536)
        return "" if rec["truncated"] else sum(not same(n) for n in rec["neighbours"]) or ""

    def seen(self, ts, c, slot, neighbors="", cipher="", tied=True):
        """The serving cell a message names. What the message leaves out is filled in from what is known about the cell."""
        c = self.complete(c, slot)
        if not c.get("mcc"):
            return
        if tied:
            self.tie(c)
        self.learn(slot, c)
        self.serve(slot, c)
        self.emit(ts, c, "cell", cipher=cipher, neighbors=neighbors, slot=slot)

    def _on_cells(self, ts, rec, slot):
        # with 5G added to an LTE cell, the 5G cell may have no identity of its own: the LTE cell is the serving one then
        x = next((x for t in RATS for x in rec["cells"] if x["tech"] == t and self.usable(x)), None)
        self.in_net(slot, x or next(filter(self.net_in, rec["cells"]), None))
        if x is None:
            if rec["cells"]:
                self.stats["dropped:cell location without a usable cell"] += 1
            return
        cid = self.whole(slot, x)
        if not cid:
            return
        c, cur, nb = self.own(x, cid), self.serving(slot), self.neighbours(rec, x)
        if x["channelPart"] and self.alike(cur, c) and cur.get("arfcn") and cur["arfcn"] & 0xFFFF == c["arfcn"]:
            c["arfcn"] = cur["arfcn"]                                         # 16 bits cannot hold the channels of band 66 and up
        dbm = self.dbm(x["dbm"])
        if dbm is not None:
            slot.sig = (dbm, parse_ts(ts), c["tech"], c)
        if rec["proto"] == "qmi":
            self.seen(ts, c, slot, neighbors=nb)
        else:                                      # an ARI cell list says all there is to say about its cell
            self.learn(slot, c)
            self.tie(c)
            self.serve(slot, c)
            self.emit(ts, c, "cell", neighbors=nb, slot=slot)

    def _on_cellUpdate(self, ts, rec, slot):
        x = rec["cell"]
        self.in_net(slot, x)
        cid = self.whole(slot, x) if x["tech"] in RATS and self.plmn(x)[0] is not None else None
        tech = self.loose(x["tech"], cid, self.net_in(x)) if cid else None
        if tech:
            self.seen(ts, self.own(x, cid, tech, loose=True), slot, tied=False)

    def _on_currentCell(self, ts, rec, slot):
        x, cur = rec["cell"], self.serving(slot)
        self.in_net(slot, x)
        tech = x["tech"] or (cur["tech"] if cur else None)
        cid = self.whole(slot, x) if tech in RATS else None
        tech = self.loose(tech, cid, self.net_in(x)) if cid else None
        if tech:
            self.seen(ts, self.own(x, cid, tech, loose=True), slot, tied=False)

    @staticmethod
    def dbm(v):
        """A received power in whole dBm, None when it is not a possible one (TS 38.133 begins at -156)."""
        v = int(v - 0.5) if v is not None else None
        return v if v is not None and -156 <= v <= -30 else None

    def _on_signal(self, ts, rec, slot):
        cur, power = self.serving(slot), rec["power"]
        tech = rec["tech"] or (cur["tech"] if cur else None)
        dbm = self.dbm(power.get(tech))
        sc = next((x for x in rec["cells"] if x["tech"] == tech and tech in RATS and x["pci"] is not None and x["cell"] and 0 < x["cell"] < CID_LIMIT[tech]), None)
        cid = self.whole(slot, sc) if sc else None
        self.stats[f"signal:{tech}:{'not measured' if dbm is None else dbm}"] += 1
        # a still-unknown PLMN / TAC is back-filled in finish() once a cell-info message names this cell
        c = self.complete(self.own(sc, cid), slot) if cid else None
        if dbm is not None:
            slot.sig = (dbm, parse_ts(ts), tech, c)
        elif tech is None and power:
            slot.sig = None                        # a newer sample, but nobody knows for which RAT
        if c:
            self.tie(c)
            self.serve(slot, c)
            self.emit(ts, c, "cell", slot=slot)
        elif dbm is not None and tech in ("2G", "3G") and cur and cur["tech"] == tech:
            # where the ARI message keeps a GSM / UMTS cell is unknown, so the sample counts for the serving cell of the same
            # RAT. Unverified: there is no 2G/3G cell in the captures.
            self.emit(ts, cur, "cell", slot=slot)

    def _on_signals(self, ts, rec, slot):
        sig = {k: self.dbm(v) for k, v in rec["power"].items() if k in RATS and self.dbm(v) is not None}
        if not sig:
            return
        cur = self.serving(slot)
        # With 5G as an addition to LTE both are reported: the value for the RAT of the serving cell counts
        tech = cur["tech"] if cur and cur["tech"] in sig else next(k for k in RATS if k in sig)
        slot.sig = (sig[tech], parse_ts(ts), tech, None)
        if cur and tech == cur["tech"]:
            self.emit(ts, cur, "cell", slot=slot)
        else:
            self.stats["qmi:signal without a serving cell of that RAT"] += 1

    def _on_connection(self, ts, rec, slot):
        if rec["connected"] is not None:
            slot.connected, slot.connected_t = rec["connected"], self._t
            self.stats[f"radio_connected:{int(slot.connected)}"] += 1

    def _on_security(self, ts, rec, slot):
        """Whether traffic is enciphered. It says something about a cell only during a connection: a SIM without service, which has
        no connection at all, reports "enciphered" as well. A connection state that is too old is none."""
        enc, conn, c = rec["enciphered"], rec["connected"], self.serving(slot)
        if rec["about"] == "connection":
            self.stats[f"conninfo:connected={conn}/enciphered={enc}"] += 1
        elif conn is None and self.recent(slot.connected_t):
            conn = slot.connected
        if enc is None:
            return
        if not conn:
            self.stats["security:no connection, or not known (ignored)"] += 1
        elif not c:
            self.no_cell_cipher(enc)
        elif not enc:
            self.emit(ts, c, "cipher", cipher=NULL_CIPHER.get(c["tech"], "NONE"), slot=slot)
        else:
            # from the data status a plain cell row that carries the cipher value: the app shows "enciphered" as no proof, gives
            # no points for it, and the timeline does not draw it as a suspicious packet
            self.emit(ts, c, "cipher" if rec["about"] == "connection" else "cell", cipher="enciphered", slot=slot)

    def _on_registration(self, ts, rec, slot):
        mcc, mnc = self.plmn(rec)
        if mcc is not None and rec["registered"] is not False:
            slot.net = (mcc, mnc)
        if rec["state"] is not None:
            self.stats[f"{rec['proto']}:registration: {rec['state']}"] += 1
        for dom in ("cs", "ps"):
            if rec[dom]:
                self._domain(ts, rec, slot, dom.upper(), rec[dom]["state"], rec[dom]["reject"])
        x = rec["cell"]
        if x and x["tech"] in RATS and self.plmn(x)[0] is not None and x["cell"]:
            cid = self.whole(slot, x)
            # the radio interface and the cell id are separate fields: a handover may update one before the other
            tech = self.loose(x["tech"], cid, self.net_in(x)) if cid else None
            if tech:
                self.seen(ts, dict(self.own(x, cid, tech, loose=True), pci=x["pci"] if tech == "3G" else None), slot, tied=False)

    # -- rejects
    # One refusal is told by several messages, some of them again and again. What makes it one reject: domain, technology, network and
    # cause. The state of the registration is no part of it.
    @staticmethod
    def same_reject(a, b):
        """Do these two tell the same reject? What only one of them says is no difference. Of the cause the network's number counts if
        both have it, otherwise the modem's name for it."""
        return all(fits(a[f], b[f]) for f in ("tech", "net", "cause" if a["cause"] and b["cause"] else "name"))

    @staticmethod
    def tech_in(rec):
        """The technology that a record names. "other" is a number that no list explains, or one for several technologies: unknown."""
        return None if rec["tech"] == "other" else rec["tech"]

    def reject_of(self, domain, tech, place, cause, name=None):
        """A reject as the lists of a Slot keep it. place: what names the network; t: time of its row; row: is there one? lost: is it
        counted as one without a row? areas: where the phone was when it was told"""
        return dict(domain=domain, tech=tech, net=self.net_in(place), cause=cause, name=name, t=self._t, row=False, lost=False, areas=set())

    def anew(self, slot, x, at, marked=False):
        """Has a reject that is not over to be told now? Yes, if it has no row yet. Otherwise if the modem marks it as new or the phone has
        come to another area since, and the last row is not just a moment old. at: (technology, network, area) as the message says it; the
        serving cell counts only if that is incomplete, because the log can name the refusing cell after its reject. At most one row for an
        area: a phone at the border of two goes to and fro. The areas of two technologies cannot be compared."""
        if x["row"] and (None in (self._t, x["t"]) or self._t - x["t"] < SAME_REJECT_S):
            return False
        c = self.serving(slot)
        here = (c["tech"], self.net_of(c), c.get("area")) if c and None in at else at
        moved = None not in here and here not in x["areas"] and any(a[0] == here[0] for a in x["areas"])
        if None not in here:
            x["areas"].add(here)
        return not x["row"] or marked or moved

    def refuse(self, ts, slot, x, c, text):
        """The row of the reject x by the cell c. Without even a network there is none: then it is counted, until a later message names the network."""
        if c:
            self.emit(ts, c, "reject", reject=text, slot=slot)
            if x["lost"]:
                self.stats["dropped:reject without a cell"] -= 1
            x.update(row=True, lost=False, t=self._t)
        elif not x["lost"]:
            x["lost"] = True
            self.orphan("reject")

    @staticmethod
    def keep(rejects, new, old=None):
        """Put a reject into one of these lists, or add to an old one what it did not say."""
        if old is None:
            rejects.append(new)
            del rejects[:-MOST_REJECTS]
            return new
        old.update({f: v for f, v in new.items() if old[f] is None})
        return old

    def refusing(self, slot, tech=None, mcc=None, mnc=None, area=None):
        """The cell that a reject or a silent SMS counts for: the serving cell, if it was named recently and what the message says of technology, network
        and area fits it. Otherwise the refusing cell is not named (pairing its area with the old cell id would invent one), only its
        network is known: if the message does not say it, the one named last. None: not even that."""
        c = self.serving(slot)
        if c and self.net_of(c) is None and slot.net:              # named without its network: a guess, as in complete(), but the newest one
            c = dict(c, mcc=slot.net[0], mnc=slot.net[1], guess=True)
        if c and fits(tech, c["tech"]) and (None in (mcc, c.get("mcc")) or (mcc, mnc) == (c["mcc"], c["mnc"])) and fits(area, c.get("area")):
            if mcc is not None and self.net_of(c) is None:         # the serving cell's network is not known yet: see _fill()
                c = dict(c, mcc=mcc, mnc=mnc, guess=True, by=(mcc, mnc))
            return dict(c, area=area) if c.get("area") is None and area is not None else c
        if mcc is None:
            mcc, mnc = (c["mcc"], c["mnc"]) if c and c.get("mcc") else slot.net or (None, None)
        return self.nowhere(tech, mcc, mnc, area) if mcc is not None else None

    @staticmethod
    def nowhere(tech, mcc, mnc, area=None):
        """The network is known, the cell is not (id 0)."""
        return dict(tech=tech or "?", mcc=mcc, mnc=mnc, area=area, cid=0, pci=None, arfcn=None, bw=None)

    @staticmethod
    def cause_name(r):
        """The cause of a reject for the statistics: its name, or the number that the network gave."""
        return r["code"] or (str(r["cause3gpp"]) if r["cause3gpp"] is not None else "none" if r["by"] == "none" else "unknown")

    @staticmethod
    def cause_text(cause):
        return f"#{cause} {CAUSE_3GPP.get(cause, 'see 3GPP TS 24.301')}"

    @staticmethod
    def reported_cause(r):
        """The cause number of a QMI reject that is worth a report, or None. The reader does not say whose a number is that stands
        in no list of causes; the network gave it all the same, and a false one may well give an odd number."""
        if r["by"] == "phone":
            return PHONE_REFUSES.get(r["code"])
        if r["by"] is None and (r["code"] or "").isdigit():
            return int(r["code"])
        return r["cause3gpp"] if r["by"] == "network" else None

    def _domain(self, ts, rec, slot, dom, state, r):
        """ARI: the state of one registration (CS, PS) and the reject r in it. A reject lasts until a message says "normal service" or "no
        reject" for the domain; what the phone tries in between does not end it. While it lasts it counts again only if anew() says so."""
        if state is not None:
            self.stats[f"reg_status:{state}"] += 1
        if r:
            self.stats[f"reg_cause:{self.cause_name(r)}"] += 1
        phone = r and r["by"] == "phone"
        cause = r and (PHONE_REFUSES.get(r["code"]) if phone else r["cause3gpp"])
        # failed authentication and security count whoever gave up: a false cell cannot pass them
        if not r or r["by"] != "network" and r["code"] != "AUTH_FAILURE" and not (phone and cause):      # no reject to report
            if state == "normal service" or r and r["by"] == "none":
                slot.lasting = [x for x in slot.lasting if x["domain"] != dom]
            return
        place, tech = r["place"] or rec, self.tech_in(rec)
        # the names of the phone's own causes come from the number; the modem's word for all of them is "authentication failure"
        new = self.reject_of(dom, tech, place, cause, "AUTH_FAILURE" if phone and cause else r["code"])
        old = next((x for x in reversed(slot.lasting) if x["domain"] == dom and self.same_reject(x, new)), None)
        if state == "normal service":              # with a reject beside it, all the same: the others are over
            slot.lasting = [x for x in slot.lasting if x["domain"] != dom or x is old]
        x = self.keep(slot.lasting, new, old)
        if self.anew(slot, x, (tech, new["net"], place.get("area")), r["isNew"]):      # not the same reject, reported again with the other domain's news or to a question
            # the network's own number says more than the modem's word for it
            what = f"{self.cause_text(cause)} (" if cause else f"{r['cause'] or 'cause unknown'} (ARI {self.cause_name(r)}, "
            self.refuse(ts, slot, x, self.refusing(slot, tech, *self.plmn(place), place.get("area")),
                        f"{dom} registration reject{' by the phone' if phone and cause else ''}: {what}{state or 'status unknown'})")

    def _on_rrcReject(self, ts, rec, slot):
        c, cause = self.refusing(slot), rec["cause"]
        if c:
            self.emit(ts, c, "reject", reject="RRC connection reject" + (f" (rrc cause 0x{cause & 0xFFFFFFFF:X})" if cause is not None else ""), slot=slot)
        else:
            self.orphan("reject")

    def _on_sms(self, ts, rec, slot):
        pid, c = rec["pid"], self.refusing(slot)               # no recent cell: the message is told all the same, with the network alone
        self.stats[f"sms_pid:{pid if pid is None else hex(pid)}"] += 1
        if pid == SILENT_PID and c:
            self.emit(ts, c, "silent_sms", slot=slot)
        elif pid == SILENT_PID:
            self.orphan("silent SMS")

    def _on_service(self, ts, rec, slot):
        """System Info. It repeats a reject until that is over: only a change of technology, domain, network or cause is a new one, and what
        is no longer in it is over. anew() says when an old one is told again."""
        named, rejects = None, []
        for x in rec["systems"]:
            tech, r = x["tech"], x["reject"]
            mcc, mnc = self.plmn(x)
            if x["service"] is not False and not named:
                self.in_net(slot, x)
            if tech in RATS and x["service"] is not False and not named and mcc is not None and x["cell"]:
                cid = self.whole(slot, x)
                if cid and cid < CID_LIMIT[tech]:
                    named, domains = x, x["cipherDomains"]
                    if domains:
                        self.stats[f"qmi:{tech} cipher domain {domains}"] += 1
                    # The domains with ciphering on. None is counted but not reported as a null cipher: an idle phone has
                    # that value too, and no message here says whether there is a connection.
                    self.seen(ts, self.own(x, cid), slot, cipher="enciphered" if domains and domains != "none" else "")
            cause = r and self.reported_cause(r)
            if cause:
                new, area = self.reject_of(r["domain"], tech, x, cause), x["tac"] if tech in ("4G", "5G") else x["lac"]
                old = next((o for o in slot.in_system if o["domain"] == r["domain"] and self.same_reject(o, new)), None)
                y = self.keep([], new, old)
                c = slot.cur if named is x else self.nowhere(tech, mcc, mnc, area) if mcc is not None else self.refusing(slot, tech, area=area)
                if c and c.get("mcc") is not None and self.anew(slot, y, (tech, new["net"], area)) or not old:
                    # an old one is told again as one of now, so that the other messages can join it
                    slot.told, slot.in_system = ([o for o in rejects_ if o is not y] for rejects_ in (slot.told, slot.in_system))
                    y = self._reject(ts, slot, "system info", dict(y, t=self._t, row=False), r, c)
                rejects.append(y)
        # a message cut by the log does not say that the others are over: their part may be missing
        slot.in_system = (rejects + [o for o in slot.in_system if o not in rejects])[:MOST_REJECTS] if rec["truncated"] else rejects

    def _on_reject(self, ts, rec, slot):
        r, tech, src = rec["reject"], self.tech_in(rec), "event report" if rec["label"].startswith("3/0x0002") else "network reject"
        self._reject(ts, slot, src, self.reject_of(r["domain"], tech, rec, self.reported_cause(r)), r, self.refusing(slot, tech, *self.plmn(rec)))

    def _reject(self, ts, slot, src, new, r, c):
        """A reject of a Qualcomm modem. Event Report, Network Reject and System Info can all tell the same one, within moments. The first
        makes the row, even if a later one says more: a row that has gone out live cannot be changed. → the reject as it is remembered"""
        self.stats[f"qmi:{src} cause {self.cause_name(r)}"] += 1
        if not new["cause"]:
            return new
        def joins(x):                              # "CS+PS" holds both "CS" and "PS"
            a, b = x["domain"], new["domain"]
            return src not in x["by"] and (None in (a, b) or a in b or b in a) and self.same_reject(x, new)
        slot.told = [x for x in slot.told if None not in (x["t"], self._t) and abs(self._t - x["t"]) <= SAME_REJECT_S]
        old = next(filter(joins, slot.told), None)
        x = self.keep(slot.told, dict(new, by=set()), old)
        x["by"].add(src)
        if old:                                    # the two are one from now on
            x["areas"] |= new["areas"]
            if new["lost"]:
                self.stats["dropped:reject without a cell"] -= 1
        if x["row"]:
            self.stats["qmi:reject reported by two messages"] += 1
        else:
            self.refuse(ts, slot, x, c if c and c.get("mcc") is not None else None, f"{r['domain'] or 'Network'} reject{' by the phone' if r['by'] == 'phone' else ''}: {self.cause_text(new['cause'])}")
        return x


# ---------------------------------------------------------------- CSV plumbing

def norm_ts(s):
    s = (s or "").strip()
    if re.fullmatch(r"\d{16,19}", s):                 # nanoseconds since 1970, as in CellGuard's export
        return dt.datetime.fromtimestamp(int(s) / 1e9, dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return s


def col(fields, *names):
    low = {f.lower().strip(): f for f in fields}
    for n in names:
        if n.lower() in low:
            return low[n.lower()]
    return None


WIRELESS_UID = "25"      # _wireless, CommCenter's user; an installed app runs as 501 and cannot choose another


def is_telephony(proc, sub, cat, uid=None):
    """Subsystem, category and the name of an executable are whatever an app likes, the user id is noted by the system.
    uid None: the table has no such column (the rows that --filtered wrote were checked when it wrote them)."""
    if uid is not None and uid.strip() != WIRELESS_UID:
        return False
    return proc.rpartition("/")[2] == "CommCenter" or sub.startswith("com.apple.telephony") or cat.startswith("ARI") or is_qmi(cat)


def run(paths, out_path, filtered_path=None, samples=0, dump_path=None, packets_path=None):
    out = open(out_path, "w", newline="", encoding="utf-8")
    dump = open(dump_path, "w", encoding="utf-8") if dump_path else None
    filt = None
    if filtered_path:
        filt = open(filtered_path, "w", newline="", encoding="utf-8")
        fw = csv.writer(filt)
        fw.writerow(["Timestamp", "Process", "Subsystem", "Category", "Message"])
    dec = Decoder(out)
    sample_buf = defaultdict(list)
    n_rows = n_tel = n_bin = n_qmi = n_private = n_bad = n_dup = 0
    packets = []                   # (time, order in the input, timestamp, category, direction or QMI log line, payload, message start)
    last_t = 0.0
    for p in paths:
        with open(p, newline="", encoding="utf-8", errors="replace") as f:
            r = csv.DictReader(f)
            fields = r.fieldnames or []
            c_ts, c_sub, c_cat, c_proc, c_msg = (col(fields, "Timestamp", "timestamp", "time"), col(fields, "Subsystem", "subsystem"),
                                                 col(fields, "Category", "category"), col(fields, "Process", "process"), col(fields, "Message", "message"))
            c_uid = col(fields, "EUID")
            if not c_msg or not c_cat:
                sys.exit(f"{p}: need at least Category and Message columns (got {fields})")
            for row in r:
                n_rows += 1
                proc, sub, cat, msg = (row.get(c_proc) or "" if c_proc else ""), (row.get(c_sub) or "" if c_sub else ""), row.get(c_cat) or "", row.get(c_msg) or ""
                if not is_telephony(proc, sub, cat, (row.get(c_uid) or "") if c_uid else None):
                    continue
                n_tel += 1
                ts = norm_ts(row.get(c_ts) if c_ts else "")
                if filt:
                    fw.writerow([ts, proc, sub, cat, msg])
                qmi = is_qmi(cat, msg)
                if not (qmi or cat.startswith("ARI")) or "Bin=" not in msg:
                    continue
                direction, m2 = bin_text(msg, qmi)
                if not m2:
                    n_private += "<private>" in msg
                    continue
                d = parse_ts(ts)
                try:
                    last_t = d.timestamp() if d is not None else last_t      # an unreadable timestamp keeps its place in the file
                except (OverflowError, OSError, ValueError):
                    pass
                packets.append((last_t, len(packets), ts, cat, direction, m2, msg[:400] if samples else ""))
    # Time order (the sort is stable: packets of the same millisecond keep their order in the file), each log entry once.
    packets.sort(key=lambda x: (x[0], x[1]))
    seen = set()
    raw_out = open(packets_path, "w", encoding="utf-8", opener=lambda f, fl: os.open(f, fl, 0o600)) if packets_path else None
    for pt, _i, ts, cat, direction, m2, head in packets:
        key = (ts, cat, direction, m2)
        if key in seen:
            n_dup += 1
            continue
        seen.add(key)
        n_bin += 1
        qmi = is_qmi(cat, direction)
        n_qmi += qmi
        try:
            raw = bin_bytes(m2)
            if raw_out:
                raw_out.write(json.dumps({"t": pt * 1000, "c": cat, "m": direction, "d": [base64.b64encode(raw).decode()]}) + "\n")
        except ValueError as e:                    # no base64
            n_bad += 1
            dec.stats["bad:" + str(e)[:40]] += 1
            continue
        rec = read_packet(raw, qmi, direction)
        if rec["kind"] == "error":                 # malformed packets are counted, not fatal
            n_bad += 1
            dec.stats["bad:" + rec["error"]] += 1
            continue
        if samples and len(sample_buf[cat]) < samples:
            sample_buf[cat].append((ts, head, rec, raw))
        if dump:
            dump.write(" ".join([ts, cat] + ([f"sim={rec['sim']}"] + qmi_dump(raw) if qmi else [direction] + ari_dump(raw))) + "\n")
        try:
            dec.packet(ts, cat, direction, rec)
        except Exception as e:  # noqa: BLE001 - a packet the decoder cannot handle is counted, not fatal
            n_bad += 1
            dec.stats["bad:decode " + type(e).__name__] += 1
    n_out = dec.finish()
    out.close()
    if raw_out:
        raw_out.close()
    if filt:
        filt.close()
    if dump:
        dump.close()
    print(f"rows read: {n_rows}; telephony rows: {n_tel}; ARI packets: {n_bin - n_qmi}; QMI packets: {n_qmi} (bad: {n_bad}, truncated: {dec.stats['truncated']}, <private>: {n_private}, logged twice: {n_dup}); cells.csv rows: {n_out}", file=sys.stderr)
    if n_qmi:
        print("QMI packets (Qualcomm modem): the decoder for these has never been checked against a real capture. Compare the result with another source.", file=sys.stderr)
    if n_private and not n_bin:
        print("All packet payloads are <private>: the Baseband for iOS profile was not active when this sysdiagnose was captured.", file=sys.stderr)
    for k in sorted(dec.stats):
        if k.startswith(("event:", "reg_status:", "reg_cause:", "sms_pid:", "signal:", "bad:", "radio_connected:", "conninfo:", "security:", "dropped:", "corrected:", "enciphered without", "qmi:", "ari:")):
            print(f"  {k} = {dec.stats[k]}", file=sys.stderr)
    top = sorted((k for k in dec.stats if k.startswith("pkt:")), key=lambda k: -dec.stats[k])[:40]
    for k in top:
        print(f"  {dec.stats[k]:6d}  {k[4:]}", file=sys.stderr)
    if samples:
        print("\n=== representative packets (timestamp, category, message prefix, record, elements) ===", file=sys.stderr)
        for cat in sorted(sample_buf):
            for ts, msg, rec, raw in sample_buf[cat]:
                said = {k: v for k, v in rec.items() if k not in ("proto", "label") and v is not None and v is not False}
                print(f"\n[{cat}] {ts}\n  msg: {msg}\n  rec: {json.dumps(said)}", file=sys.stderr)
                for x in qmi_dump(raw) if rec["proto"] == "qmi" else ari_dump(raw):
                    print(f"  {x[:120]}{'…' if len(x) > 120 else ''}", file=sys.stderr)
    return dec


# BEGIN packet writer: ARI
def _ari_packet_writer():
    # Made-up ARI packets for tests and the demo mode. All identities are invented, nothing comes from a capture. Layouts from the same sources
    # as the packet reader: aristoteles (MIT licence, Copyright (c) 2021 Tobias Kröll), 3GPP documents, measurements of this project.
    # Shares no code or table with the reader, so that each can check the other.
    import struct

    pack = struct.pack

    def u32(number):
        return pack('<I', number)

    # parts: number -> data. Head of a packet: ari.lua:280-420, head of a part: ari.lua:85-165
    def packet(group, message, sequence, transaction, parts):
        body = b''.join(bytes((number << 1 & 255, number >> 7 | 32, len(data) << 2 & 255, len(data) >> 6)) + data
                        for number, data in sorted(parts.items()))
        return b'\xde\xc0\x7e\xab' + bytes((
            group << 3 & 255, group >> 5 | sequence << 1 & 254,
            sequence >> 7 & 1 | len(body) << 1 & 254, len(body) >> 7,
            sequence >> 8 & 7 | message << 6 & 192, message >> 2,
            transaction << 1 & 255, transaction >> 7)) + body

    def network(mcc, mnc, three_digits):
        return pack('<HHI', mcc, mnc, three_digits)

    def registration(sequence, ps_status, ps_cause, ps_new, ps_internal):  # 7/769: 4G, network 262-01
        parts = {1: 0, 2: 0, 3: 17, 4: 255, 5: ps_status, 6: ps_cause, 7: 255, 8: 0, 11: 100 + 3, 12: 0, 13: 0, 16: 0, 17: ps_new, 19: 1,
                 20: 1, 25: 1, 26: ps_internal}
        return packet(7, 769, sequence, 0, {**{n: u32(v) for n, v in parts.items()}, 10: network(262, 1, 0) + u32(3)})

    # 9/519 with all parts of iOS 27, 4815 bytes. Empty parts by their lengths, then what is there
    def cell_info(sequence, filled):
        lengths = {3: 8, 4: 1, 5: 1, 6: 1, 7: 4, 8: 1, 9: 4, 10: 28, 11: 1, 12: 4, 13: 24, 14: 1, 15: 4, 16: 32, 17: 1, 18: 4, 19: 256,
                   20: 1, 21: 4, 22: 128, 23: 1, 24: 4, 25: 256, 26: 1, 27: 4, 28: 28, 29: 1, 30: 4, 31: 256, 51: 384, 52: 36,
                   53: 4, 54: 104, 55: 4, 56: 768, 57: 52, 58: 768, 59: 120, 60: 1024, 61: 136, 62: 168}
        parts = {n: filled.get(n, b'').ljust(length, b'\0') for n, length in lengths.items()}
        return packet(9, 519, sequence, sequence + 7, {**filled, **parts, 1: u32(0)})

    def lte_cell(mcc, mnc, band, area, cell, channel, pci, blocks, near):  # near: channel, physical id, strength index, quality index
        head = pack('<HHHHII', 0, mcc, mnc, band, area, cell)
        new = head + pack('<IIIIBB', channel, pci, 0, 0, blocks, 3)
        return {14: b'\1', 15: u32(1), 16: head + pack('<HHIIB', channel & 0xFFFF, pci, 0, 0, blocks), 52: new, 57: new,
                23: b'\1', 24: u32(len(near)), 25: b''.join(pack('<HHHH', c & 0xFFFF, i, s, q) for c, i, s, q in near),
                51: b''.join(pack('<IHHHH', c, i, s, q, 0) for c, i, s, q in near),
                58: b''.join(pack('<IHHH6xII', c, i, s, q, blocks, 3) for c, i, s, q in near)}

    def nr_cell(mcc, mnc, band, area, cell, channel, pci, mhz, raster, near):
        old = pack('<IHHIIQIIIIIII', 0, mcc, mnc, band, area, cell, channel, pci, 0, 0, mhz, 1, raster)
        new = old + pack('<IHH', 0, 1, 23)
        return {53: u32(1), 54: old, 59: new, 61: new + u32(1) + u32(1), 62: new + u32(1) + u32(1),
                55: u32(len(near)), 56: b''.join(pack('<IHHHHIII', c, i, s, q, 0, 1, 1, mhz) for c, i, s, q in near),
                60: b''.join(pack('<IHHHHIIIIBBH', c, i, s, q, 0, 1, 1, mhz, 0, 1, 3, 0) for c, i, s, q in near)}

    # 9/772; at: where the serving cell stands in part 9, everything else there is "not available"
    def signal(sequence, technology, strength, strength_max, quality, quality_max, at, cell):
        block = b'\xff' * at + cell
        return packet(9, 772, sequence, 0, {1: u32(0), 2: bytes((strength,)), 3: bytes((quality,)), 4: u32(strength_max), 5: u32(quality_max),
                                            6: u32(technology), 9: block.ljust(72, b'\xff'), 10: u32(0)})

    def cell_change(sequence, mcc, mnc, band, area, cell):  # 9/769 to 5G
        parts = {n: u32(0) for n in (1, 5, 6, 7, 8, 9, 11, 12, 15, 18, 19, 22, 25)}
        parts.update({2: network(mcc, mnc, 1), 3: u32(cell & 0xFFFFFFFF), 4: b'\xff\xff', 10: b'\xff', 13: u32(8), 14: u32(284 + band),
                      16: b'\xff\xff', 17: u32(2), 23: pack('<Q', cell), 24: u32(area)})
        return packet(9, 769, sequence, 0, parts)

    # 4/769, TS 23.040 9.2.2.1: SMS-DELIVER of type 0 from a made-up short number, no text
    def silent_sms(sequence):
        centre = bytes.fromhex('91000000000000')  # invented: zeros
        # type, sender 12345 (5 digits), TP-PID 40, coding, time, text length 0
        tpdu = bytes.fromhex('00' '05812143f5' '40' '00' '62101000000000' '00')
        message = bytes((len(centre),)) + centre + tpdu
        part5 = (u32(3) + bytes((len(message),)) + message).ljust(184, b'\0')
        return packet(4, 769, sequence, 0, {1: u32(0), 2: b'\1', 3: u32(0), 4: b'\0\0', 5: part5, 6: u32(1), 7: b'\0', 8: u32(0)})

    def ari_demo():
        nr = nr_cell(310, 260, 77, 3100001, 9123456789, 650016, 311, 80, 8070,
                     [(650016, 311, 53, 60), (650016, 112, 41, 52), (646752, 745, 36, 49)])
        return {
            'registered': registration(1, 0, 17, 0, 1),
            'signal 4G': signal(2, 3, 61, 97, 20, 34, 32, pack('<IIHB', 55555, 1300, 201, 100)),
            'cells 4G': cell_info(3, lte_cell(262, 1, 3, 9999, 55555, 1300, 201, 100, [(1300, 202, 48, 15), (1300, 77, 40, 12), (6300, 310, 35, 10)])),
            'connected': packet(9, 809, 4, 0, {1: u32(0), 2: u32(1), 3: u32(3)}),
            'not enciphered': packet(9, 770, 5, 0, {1: u32(0), 2: u32(1), 3: u32(0), 5: u32(3)}),
            'rejected': registration(6, 2, 9, 1, 0),
            'update 5G': cell_change(7, 310, 260, 77, 3100001, 9123456789),
            'cells 5G': cell_info(8, nr),
            'signal 5G': signal(9, 8, 53, 126, 60, 127, 52, pack('<IHHQ', 650016, 311, 0xFFFF, 9123456789)),
            'silent SMS': silent_sms(10),
            'long': cell_info(11, {**nr, 63: bytes(3500)}),  # 63: a part that no source knows, to be skipped
            'unused': packet(9, 515, 12, 19, {1: u32(0), 3: bytes(580), 4: bytes(1156), 5: bytes(1540), 8: bytes(1412), 9: bytes(1540)})}

    return ari_demo


ari_demo = _ari_packet_writer()
# END packet writer: ARI


# ---------------------------------------------------------------- self-test

def synthetic_session():
    """A short made-up session as (timestamp, category, packet bytes or the string '<private>') tuples: an LTE cell with
    neighbours, a null-cipher connection, a registration reject, a move to an NR cell and a silent SMS. Used by the
    self-test below and by `scripts/iphone-bridge.py --source demo` (the smoke test drives the app with it)."""
    p, T = ari_demo(), "2026-11-06T11:00:%02d.000Z"
    cell, plmn = "ARI.09_net_cell", "ARI.07_net_plmn"
    return [(T % i, cat, packet) for i, (cat, packet) in enumerate([
        (plmn, p["registered"]),
        (cell, p["signal 4G"]),
        (cell, p["cells 4G"]),
        (cell, p["connected"]),
        (cell, p["not enciphered"]),
        (plmn, p["rejected"]),
        (plmn, p["rejected"]),                # repeated indication → deduplicated
        (cell, p["update 5G"]),
        (cell, p["cells 5G"]),
        (cell, p["signal 5G"]),
        ("ARI.04_sms", p["silent SMS"]),
        (cell, p["long"][:200]),              # cut by the log: counted, no crash
        (cell, "<private>")])]


def selftest():
    # 1. the made-up packets, read: every kind of record the demo has, and what a damaged packet gives
    demo = {k: ari_read(p) for k, p in ari_demo().items()}

    def has(rec, **want):
        return all(rec[k] == v for k, v in want.items())
    assert {k: r["kind"] for k, r in demo.items()} == {
        "registered": "registration", "signal 4G": "signal", "cells 4G": "cells", "connected": "connection", "not enciphered": "security", "rejected": "registration",
        "update 5G": "cellUpdate", "cells 5G": "cells", "signal 5G": "signal", "silent SMS": "sms", "long": "cells", "unused": "other"}, demo
    assert all(has(r, proto="ari", truncated=False) and r["sim"] in (0, None) and 0 < len(r["label"]) <= 40 for r in demo.values()), demo
    assert has(demo["registered"], tech="4G", mcc=262, mnc=1) and demo["registered"]["ps"]["reject"]["by"] == "none"
    assert has(demo["rejected"]["ps"]["reject"], by="network", domain="PS", cause="forbidden PLMN", isNew=True) and demo["rejected"]["cs"]["reject"]["by"] == "none", demo["rejected"]
    assert has(demo["signal 4G"], tech="4G", power={"4G": -80}) and has(demo["signal 4G"]["cells"][0], tech="4G", cell=55555, pci=201, channel=1300), demo["signal 4G"]
    assert has(demo["signal 5G"], tech="5G", power={"5G": -104}) and [c["cell"] for c in demo["signal 5G"]["cells"]] == [9123456789], demo["signal 5G"]
    assert has(demo["cells 4G"]["cells"][0], tech="4G", mcc=262, mnc=1, tac=9999, cell=55555, pci=201, channel=1300, bandwidthMHz=20) and len(demo["cells 4G"]["neighbours"]) == 3
    assert has(demo["cells 5G"]["cells"][0], tech="5G", mcc=310, mnc=260, tac=3100001, cell=9123456789, pci=311, channel=650016, bandwidthMHz=80) and len(demo["cells 5G"]["neighbours"]) == 3
    assert has(demo["update 5G"]["cell"], tech="5G", mcc=310, mnc=260, tac=3100001, cell=9123456789, cellPart=False), demo["update 5G"]
    assert has(demo["not enciphered"], about="connection", connected=True, enciphered=False) and demo["connected"]["connected"] is True and demo["silent SMS"]["pid"] == SILENT_PID
    long = ari_demo()["long"]
    assert len(long) > 8000 and has(ari_read(long[:200]), proto="ari", truncated=True), ari_read(long[:200])
    # 2. what is no packet is an error record, never an exception, for both protocols; so is the other protocol's packet
    junk = [b"", b"\x01", b"no packet at all", b"\x01\x05\x00\x80\x03\x01", b"\xff" * 5000, long[:3], long[1:]]
    for read, show, more in ((ari_read, ari_dump, [bytes(100)]), (qmi_read, qmi_dump, [long])):
        for x in junk + more:
            r = read(x)
            assert r["kind"] == "error" and 0 < len(r["error"]) <= 40 and r["label"] == "" and len(show(x)) == 1, (x[:20], r)
    assert qmi_read(bytes(100))["kind"] == "other"      # the frame around a QMI message may be missing, and then zeros are a question without content
    # 3. a synthetic session through the decoder
    import io
    rows = synthetic_session()
    src = io.StringIO()
    w = csv.writer(src)
    w.writerow(["Timestamp", "Event Type", "Log Type", "Subsystem", "Category", "Process", "Message"])
    for ts, cat, p in rows:
        payload = p if isinstance(p, str) else base64.b64encode(p).decode()
        w.writerow([ts, "Log", "Default", "com.apple.telephony.bb", cat, "/System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter", f"ind: Bin=[{payload}]"])
    w.writerow(["2026-11-06T11:00:13.000Z", "Log", "Default", "com.apple.powerd", "battery", "/usr/libexec/powerd", "level=97"])
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        ip, op = os.path.join(td, "in.csv"), os.path.join(td, "cells.csv")
        open(ip, "w").write(src.getvalue())
        dec = run([ip], op)
        got = list(csv.DictReader(open(op)))
    ev = [(r["event"], r["tech"], r["mcc"], r["mnc"], r["tac"], r["cell"], r["pci"], r["earfcn"], r["bandwidth"], r["rsrp"], r["neighbors"], r["cipher"], r["reject"]) for r in got]
    exp = [("cell", "4G", "262", "01", "9999", "55555", "201", "1300", "20", "-80", "", "", ""),            # from the signal indication; TAC back-filled
           ("cell", "4G", "262", "01", "9999", "55555", "201", "1300", "20", "-80", "3", "", ""),
           ("cipher", "4G", "262", "01", "9999", "55555", "201", "1300", "20", "-80", "", "EEA0", ""),
           ("reject", "4G", "262", "01", "9999", "55555", "201", "1300", "20", "-80", "", "", "PS registration reject: forbidden PLMN (ARI FORB_PLMN, limited service)"),
           ("cell", "5G", "310", "260", "3100001", "9123456789", "", "", "", "", "", "", ""),
           ("cell", "5G", "310", "260", "3100001", "9123456789", "311", "650016", "80", "", "2", "", ""),
           ("cell", "5G", "310", "260", "3100001", "9123456789", "311", "650016", "80", "-104", "", "", ""),
           ("silent_sms", "5G", "310", "260", "3100001", "9123456789", "311", "650016", "80", "-104", "", "", "")]
    assert ev == exp, "\n".join(map(str, ev))
    assert dec.stats["truncated"] == 1 and dec.stats["event:reject"] == 1, dict(dec.stats)
    # 4. entries of other processes under Apple's names (an installed app runs as user 501) are no evidence, also not in the filtered table
    app = "/private/var/containers/Bundle/Application/0-1/x.app/"
    with tempfile.TemporaryDirectory() as td:
        ip, op, fp = os.path.join(td, "in.csv"), os.path.join(td, "cells.csv"), os.path.join(td, "f.csv")
        with open(ip, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["Timestamp", "EUID", "Subsystem", "Category", "Process", "Message"])
            for ts, cat, p in rows:
                w.writerow([ts, "25", "com.apple.telephony.bb", cat, "/System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter", f"ind: Bin=[{p if isinstance(p, str) else base64.b64encode(p).decode()}]"])
            for uid, proc in (("501", app + "CommCenter"), ("501", app + "XCommCenter"), ("501", app + "x"), ("0", "/usr/libexec/locationd"), ("", "")):
                for ts, cat, p in rows:
                    if not isinstance(p, str):
                        w.writerow([ts, uid, "com.apple.telephony.bb", cat, proc, f"ind: Bin=[{base64.b64encode(p).decode()}]"])
        d2 = run([ip], op, fp)
        assert list(csv.DictReader(open(op))) == got and d2.stats == dec.stats, dict(d2.stats)
        assert len(list(csv.reader(open(fp)))) == len(rows) + 1
    # 5. the same rows in reverse order of time, two of them stored twice (as in a real log archive): same result
    lines = src.getvalue().splitlines(keepends=True)
    with tempfile.TemporaryDirectory() as td:
        ip, op = os.path.join(td, "in.csv"), os.path.join(td, "cells.csv")
        open(ip, "w").write(lines[0] + "".join(reversed(lines[1:])) + lines[2] + lines[9])
        run([ip], op)
        got2 = list(csv.DictReader(open(op)))
    assert got2 == got, "decoding must not depend on the order of the rows in the CSV, and a log entry stored twice counts once"
    # 6. live use: drain() holds a cell row back until its TAC is known (or `hold_s` of capture time passed), never an alert
    def packets(n):
        d = Decoder(None)
        for ts, cat, p in rows[:n]:
            d.packet(ts, cat, "ind", ari_read(p))
        return d
    d = packets(2)                                       # registration (PLMN), then a signal indication: cell id, no TAC yet
    assert d.drain() == [] and len(d.rows) == 1, d.rows
    d.packet(rows[2][0], rows[2][1], "ind", ari_read(rows[2][2]))      # the cell-info message names the cell
    out = d.drain()
    assert [(r["tac"], r["cell"], r["neighbors"]) for r in out] == [(9999, 55555, ""), (9999, 55555, 3)] and d.rows == [], out
    d = packets(2)
    d.packet(rows[5][0], rows[5][1], "ind", ari_read(rows[5][2]))      # a reject on a cell whose TAC is still unknown
    out = d.drain()
    assert [(r["event"], r["tac"]) for r in out] == [("reject", "")] and len(d.rows) == 1, out
    assert [r["event"] for r in d.drain(flush=True)] == ["cell"] and d.rows == []
    d = packets(2)
    d.packet("2026-11-06T11:02:02.000Z", rows[3][1], "ind", ari_read(rows[3][2]))    # 121 s later, the TAC never came
    out = d.drain()
    assert [(r["event"], r["tac"], r["cell"]) for r in out] == [("cell", "", 55555)], out
    # 7. packets written from the published definitions, with events written by hand (scripts/make-decoder-vectors.py)
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "decoder-vectors.json"), encoding="utf-8") as f:
        cases = json.load(f)["cases"]

    def stamp(ms):
        return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

    def flat(rows):
        return [[round(parse_ts(r["timestamp"]).timestamp() * 1000), r["tech"], str(r["mcc"]), r["mnc"], str(r["tac"]), str(r["cell"]), r["pci"], r["earfcn"], r["bandwidth"], r["rsrp"],
                 r["neighbors"], r["event"], r["cipher"].upper(), r["reject"]] for r in rows]
    for c in cases:
        d, live, out = Decoder(io.StringIO()), Decoder(None), []
        keep = c.get("live", {}).get("keep", 2000)
        for n, (ms, sim, b, *how) in enumerate(c["packets"], 1):
            for x in (d, live):
                if isinstance(b, dict):                 # a record, as a reader would give it
                    rec = copy.deepcopy(b)
                else:
                    raw = base64.b64decode(b)
                    rec = read_packet(raw, raw[0] == 1, f"Sim={sim}")
                x.packet(stamp(ms), "x", how[1] if how[1:] else "ind", rec)
            out += [[n, r] for r in flat(live.drain(keep_max=keep))]
        out += [[len(c["packets"]), r] for r in flat(live.drain(keep_max=keep, flush=True))]
        d.finish()
        got = flat(r for r in d.rows if r["mcc"] != "" and r["cell"] != "")      # without these a row does not go into the table
        assert got == c["events"], c["name"] + "\n" + "\n".join(map(str, got))
        assert all(d.stats[k] == v for k, v in c["stats"].items()), (c["name"], dict(d.stats))
        # taken after every packet, as the bridge does it: the same rows, in the order in which they are complete (only what a later
        # packet puts right in a row that is already out stays as it was)
        if "live" in c:
            assert out == c["live"]["rows"], (c["name"] + ", live", out)
        elif d.stats["corrected:rat"] or d.stats["corrected:plmn"]:
            assert len(out) == len(got), (c["name"] + ", live", out)
        else:
            assert sorted(map(str, got)) == sorted(str(r) for _, r in out), (c["name"] + ", live", out)

    # and single packets with the record the readers have to make of them; None: the field must be missing
    def says(got, want):
        if isinstance(want, dict):
            return isinstance(got, dict) and all(says(got.get(k), v) for k, v in want.items())
        if isinstance(want, list):
            return isinstance(got, list) and len(got) == len(want) and all(map(says, got, want))
        return got == want and isinstance(got, bool) == isinstance(want, bool)
    with open(os.path.join(here, "reader-vectors.json"), encoding="utf-8") as f:
        for name, b, want in json.load(f)["packets"]:
            rec = read_packet(base64.b64decode(b), name.startswith("QMI"))
            assert rec["label"].startswith(want.pop("message", "")) and says(rec, want), (name, rec)
    # 8. a long message full of direction words is read in one pass; the first direction word of the packet's own line counts
    assert bin_text("ind " * 200000 + "Bin=[<private>]") == ("?", None) and bin_text("req x\nARI rsp: ind Bin=['3sB+']") == ("rsp", "3sB+")
    # 9. QMI log lines as CommCenter writes them (base64 and hex, one SIM or two), the same event out of each
    ms, _, b = next(c for c in cases if c["name"] == "QMI cell location")["packets"][1]
    raw = base64.b64decode(b)
    lines = [("qmux1", f"QMI: Svc=0x03(NAS) Resp MsgId=0x0043 Sim=1 Bin=[{b}]"), ("qmux", f"QMI: Svc=0x03(NAS) Resp MsgId=0x0043 Bin=['{raw.hex(' ').upper()}']"),
             ("qmux2", f"QMI: Svc=0x03(NAS) Resp MsgId=0x0043 Sim=2 Bin=[{b}]"), ("qmux1", "QMI: Svc=0x03(NAS) Resp MsgId=0x0043 Sim=1 Bin=[<private>]")]
    with tempfile.TemporaryDirectory() as td:
        ip, op = os.path.join(td, "in.csv"), os.path.join(td, "cells.csv")
        with open(ip, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["Timestamp", "Subsystem", "Category", "Process", "Message"])
            for i, (cat, m) in enumerate(lines):
                w.writerow([stamp(ms + i * 1000), "com.apple.telephony.bb", cat, "CommCenter", m])
        dec = run([ip], op)
        got = list(csv.DictReader(open(op)))
    assert [(r["tech"], r["mnc"], r["cell"], r["earfcn"]) for r in got] == [("5G", "01", "9876543210", "636000")] * 3 and sorted(dec.slots) == [0, 1, 2], (got, list(dec.slots))
    print("selftest PASS", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv", nargs="*", help="unifiedlog_iterator CSV (full or pre-filtered), or a CellGuard CSV export")
    ap.add_argument("-o", "--out", default="cells.csv", help="output for Unidentified (default cells.csv)")
    ap.add_argument("--filtered", help="also write the telephony rows (CommCenter / com.apple.telephony.* / ARI.*) to this CSV")
    ap.add_argument("--samples", type=int, default=0, help="print N decoded packets per ARI category to stderr")
    ap.add_argument("--dump", help="write every packet (its head and its elements in hex) to this file")
    ap.add_argument("--packets", help="write the packets in decoding order as JSON lines, the form www/index.html reads (used by scripts/decoder-parity.js)")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
        return
    if not a.csv:
        ap.error("no input CSV")
    run(a.csv, a.out, a.filtered, a.samples, a.dump, a.packets)


if __name__ == "__main__":
    main()
