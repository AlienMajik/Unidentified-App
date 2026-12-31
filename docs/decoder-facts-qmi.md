# Facts about QMI packets in the log of an iPhone

This file holds the facts from which this project's reader for QMI packets was written. QMI is the language in which an iPhone and its Qualcomm modem talk to each other. A reader needs this sheet and the list of records that the program expects, nothing else.

**State of proof: the QMI part of this project has never been checked against a real recording. No log of an iPhone with a Qualcomm modem was at hand. Everything about QMI below is "documented only".** The few facts that could be measured concern the log: how it prints packets, and whether it cuts them. They were measured on the project's own recordings (an Apple-modem iPhone), which hold packets of another language, ARI, and no QMI at all. They are marked.

## Where the facts come from

| Short | Source |
|---|---|
| `nas:N`, `wms:N`, `common:N` | libqmi, commit 1cad48593c8335b9b18992f97bf5320b110a112a, line N of its definition files `qmi-service-nas.json`, `qmi-service-wms.json`, `qmi-common.json` |
| `enas:N`, `ewms:N` | libqmi, same commit, line N of `qmi-enums-nas.h`, `qmi-enums-wms.h` |
| API doc | published reference of libqmi-glib 1.30.8 on freedesktop.org: mark of the outer frame, size of transaction numbers, filling of texts of fixed length |
| Gobi *file*:N | line N of a file of Qualcomm's "gobi3k-sdk" (BSD-3-Clause, Code Aurora Forum 2011; chromium.googlesource.com/chromiumos/third_party/gobi3k-sdk, commit 825fc302e0e0ffeb2aa925da70ebc32bc5377c2b): frame, headers, parts, when to refuse, largest message, numbers of services, messages, errors and values, layouts of parts, unit of the older signal strength |
| mcm_nw:N, mcm_sms:N | line N of `mcm_nw_v01.h`, `mcm_sms_v01.h` (BSD-3-Clause, Linux Foundation 2013; git.codelinaro.org/clo/le/mdm/mcm, branch caf_migration/master, commit 5ee10fc6f0323441d591d62bcc957615a9cd8de5 on 2026-12-30): -125 dBm = no signal, longest short message, length of a service centre address |
| Telematics | public Qualcomm Telematics SDK pages, docs.qualcomm.com/doc/80-PF458-12: topics class_a00683 (LTE), class_a00685 (WCDMA), class_a00687 (NR), phone: units of signal values |
| TS n | 3GPP document, read in the ETSI edition; versions in chapter 11 |
| measured | measured on the project's own recordings (an Apple-modem iPhone) |
| notes | an edited copy of this project's own notes on its recordings ([docs/ios-sysdiagnose-findings.md](ios-sysdiagnose-findings.md) and internal working notes as of 2026-12-30, before the replacement); they also described which parts and byte positions the project's earlier decoder used; references to GPL projects had been cut out |

**libqmi** is free software under the GNU LGPL, version 2 or later. Only facts were taken from its definition files: numbers, layouts, lengths, and names of fields and values. No code and no descriptive text was taken over.

**How the reader was written.** The facts were collected first, in an earlier edition of this sheet. The readers in this project (one in JavaScript, one in Python) were then written from the sheet by agents who were told not to open other decoders; their logs were searched afterwards for access to such files, and none was found. The rule for them was: this sheet, the list of records the program needs, and, if a question was left, libqmi's definition files, aristoteles (a source of the [ARI sheet](decoder-facts-ari.md)) and the public standards. Other programs that read such packets, the project's earlier decoder and the recordings were forbidden to them.

Before they began they were also given ten decisions on points the earlier edition had left open (among them the edge of the steps of 4G power, what to do with a 3GPP cause number, what an encryption value says, and when a channel or a cell id counts as incomplete). They were made by the lead agent, who knew the earlier decoder, and they counted before the sheet; this edition contains them.

**What came afterwards.** After the first integration nine more decisions (numbers 11 to 19) were given by the same lead agent. Eight of them corrected something and one confirmed what the reader did. They were carried out by an agent under the same rules, who also wrote this published sheet. In this sheet they concern empty entries in lists of neighbours (4.4), the causes that only the phone gives (chapter 6, confirmed), the example of a channel above 65,535 (5.5), and the naming of the sources. The reviewers of the readers repaired defects in the code too.

The agent who collected the facts reports that it opened no program under the GPL and no other decoder of iPhone logs either. Two of its web searches listed links to the documentation of ModemManager, and one summary of results repeated a line of it about the unit of a signal-to-noise value. No such page was opened, and the line is not used: chapter 7 rests on the sources named there.

**Test packets.** Made-up packets with their meaning are kept in [scripts/reader-vectors.json](../scripts/reader-vectors.json), not here. All identities in them are invented.

**Marks**

| Mark | Meaning |
|---|---|
| D | documented only: stands in a source above, never seen in a recording |
| D2 | documented only, but in two independent sources: libqmi's definitions and Qualcomm's own database |
| M | measured; concerns the log, not QMI |
| X | contradicted by measurement |
| I | inference; the reason stands beside it |
| ? | not known |

"Choice of this project" means: no source settles the point; this is how the reader does it.

**Notation**: `u8 u16 u32 u64` are unsigned and `i8 i16 i32` signed numbers (two's complement), `f32` is IEEE 754 single. `+n` is the offset in bytes inside the value of a part. **All numbers have the least significant byte first** unless the sheet says otherwise. (D, I: libqmi's files give no byte order for any field, and Gobi lays packed structures over the bytes on little-endian machines, Gobi Core_QMIBuffers.h:161-220. The network in 3 bytes and the 5G area in 3 bytes are byte strings, see 5.1 and 5.3.) Names in code letters such as `channelPart` are fields of the reader's record.

---

## 1. What a reader must do, in short

1. The input is a log row of subsystem `com.apple.telephony.bb` whose category begins with `qmux` and whose text begins with `QMI: Svc=`. Service, direction, message number and Sim stand in the text, the bytes in `Bin=[...]`. The reader gets only the bytes.
2. The reader removes the outer frame if there is one (2.2). Then it reads transaction header, message header and parts (2.3 to 2.6).
3. It refuses a packet that breaks a rule of 2.7. It reads a cut packet as far as whole parts reach (2.8).
4. An answer counts only with result 0 (2.6). An answer with an error is delivered as `failed`.
5. Only the messages of chapter 3 are read. Every other one is delivered as `other`.
6. A part is looked up by **message number and direction and part number**. The same number means different things in the answer and in the indication of the same message (4.1, 4.3). This is the easiest way to get wrong cells.
7. Every value is checked for its "valid" flag, for "not available" and for its range (chapter 5) before it is used.
8. State has to be kept separately for each Sim. That is the task of the program, not of the reader.

---

## 2. Framing

### 2.1 The log row

| Fact | Mark | Source |
|---|---|---|
| Text: `QMI: Svc=0x%02x(%s) %s MsgId=0x%04x Sim=%d Bin=[%.*P]`, and a second form without `Sim=%d` | D | notes; Apple's own format strings, from the string tables of a log archive |
| The word before `MsgId` is `Req` (question), `Resp` (answer) or `Ind` (indication: sent without a question) | D | notes |
| Subsystem `com.apple.telephony.bb`, category `qmux`, `qmux1`, `qmux2` ... | D | notes |
| In an exported table the bytes in `Bin=[...]` are **base64** | M | measured on ARI rows |
| Some rows hold a "private" mark in place of the bytes | M | measured on ARI rows |

**Not known (?)**: whether the bytes begin with the outer frame (first byte 0x01) or directly with the transaction header. The reader accepts both.

What the text in the brackets after `Svc=0x..` says is not known either, so nothing may depend on it. Without `Sim=` the Sim is "unknown", not 0.

### 2.2 Outer frame (QMUX), 6 bytes

| Offset | Size | Meaning | Mark | Source |
|---|---|---|---|---|
| 0 | u8 | always 0x01 | D | API doc, constant QMI_MESSAGE_QMUX_MARKER |
| 1 | u16 | length | D | Gobi Core_QMIBuffers.h:161-168 |
| 3 | u8 | flags of the frame; meaning ? | D | same |
| 4 | u8 | service number | D | same |
| 5 | u8 | client number | D | same |

- What the length counts is **not shown** by a source (all bytes after the first one is the likely reading, I). So no packet is refused because of it. The inner message length (2.4) decides.
- The flags of the frame are not tested. The direction is taken from the transaction header.
- Telling the two forms apart: first byte 0x01 = with frame. For every service but 0 a bare packet can begin only with 0x00, 0x02 or 0x04 (2.3), so 0x01 is unambiguous. For service 0 a bare answer begins with 0x01 as well; service 0 is not read, so it does not matter.
- If there is a frame, its service number must equal `Svc` of the text.

Service numbers (D, Gobi Core_QMIEnum.h:80-93): 0 control, 1 data, 2 device, **3 network access (NAS)**, 4 quality of service, **5 messages (WMS)**, 6 position, 7 authentication, 9 voice, 224 and up vendor services.

### 2.3 Transaction header

**Service 0 (control): 2 bytes** (D, Gobi Core_QMIBuffers.h:174-182; API doc says a control transaction number must fit in 8 bits)

| Offset | Size | Meaning |
|---|---|---|
| 0 | u8 | bit 0 = answer, bit 1 = indication, other bits reserved |
| 1 | u8 | transaction number |

**Every other service: 3 bytes** (D, Gobi Core_QMIBuffers.h:188-197)

| Offset | Size | Meaning |
|---|---|---|
| 0 | u8 | bit 0 = compound (several messages in one), bit 1 = answer, bit 2 = indication, other bits reserved |
| 1 | u16 | transaction number |

| Direction | Service 0 | Other services | Word in the log text |
|---|---|---|---|
| question | 0x00 | 0x00 | Req |
| answer | 0x01 | 0x02 | Resp |
| indication | 0x02 | 0x04 | Ind |

Question and answer have a transaction number other than 0; an indication may have any (D, Gobi Core_QMIBuffers.cpp:294-313, Core_QMIEnum.h:66). No packet is refused because of this: it gains nothing.

### 2.4 Message header, 4 bytes (D, Gobi Core_QMIBuffers.h:203-208)

| Offset | Size | Meaning |
|---|---|---|
| 0 | u16 | message number |
| 2 | u16 | length of everything that follows this header |

So the shortest packet of a service other than 0 has 7 bytes without the frame and 13 with it.

### 2.5 Parts (D, Gobi Core_QMIBuffers.h:215-220)

The rest of the message is a row of parts without gaps or padding:

| Offset | Size | Meaning |
|---|---|---|
| 0 | u8 | part number |
| 1 | u16 | length of the value |
| 3 | n | value |

- The order is free. In answers, parts below 0x10 may stand before the result part.
- Parts may be missing. Only the parts named "needed" in chapter 4 may be expected.
- If a number comes twice, the **first** part that is not too short counts. Choice of this project: in the Gobi code the later part replaces the earlier one (D, Core_QMIBuffers.cpp:340). The result part 0x02 follows the same rule.
- An unknown part is skipped.
- Of a part **longer** than described, the known beginning is read (I: definitions grow at the end; libqmi has "v2" layouts under old numbers, for example nas:2534).
- A part **shorter** than its least length is refused, but the packet is kept.
- If a list inside a part announces more entries than the part has room for, the **whole part** is refused, also the fields before the list (I: the count or the bytes are wrong, and it cannot be told which).

### 2.6 Result part 0x02 of an answer, 4 bytes (D2, common:2-11; Gobi Core_QMIBuffers.h:67, .cpp:106-140)

| Offset | Size | Meaning |
|---|---|---|
| +0 | u16 | 0 = success, 1 = failure |
| +2 | u16 | error number, 0 with success. Example: 74 = information unavailable (Gobi Database_QMI_EnumEntry.txt:3-79) |

- Only answers have it. **In indications 0x02 is an ordinary part** (Network Reject uses it for the domain, 4.6).
- With a result other than 0 nothing else of the packet is used.
- If it is missing or shorter than 4 bytes, the packet is refused.

### 2.7 When a packet must be refused

| Case | Mark, source |
|---|---|
| fewer than 7 bytes after the frame | D, Gobi Core_QMIBuffers.cpp:266 |
| compound bit set | D, .cpp:280 |
| answer and indication bit both set | D, .cpp:287 |
| service, message number or direction differ from the log text | I: the text is written by the same program from the same packet. The reader gets the bytes only; it states what they say in `label`, so that the program can compare |
| a part reaches beyond the announced end of the message | D, .cpp:338-357 |
| one or two bytes left over inside the announced message (no room for a part header) | D, .cpp:354 |
| an answer without a usable result part | D, .cpp:106-140 |

Bytes **after** the announced end are ignored. Gobi refuses such a packet (.cpp:321), but a log row may be padded, and the parts themselves are sound (I).

### 2.8 Cut packets

| Fact | Mark | Source |
|---|---|---|
| "The log cuts packets at about 1000 bytes" | **X** | measured on ARI rows: many packets are much longer than 1000 bytes, and every one has the length that its own header announces |
| The logging profile asks for oversize messages (`Enable-Oversize-Messages: true`) | M | notes |
| With another profile or system version packets may be cut | ? | not shown by a source |

So a cut must be tolerated, not expected. A cut QMI packet looks like this: every length field still names the whole message, and the bytes end early. Test: `7 + message length > bytes present` (without the frame).

Parts are read from the front, and every part that is there completely is used. When the next part does not fit any more, or fewer than 3 bytes are left, reading stops. Each part, also the incomplete one, must still end inside the **announced** message; otherwise the packet is broken, not cut. Nothing may be concluded from a part that is missing in a cut packet (for example "no neighbours").

Largest message the Qualcomm code allows for: 16 x 1024 + 256 bytes (D, Gobi Core_SharedBuffer.h:56).

---

## 3. The messages

| Service | Number | Word | Name in this sheet | Used for | Mark | Source |
|---|---|---|---|---|---|---|
| 3 NAS | 0x004D | Resp | System Info (answer) | serving cell per technology, stored reject, 2G/3G encryption | D | nas:2332 |
| 3 NAS | 0x004E | Ind | System Info (indication) | same, other part numbers | D | nas:3099 |
| 3 NAS | 0x0024 | Resp | Serving System (answer) | registration, serving cell | D2 | nas:753; Gobi Database_QMI_Entity.txt:585-595 |
| 3 NAS | 0x0024 | Ind | Serving System (indication) | same, other part numbers | D2 | nas:977; Gobi ...Entity.txt:651-661 |
| 3 NAS | 0x0043 | Resp | Cell Location Info | serving cell with physical id, channel, power; neighbours | D | nas:1813 |
| 3 NAS | 0x004F | Resp | Signal Info (answer) | received power | D | nas:3816 |
| 3 NAS | 0x0051 | Ind | Signal Info (indication) | received power | D | nas:4214 |
| 3 NAS | 0x0020 | Resp | Signal Strength | received power, older form | D2 | nas:523; Gobi ...Entity.txt:572-579 |
| 3 NAS | 0x0068 | Ind | Network Reject | reject with 3GPP cause | D | nas:4445 |
| 3 NAS | 0x0002 | Ind | NAS Event Report (optional) | reject cause without technology | D2 | nas:293; Gobi ...Entity.txt:644 |
| 5 WMS | 0x0001 | Ind | WMS Event Report | delivered SMS | D2 | wms:48; Gobi ...Entity.txt:749-751 |

Questions (`Req`) of these numbers are normal and hold no measurement. 0x0002 and 0x0001 exist as questions and answers too (switching the reports on); only the indication is of interest.

**Out of scope: message 0x5556.** It was not looked for. The reader delivers it as `other`.

Whether an iPhone's own software sends or receives exactly these messages is **not known (?)**. The count of messages not understood, by service and number, is therefore the most useful line of a first real import.

---

## 4. The parts of each message

"Least" is the smallest length to accept. Fixed parts have exactly this length in the definitions.

### 4.1 System Info: 0x004D (answer) and 0x004E (indication)

**Part numbers. The two columns differ from 0x24 on.**

| Content | Least | Answer 0x004D | Indication 0x004E | Source |
|---|---|---|---|---|
| 2G service state | 3 | 0x12 | 0x12 | nas:2358, 3124 |
| 3G service state | 3 | 0x13 | 0x13 | nas:2372, 3138 |
| 4G service state | 3 | 0x14 | 0x14 | nas:2386, 3152 |
| **2G system** | 30 | 0x17 | 0x17 | nas:2534, 3300 |
| **3G system** | 33 | 0x18 | 0x18 | nas:2603, 3369 |
| **4G system** | 29 | 0x19 | 0x19 | nas:2677, 3443 |
| **2G encryption domain** | 1 | 0x22 | 0x22 | nas:2810, 3576 |
| **3G encryption domain** | 1 | 0x23 | 0x23 | nas:2816, 3582 |
| "network not changed" mark | 1 | - | 0x24 | nas:3588 |
| TD-SCDMA service state | 3 | 0x24 | 0x25 | nas:2822, 3594 |
| **TD-SCDMA system** | 50 | 0x25 | 0x26 | nas:2836, 3608 |
| **5G service state** | 3 | 0x4A | 0x4C | nas:3001, 3718 |
| **5G system** | 29 | 0x4B | 0x4D | nas:3015, 3732 |
| 4G cell offers 5G beside it | 1 | 0x4E | 0x50 | nas:3076, 3793 |
| 5G beside 4G restricted | 1 | 0x4F | 0x51 | nas:3082, 3799 |
| **5G area, 3 bytes** | 3 | 0x50 | 0x52 | nas:3088, 3805 |

Traps: 0x50 is the 5G area in the answer and a yes/no in the indication. 0x24 is one byte in the indication and three in the answer.

Known and not needed: 0x10, 0x11, 0x15, 0x16 (CDMA, EV-DO), 0x1A to 0x21; in the answer also 0x26, 0x27, 0x29 to 0x2F, 0x31, 0x34, 0x44; in the indication 0x27, 0x28 (nas:2336-3088, 3102-3805).

**Service state, 3 bytes**: +0 u8 state, +1 u8 true state, +2 u8 preferred for data. State (enas:698-704): 0 none, 1 limited (camped, emergency calls only), 2 available, 3 limited regional, 4 power save. In the record: 0 gives `service` = false, 1 to 4 give true, another value or no such part gives nothing.

**System part: the first 26 bytes are the same for 2G, 3G, 4G, TD-SCDMA and 5G** (offsets computed from the lines above)

| Offset | Size | Meaning |
|---|---|---|
| +0 / +1 | u8 / u8 | valid? / service domain in use (4.7) |
| +2 / +3 | u8 / u8 | valid? / service domain the cell offers |
| +4 / +5 | u8 / u8 | valid? / roaming: **0 = at home, 1 = roaming** (enas:1099-1114) |
| +6 / +7 | u8 / u8 | valid? / network is on the forbidden list |
| +8 / +9 | u8 / u16 | valid? / LAC |
| +11 / +12 | u8 / u32 | valid? / cell id |
| +16 / +17 / +18 | u8 / u8 / u8 | valid? / domain of the last reject / its 3GPP cause (chapter 6) |
| +19 / +20 / +23 | u8 / 3 chars / 3 chars | valid? / MCC / MNC as text (5.2) |

Then, by technology:

| Technology | Offset | Meaning |
|---|---|---|
| 2G (30) | +26 to +29 | EGPRS and DTM, each valid? and value: not needed |
| 3G (33) | +26 to +29 | HSPA, not needed |
| | +30 / +31 | valid? / u16 primary scrambling code |
| 4G (29) | +26 / +27 | valid? / u16 TAC |
| 5G (29) | +26 / +27 | valid? / u16 TAC; can only hold 16 of the 24 bits |
| TD-SCDMA (50) | +26 to +29 | HSPA, not needed |
| | +30 / +31 | valid? / u16 cell parameter id |
| | +33 to +47 | cell broadcast and barring: not needed |
| | +48 / +49 | valid? / encryption domain |

How it is used:

- There is a serving cell of a technology if its system part has a valid network and a valid cell id, both in range, and its service state, if that part is there, is not 0.
- Area: for 2G, 3G and TD-SCDMA the LAC. **For 4G only the TAC at +27**; the LAC at +9 is another number. For 5G the area part of 3 bytes; without it the u16 at +27.
- 3G cell id: the whole id of 28 bits (I: the field is u32; the short id of 16 bits has a field of its own elsewhere, 4.4).
- 5G cell id: only 32 of the 36 bits fit, see 5.4. It is delivered with the mark `cellPart` = true.
- Reject fields: "last known", not "now". A program should report one only once for each change of technology, domain, cause or network, and only with a cause other than 0. The network beside it is the one of the system part.
- Several technologies can be filled in one packet. A state of "limited" means camped without registration. TD-SCDMA is delivered as 3G, in an entry of its own (choice of this project).
- "Network not changed" = 1 (indication 0x24): the network may be left out; the one known before stays.

### 4.2 Encryption (parts 0x22, 0x23, TD-SCDMA +48/+49)

One u8, a service domain (enas:396-402): 0 none, 1 calls (circuit-switched), 2 data (packet-switched), 3 both. Greater than 0 means that encryption is on in that domain (D for the values, I for the reading).

**0 is no proof of missing encryption**: an idle phone has no ciphered connection either, and no part of the message says whether there is a connection. It must raise no alarm.

For 4G and 5G there is **no** encryption field in any message of this sheet.

### 4.3 Serving System: 0x0024 (answer and indication)

**The numbers differ from 0x1C on.**

| Content | Least | Answer | Indication | Source |
|---|---|---|---|---|
| **State** (needed) | 5 | 0x01 | 0x01 | nas:757, 980; Gobi Database_QMI_Struct.txt:409-411 |
| Roaming | 1 | 0x10 | 0x10 | nas:780, 1002 |
| Data services list | 1 | 0x11 | 0x11 | nas:786, 1008 |
| **Network** | 5 | 0x12 | 0x12 | nas:794, 1016; Gobi ...Struct.txt:416-419 |
| Clock (8 bytes) | 8 | - | **0x1C** | nas:1100 |
| **LAC** u16 | 2 | **0x1C** | **0x1D** | nas:872, 1119 |
| **Cell id** u32 | 4 | **0x1D** | **0x1E** | nas:877, 1124 |
| Detailed state | 5 | 0x21 | 0x22 | nas:900, 1147 |
| **4G TAC** u16 | 2 | 0x24 | 0x25 | nas:935, 1182 |
| Barring (2 x i32) | 8 | 0x25 | 0x26 | nas:940, 1187 |
| "Network not changed" | 1 | - | 0x27 | nas:1198 |
| 3G primary scrambling code u16 | 2 | 0x26 | 0x28 | nas:951, 1204 |
| **Digits of the network code** | 5 | 0x27 | 0x29 | nas:956, 1209 |

Not needed: 0x13 to 0x1B, 0x1E/0x1F, 0x1F/0x20, 0x20/0x21, 0x22/0x23, 0x23/0x24, 0x29/0x2B (answer/indication).

**State 0x01, 5 + n bytes**

| Offset | Size | Meaning |
|---|---|---|
| +0 | u8 | registration: 0 not registered, 1 registered, 2 searching, 3 **denied**, 4 unknown (enas:593-599, Gobi Database_QMI_EnumEntry.txt:492-496) |
| +1 | u8 | attached for calls: 0 unknown, 1 yes, 2 no (enas:611-615) |
| +2 | u8 | attached for data: same values |
| +3 | u8 | kind of network: 0 unknown, 1 3GPP2 (CDMA), 2 3GPP (enas:627-631) |
| +4 | u8 | n = number of technologies in use |
| +5 | n x i8 | technologies (4.7) |

n = 0 is normal. If n is greater than the bytes left, the part is refused.

**Roaming 0x10**: u8, **0 = roaming, 1 = at home** (enas:634-646). This is the reverse of the field in System Info.

**Network 0x12**: +0 u16 MCC, +2 u16 MNC, +4 u8 length t of the name, +5 name (t bytes; not decoded, code unknown). The numbers are plain binary: 262 = `06 01`. If t is larger than the rest, the part is refused, also MCC and MNC.

**Digits 0x27 / 0x29**: +0 u16 MCC, +2 u16 MNC, +4 u8: 1 = the MNC has three digits. This matters for an MNC below 100. The record has numbers and does not keep the digits.

**Which technology the cell belongs to** is not said in the message (?). If the list has exactly one technology, that one is used. With none or several no cell is reported; System Info and Cell Location Info name it.

### 4.4 Cell Location Info: 0x0043, answer only

A part that is missing means that this technology is not measured. All power values: 7.2.

| Part | Content | Length | Source |
|---|---|---|---|
| 0x10 | 2G serving + neighbours | 19 + 14n | nas:1818 |
| 0x11 | 3G serving + 3G + 2G neighbours | 17 + 8n + 6m | nas:1858 |
| 0x12 | CDMA, not needed | 16 | nas:1905 |
| 0x13 | 4G serving channel | 19 + 10n | nas:1922 |
| 0x14 | 4G other channels | 2 + sum(6 + 10n) | nas:1965 |
| 0x15 | 2G neighbours of a 4G cell | 2 + sum(5 + 9n) | nas:2001 |
| 0x16 | 3G neighbours of a 4G cell | 2 + sum(8 + 8n) | nas:2041 |
| 0x17 | 3G whole cell id, u32 | 4 | nas:2075 |
| 0x18 | 4G neighbours of a 3G cell | 5 + 15n | nas:2080 |
| 0x1E | 4G timing advance, u32 | 4 | nas:2106 |
| 0x2E | 5G channel (NR-ARFCN), u32 | 4 | nas:2111 |
| 0x2F | 5G serving cell | 22 | nas:2116 |

Any other length than the formula gives is treated by the rules in 2.5. n = 0 is allowed everywhere.

**Empty places in the lists of neighbours.** An entry in which every value of its own is "not available" is no neighbour and is left out. A channel that stands once in front of a list or group is not a value of the entry. One value is enough to keep the entry, also if it is only a power: then the neighbour is delivered with technology and channel (the one in front of the list, if there is one), and `pci` is missing. Whether the modem really fills lists up with such entries is not known (?); no source mentions it. Choice of this project.

| List | Values of the entry that count, and when they are there (5, 7.2) | Values that do not count |
|---|---|---|
| 0x10, 2G | cell id below 65535; network; LAC; channel; BSIC 0-63; level 0-63 | - |
| 0x11, 3G | channel; scrambling code; RSCP | Ec/Io |
| 0x11, 2G | channel; network colour 0-7; cell colour 0-7; RSSI | - |
| 0x13, 0x14, 4G | physical id; RSRP; RSSI | RSRQ, selection level; channel (stands in front) |
| 0x15, 2G | channel; BSIC 0-63 if "BSIC valid?" is not 0; RSSI | band is 1900, selection level |
| 0x16, 3G | scrambling code; RSCP | Ec/No, selection level; channel (stands in front) |
| 0x18, 4G | channel; physical id; RSRP | RSRQ, selection level, TDD |

The right-hand column is a choice of this project too: these values have no scale of their own (7.2) or no form of "not available", so nothing tells whether they are there. 0 is a value (channel 0, physical id 0), so an entry of zeros stays. "RSRP is there" means that the range test of 7.2 gives a number.

**0x10, 2G**

| Offset | Size | Meaning |
|---|---|---|
| +0 | u32 | cell id |
| +4 | 3 bytes | PLMN (5.1) |
| +7 | u16 | LAC |
| +9 | u16 | channel (ARFCN) |
| +11 | u8 | BSIC: network colour x 8 + cell colour |
| +12 | u32 | timing advance |
| +16 | u16 | received level, unit see 7.2 |
| +18 | u8 | n, then n entries of 14 bytes: u32 cell id, PLMN 3 bytes, u16 LAC, u16 channel, u8 BSIC, u16 level |

**0x11, 3G**

| Offset | Size | Meaning |
|---|---|---|
| +0 | u16 | short cell id (low 16 bits) |
| +2 | 3 bytes | PLMN |
| +5 | u16 | LAC |
| +7 | u16 | channel (UARFCN) |
| +9 | u16 | primary scrambling code |
| +11 | i16 | RSCP |
| +13 | i16 | Ec/Io |
| +15 | u8 | n, then n 3G entries of 8 bytes: u16 channel, u16 scrambling code, i16 RSCP, i16 Ec/Io |
| +16+8n | u8 | m, then m 2G entries of 6 bytes: u16 channel, u8 network colour, u8 cell colour, i16 RSSI |

Whole id: part 0x17, if its low 16 bits equal the short id. Otherwise the cell id is missing: the record has a mark for a part of an id only for 5G, and a short id without a mark would look like a whole one.

**0x13, 4G on the serving channel**

| Offset | Size | Meaning |
|---|---|---|
| +0 | u8 | phone is idle |
| +1 | 3 bytes | PLMN |
| +4 | u16 | TAC |
| +6 | u32 | cell id, 28 bits |
| +10 | u16 | channel (EARFCN), **may be cut to 16 bits**, see 5.5 |
| +12 | u16 | physical cell id of the serving cell |
| +14 | u8 | priority for reselection |
| +15, +16, +17 | u8 each | reselection thresholds, not needed |
| +18 | u8 | n, then n entries of 10 bytes: u16 physical cell id, i16 RSRQ, i16 RSRP, i16 RSSI, i16 selection level |

**The serving cell stands in the list too** (I: the head has no power value, but the serving cell's physical id is there to find its entry). Its power is the entry with physical id = +12. The neighbours are the other entries. If no entry matches, the serving cell has no power value.

**0x14, 4G on other channels**: +0 u8 idle, +1 u8 number of channels. For each channel: u16 EARFCN, u8, u8 (thresholds), u8 priority, u8 n, then n entries of 10 bytes as in 0x13. A channel without entries is normal.

**0x15, 2G neighbours of 4G**: +0 u8 idle, +1 u8 number of groups. For each group: u8 priority, u8, u8 (thresholds), u8 allowed network colours, u8 n, then n entries of 9 bytes: u16 channel, u8 band is 1900, u8 BSIC valid?, u8 BSIC, i16 RSSI, i16 selection level.

**0x16, 3G neighbours of 4G**: +0 u8 idle, +1 u8 number of channels. For each channel: u16 UARFCN, u8 priority, u16, u16 (thresholds), u8 n, then n entries of 8 bytes: u16 scrambling code, i16 RSCP, i16 Ec/No, i16 selection level.

**0x18, 4G neighbours of 3G**: +0 u32 radio state (0 disconnected, 1 CELL_PCH, 2 URA_PCH, 3 CELL_FACH, 4 CELL_DCH; enas:1285-1291), +4 u8 n, then n entries of 15 bytes: u16 EARFCN, u16 physical id, **f32** RSRP, **f32** RSRQ, i16 selection level, u8 TDD. Not-a-number and infinity mean not available.

**0x2F, 5G serving cell**

| Offset | Size | Meaning |
|---|---|---|
| +0 | 3 bytes | PLMN |
| +3 | 3 bytes | TAC, 24 bits, byte order see 5.3 |
| +6 | u64 | cell id, 36 bits: **the only whole 5G cell id in this sheet** |
| +14 | u16 | physical cell id |
| +16 | i16 | RSRQ |
| +18 | i16 | RSRP |
| +20 | i16 | SNR |

No list of 5G neighbours is known (?). 0x2E alone (4G phone with 5G beside it) gives a channel without a cell: no cell.

### 4.5 Signal messages

They name no cell. A program can attach the value to the last serving cell of the same technology and Sim, or leave it alone.

**Signal Info 0x004F (answer) and 0x0051 (indication): same part numbers**

| Part | Technology | Length | Layout | Source |
|---|---|---|---|---|
| 0x12 | 2G | 1 | i8 RSSI | nas:3843, 4240 |
| 0x13 | 3G | 3 | i8 RSSI, i16 Ec/Io | nas:3848, 4245 |
| 0x14 | 4G | 6 | i8 RSSI, i8 RSRQ, i16 RSRP (+2), i16 SNR (+4) | nas:3857, 4254 |
| 0x17 | 5G | 4 | i16 RSRP, i16 SNR | nas:3888, 4272 |
| 0x18 | 5G | 2 | i16 RSRQ | nas:3897, 4281 |
| 0x19 | 3G | 2 | i16 RSCP | nas:3902, 4286 |

Not needed: 0x10 (3 bytes), 0x11 (8), 0x15 (1), and 0x16 (16, only in the answer).

**Signal Strength 0x0020 (answer)**

| Part | Length | Layout | Source |
|---|---|---|---|
| 0x01 | 2 | i8 strength, i8 technology | nas:533; Gobi Database_QMI_Entity.txt:572 |
| 0x10 | 2 + 2n | **u16** n, then n x (i8 strength, i8 technology) | nas:544 |
| 0x11 | 2 + 2n | u16 n, then n x (u8 RSSI, i8 technology); unit unknown, do not use | nas:557 |
| 0x12 | 2 + 2n | u16 n, then n x (u8 Ec/Io, i8 technology); do not use | nas:570 |
| 0x13, 0x14 | 4, 1 | i32 Io, u8 EV-DO SINR level; do not use | nas:583, 588 |
| 0x15 | 2 + 3n | u16 n, then n x (u16 error rate, i8 technology); do not use | nas:594 |
| 0x16 | 2 | i8 RSRQ, i8 technology | nas:607 |
| 0x17 | 2 | i16 4G SNR | nas:617 |
| 0x18 | 2 | i16 4G RSRP | nas:622 |

The list counts here have **two** bytes; everywhere else in this sheet they have one.

### 4.6 Rejects

**Network Reject 0x0068, indication** (nas:4445-4482)

| Part | Length | Needed | Layout |
|---|---|---|---|
| 0x01 | 1 | yes | u8 technology (4.7) |
| 0x02 | 1 | yes | u8 domain (4.7). **Not a result part** |
| 0x03 | 1 | yes | u8 cause (chapter 6) |
| 0x10 | 5 | no | u16 MCC, u16 MNC, u8: 1 = MNC has three digits |
| 0x11 | 4 | no | u32 closed subscriber group |

If one of the three needed parts is missing, there is no reject. Cause 0 is no reject either; the record is delivered with `by` = none, so that nobody counts it as one. Without 0x10 the network is unknown. The serving network must not be filled in, because the reject may come from another one.

**NAS Event Report 0x0002, indication, part 0x12** (3 bytes; nas:322; Gobi Database_QMI_Struct.txt:481-482): u8 domain, **u16** cause. It names neither technology nor network. It may repeat a reject that 0x0068 already gave, so a program should join the two if they come within a few seconds with the same cause and domain (I).

### 4.7 Shared number lists

**Technology** (enas:62-74, Gobi Database_QMI_EnumEntry.txt:466-472 up to 8): -1 unknown, 0 none, 1 CDMA, 2 EV-DO, 3 AMPS, **4 2G, 5 3G, 8 4G, 9 TD-SCDMA, 12 5G**. The field is u8 or i8; the used values are the same in both. Other values count as unknown.

**Service domain** (enas:396-402): 0 none, 1 calls (CS), 2 data (PS), 3 both, 4 camped only.

### 4.8 WMS Event Report: 0x0001, indication

| Part | Length | Meaning | Source |
|---|---|---|---|
| 0x10 | 5 | u8 store (0 SIM, 1 phone memory, 255 none), u32 place: a message was **stored**, the content is not here | wms:51 |
| **0x11** | 8 + n | **a message is handed over directly** | wms:61; Gobi Database_QMI_Struct.txt:657-661 |
| 0x12 | 1 | u8: 0 CDMA, 1 2G/3G and later | wms:79 |
| 0x13 | 3 + n | public warning (ETWS): u8 kind, u16 n, data | wms:85 |
| 0x14 | 4 | network of the warning: u16 MCC, u16 MNC | wms:98 |
| 0x15 | up to 11 (mcm_sms:302-305) | address of the service centre; form unknown, do not read | wms:107 |
| 0x16 | 1 | u8: 1 = came over IMS | wms:112 |

**Part 0x11**

| Offset | Size | Meaning |
|---|---|---|
| +0 | u8 | acknowledgement mark. The two sources give it **opposite** senses (ewms against Gobi "ACK required"): do not use |
| +1 | u32 | transaction number for the acknowledgement |
| +5 | u8 | format: 0 CDMA, **6 3GPP single message**, 7 3GPP cell broadcast, 8 CDMA message waiting (ewms:84-89) |
| +6 | u16 | n |
| +8 | n bytes | message |

The message is read only with format 6. If n is larger than the rest, the part is refused.
Lengths of a 3GPP message that can occur: at least 13 (sender without digits, no text) and at most 163 for the message alone (computed from TS 23.040 clause 9.2.2.1), 175 with the address in front; the Qualcomm interface allows up to 255 (mcm_sms:47).

**Does the message begin with the address of the service centre? Not known (?).** The address has a part of its own (0x15), so probably not. The reader tries both and takes what fits completely:

- A: the bytes are the message itself.
- B: the first byte S is 0 or 2 to 11 and counts the **bytes** of the address behind it, whose first byte has bit 7 set (TS 24.011 clause 8.2.5.1). The message begins at 1 + S.

**Delivered message (SMS-DELIVER, TS 23.040 clause 9.2.2.1)**

| Offset | Size | Meaning |
|---|---|---|
| 0 | u8 | bits 1..0 = kind: 0 delivered message; 3 reserved, treat as 0; 1 and 2 are other kinds (clause 9.2.3.1) |
| 1 | u8 | a = number of **half bytes** of the sender's address, 0 to 20 (clause 9.1.2.5) |
| 2 | u8 | type of address, bit 7 always set |
| 3 | ceil(a/2) | sender |
| p | u8 | **protocol identifier (TP-PID)**, p = 3 + ceil(a/2) |
| p+1 | u8 | coding of the text (TP-DCS) |
| p+2 | 7 bytes | time stamp, each byte two decimal digits, low half first: year, month, day, hour, minute, second, zone (clause 9.2.3.11) |
| p+9 | u8 | length u of the text in 7-bit characters or in bytes, according to the coding (clause 9.2.3.16) |
| p+10 | rest | text, at most 140 bytes |

A position is accepted only if all of this holds: a <= 20; bit 7 of the address type is set; the first six time stamp bytes have only decimal digits with month 1-12, day 1-31, hour below 24, minute and second below 60; the high half of the zone byte is a digit; and the rest has u or ceil(7u/8) bytes. A and B cannot both fit: A needs byte 1 at most 20 and bit 7 set in byte 2; B needs bit 7 set in byte 1 (S > 0) or byte 2 at most 20 (S = 0). If neither fits, the SMS is delivered without a TP-PID.

**Silent SMS: TP-PID = 0x40** (TS 23.040 clause 9.2.3.9: bits 7..6 = 01, bits 5..0 = 0, "type 0"). The phone confirms it to the network and must neither show nor store it. Not silent in this sense: 0x41-0x47 replace an older message, 0x48 device triggering, 0x7F data for the SIM.

Kind 2 (delivery report) and kind 1 have no TP-PID at this place; they are delivered as `other`.

**Private**: sender, text and service centre address are never written out. Kind, TP-PID and time are enough.

**Not known (?)**: whether the modem hands a type 0 message to the phone's processor at all or swallows it, and whether messages over IMS come through WMS. So "no silent SMS found" must not be shown as "there was none".

---

## 5. Networks, areas, cells

### 5.1 Network in 3 bytes (TS 24.008 clause 10.5.1.3; the same in TS 24.301 clause 9.9.3.32 and TS 24.501 clause 9.11.3.8)

| Byte | High half | Low half |
|---|---|---|
| 0 | 2nd digit of MCC | 1st digit of MCC |
| 1 | **3rd digit of MNC**, F = two-digit MNC | 3rd digit of MCC |
| 2 | 2nd digit of MNC | 1st digit of MNC |

262-01 = `62 F2 10`, 001-01 = `00 F1 10`, 001-001 = `00 11 00`. A digit above 9 (except F at the marked place) = no usable network; `FF FF FF` = not available. That the 3-byte field of Cell Location Info has this form is D by name and length only (nas:1818 ff. call it PLMN and give 3 bytes).

### 5.2 Network as text or numbers

- System Info: two fields of 3 characters, ASCII digits (I from the type "string" of fixed length 3). A two-digit MNC is filled up with 0xFF (API doc, function qmi_message_tlv_read_fixed_size_string). 0xFF, 0x00 and blanks at the end are stripped; then MCC must have 3 digits and MNC 2 or 3.
- Serving System and Network Reject: u16 numbers with a separate digit mark (4.3, 4.6). MCC 0 or above 999, MNC above 999 = no network. 0xFFFF = unknown (Gobi GobiConnectionMgmtAPI.h:1002-1003).
- 001-01 and 001-001 are different networks. The record holds numbers, so it cannot tell them apart.

### 5.3 Areas

| Area | Bits | Reserved, treat as "none" | Source |
|---|---|---|---|
| LAC (2G, 3G) | 16 | 0x0000, 0xFFFE | TS 23.003 clause 4.1 |
| TAC 4G | 16 | 0x0000, 0xFFFE | TS 23.003 clause 19.4.2.3 |
| TAC 5G | 24 | 0x000000, 0xFFFFFE | TS 23.003 clause 28.6 |

All-ones (0xFFFF, 0xFFFFFF) = not available (I).

u16 areas are numbers, low byte first. **The 5G area of 3 bytes is a byte string whose order is not stated (?)**. 3GPP sends the high byte first, so it is read as `b0*65536 + b1*256 + b2`. Check: if the u16 TAC of the same System Info is valid, its value must equal the low 16 bits. If it fits only the other order, the other order is used.

### 5.4 Cell ids

| Technology | Bits | Refuse | Source |
|---|---|---|---|
| 2G | 16 | above 0xFFFF | TS 23.003 clause 4.3.1 |
| 3G, TD-SCDMA | 28 (12 RNC + 16 cell) | from 2^28 | TS 25.401 clause 6.1.5 |
| 4G | 28 | from 2^28 | TS 23.003 clause 19.6 |
| 5G | **36** | from 2^36 | TS 23.003 clause 19.6A |

All-ones = not available (I); it is above the range anyway, except 0xFFFF in 2G, which 3GPP does not reserve. It is treated as not available there too. 0 is not reserved.

**5G, 32 against 36 bits.** Whole ids stand only in Cell Location Info 0x2F (u64). System Info has u32 (nas:3015, 3732), Serving System 0x1D/0x1E has u32. Which 32 bits these hold is not stated (?); the low ones are likely. Choice of this project:

- a u32 is never reported as a whole 5G cell id: it is delivered with `cellPart` = true; all ones = not available;
- if a whole id of the same Sim and network is known whose low 32 bits are equal, a program may use the part to say "same cell".

### 5.5 Physical ids and channels; outside the range = not available

| Value | Range | Source |
|---|---|---|
| BSIC (2G) | 0-63 | TS 23.003 clause 4.3.2 |
| scrambling code (3G) | 0-511 | TS 25.213 clause 5.2.2 |
| cell parameter (TD-SCDMA) | 0-127 | TS 25.331 clause 11.3, CellParametersID |
| physical cell id 4G | 0-503 | TS 36.211 clause 6.11 |
| physical cell id 5G | 0-1007 | TS 38.211 clause 7.4.2.1 |
| ARFCN (2G) | 0-1023 | TS 45.005 clause 2 |
| UARFCN (3G) | 0-16383 | TS 25.331 clause 11.3, UARFCN |
| EARFCN (4G) | u16 here, 0-65534 | TS 36.104 clause 5.7.3 |
| NR-ARFCN (5G) | 0-3279165 | TS 38.104 clause 5.4.2.1 |

A value outside removes only this value, not the cell.

**EARFCN trap.** The field has 16 bits, but bands from 65 on begin at 65536 (TS 36.104 table 5.7.3-1: band 65 65536-66435, 66 66436-67335, 67 67336-67535, 68 67536-67835, 69 67836-68335, 70 68336-68585, 71 68586-68935, 85 70366-70545). Such a channel would appear less 65536 and look like one of bands 1 to 7. Example: 66786 (band 66) becomes 1250 (band 3). The same loss is known from an ARI field of 16 bits (notes). So the reader marks **every** 4G channel from QMI with `channelPart` = true, whatever its value (choice of this project). Only values below about 9,330 (the highest assigned number, 74,865, less 65,536) can really be such a rest, and the band must not be computed from them without a warning. A neighbour has no such mark in the record; for 4G from QMI it holds for every one.

---

## 6. Reject causes (3GPP numbers)

The number is the 3GPP cause (enas:1802-1863; names there agree with 3GPP where compared). Its meaning depends on the technology: 2G/3G TS 24.008 clauses 10.5.3.6 (calls) and 10.5.5.14 (data); 4G TS 24.301 clause 9.9.3.9; 5G TS 24.501 clause 9.11.3.2.

| No. | Meaning |
|---|---|
| 0 | none |
| 2 | subscriber unknown in the home register |
| 3 | phone (subscriber) not accepted as legal |
| 4 | subscriber unknown in the visitor register (2G/3G) |
| 5 | device number not accepted |
| 6 | device barred |
| 7 | data services not allowed (4G: EPS services; 5G: 5G services) |
| 8 | neither data nor other services allowed |
| 9 | network cannot derive the phone's identity |
| 10 | implicitly detached |
| 11 | this network is not allowed |
| 12 | this area is not allowed |
| 13 | roaming not allowed in this area |
| 14 | data services not allowed in this network |
| 15 | no suitable cells in this area |
| 16 | switching centre for the time being not reachable |
| 17 | network failure |
| 18 | calls (CS) not available |
| 19 | session management failure (4G) |
| 20 | authentication: check code (MAC) wrong, sent by the phone |
| 21 | authentication: sequence number wrong, sent by the phone |
| 22 | congestion |
| 23 | 2G/3G: 2G authentication not acceptable; 4G/5G: security capabilities do not match |
| 24 | security mode refused |
| 25 | not allowed in this closed group |
| 26 | 4G/5G: authentication of the wrong generation |
| 27 | 5G core not allowed |
| 28 | 2G/3G: SMS over data not possible; 5G: restricted area |
| 31 | sent to the other core (4G to 5G, 5G to 4G) |
| 32, 33, 34, 38 | a wanted service is not supported, not subscribed, for now out of order; call not identified |
| 35 | 4G: wanted service not authorised |
| 36 | 5G: relay node not allowed |
| 39 | 4G: calls for the time being not available |
| 40 | no data connection active |
| 42 | severe network failure |
| 43 | 5G: local data network not available |
| 48-63 | 2G/3G: try again in a new cell. **62 in 5G: no network slice available** |
| 65, 67, 69 | 5G: too many sessions, no resources for the slice |
| 71, 72, 73 | 5G: key number in use, other access not allowed, serving network not authorised |
| 74-80, 90-94 | 5G and partly 4G: private networks, location (78), disaster roaming, and later additions |
| 95-101, 111 | protocol errors |

A number that is not in the table: the number is shown, no text. Fields of u8 and u16 occur (4.1, 4.6); the numbers are the same.

What a single cause proves: nothing. 3, 6, 7, 8, 11 to 15 also occur in normal roaming.

**Who gave the cause.** The message does not say it. The reader goes by the definitions of 3GPP (TS 24.008 annex G, TS 24.301 annex A, TS 24.501 annex A):

| Causes | `by` | `cause3gpp`, `cause`, `code` |
|---|---|---|
| 0 | none | missing |
| 20, 21, 23, 24, 26, 71 | phone: these are "sent to the network" by the phone | `cause3gpp` missing; the phone's own words in `cause`, a short name in `code`: MAC_FAILURE, SYNCH_FAILURE, UE_SECURITY_CAP_MISMATCH, SECURITY_MODE_REJECTED, NON_EPS_AUTH_UNACCEPTABLE, NGKSI_ALREADY_IN_USE |
| 2-19, 22, 25, 27, 28, 31-36, 38-40, 42, 43, 48-63, 65, 67, 69, 72-83, 90-101, 111 | network | the number in `cause3gpp` |
| every other number | missing: not known | the number in `code` |

Whether the Network Reject message ever carries one of the phone's own causes is not known (?). The short names follow enas:1822-1828; 71 has no name there.

---

## 7. Units of measured values

### 7.1 What is shown and by what

| Value | Unit | Evidence |
|---|---|---|
| Signal Strength 0x0020, i8 strength | **dBm** | direct: Gobi Database_QMI_Field.txt:358 names the field with its unit |
| Signal Info, i8 RSSI (2G, 3G, 4G) | dBm, -125 or lower = no signal | indirect: mcm_nw:199-225, Qualcomm's own interface above this message, same types and technologies |
| Signal Info 4G RSRP i16 | dBm | indirect: Telematics gives RSRP in dBm, -140..-43 |
| Signal Info 4G RSRQ i8 | dB | indirect: Telematics -34..3 |
| Signal Info 4G SNR i16, 5G SNR i16 | probably 0.1 dB | indirect: Telematics -200..300 (4G), -230..400 (5G) in 0.1 dB |
| Signal Info 5G RSRP i16 | dBm | indirect: Telematics -156..-31 |
| Signal Info 5G RSRQ i16 | dB | indirect: Telematics -43..20 |
| Signal Info 3G RSCP i16 | dBm | indirect: Telematics -120..-24 |
| Cell Location Info: all i16 RSRP, RSRQ, RSSI, RSCP | **not shown**, probably 0.1 dB(m) | use the range test |
| Cell Location Info 2G level u16 | **not shown** | range test below |
| Cell Location Info 0x18, f32 | not shown; dBm likely | range test |
| Ec/Io, Ec/No, Io, error rate, u8 lists of 0x0020 | **unknown** | do not use |

### 7.2 Range test: the value shows its own scale

3GPP reporting ranges: 4G RSRP -140..-44 dBm (TS 36.133 clause 9.1.4), 5G SS-RSRP -156..-31 dBm (TS 38.133 clause 10.1.6.1), 3G RSCP -120..-25 dBm (TS 25.133 table 9.4), 4G RSRQ -34..2.5 dB (TS 36.133 clause 9.1.7), 5G SS-RSRQ -43..20 dB (TS 38.133 clause 10.1.11.1).

| Value v | RSRP is |
|---|---|
| -157 to -30 | v dBm |
| -1570 to -300 | v / 10 dBm |
| anything else (0, -32768, 32767, -1 ...) | not available |

The two ranges do not overlap, so no assumption is needed. For RSCP and i16 RSSI the limits -125 to -20 and -1250 to -200 are used in the same way. For the f32 values only the first line is used; not-a-number and infinity fall outside.
A value whose unit is unknown is not delivered, except where this test decides. Choice of this project.

- **RSRQ alone cannot be tested** (-34 may be -34 dB or -3.4 dB). Its scale would be the one found for the RSRP of the same entry; in Signal Info whole dB. The record has no place for it.
- **SNR** is left out.
- **2G level u16**: 0 to 63 = RXLEV scale, lower edge = v - 111 dBm (TS 45.008 clause 8.1.4). Anything else = unit unknown, left out. (0 means "below -110".)
- i8 RSSI and strength: -124 to -1 are used. 0, -125 and lower: not available.

With the first real recording one should count for each field how many values fall in each range. A field with values in both ranges would refute the test.

---

## 8. "Not available" in one table

| Form | Where | Mark |
|---|---|---|
| "valid?" byte = 0: ignore the value behind it, **whatever it contains** | System Info | D |
| part missing | everywhere | D |
| 0xFFFF for MCC or MNC | u16 networks | D (in Gobi's interface) |
| all-ones in ids, areas, channels | everywhere | I; range test catches it |
| text filled with 0xFF | System Info | D for the filling, I for "all 0xFF = none" |
| -125 or lower | i8 RSSI | D (mcm_nw:199-225) |
| -32768, 0 or other numbers out of range | i16 power | I |

A "valid?" byte other than 0 counts as valid.

---

## 9. What the log cannot tell

- Missing encryption (4.2). 4G and 5G encryption at all.
- The whole 5G cell id outside 0x0043.
- 4G channels of bands above 64 with certainty (5.5).
- 5G neighbours.
- Identity requests and other single messages of the network protocol: no message of this sheet has them.
- Broadcast warnings: 0x13/0x14 are named, but not read here.

---

## 10. Open questions, in order of importance

One recording of any iPhone with a Qualcomm modem would settle them.

1. Do the logged bytes begin with 0x01 (frame) or not? What does the frame's length count?
2. Which of the messages of chapter 3 appear at all, and which others?
3. Scale of the i16 values in 0x0043 (range test counts).
4. Byte order of the 5G area of 3 bytes; which 32 bits of the 5G id are in System Info.
5. Is the serving 4G cell always in the list of part 0x13?
6. Does WMS 0x0001 part 0x11 begin with the service centre address, and do silent SMS arrive there?
7. Does the log cut long packets with this modem?
8. What does "not available" look like in 0x0043? Are lists filled up with empty places?

---

## 11. Editions of the 3GPP documents

TS 23.003 V19.8.0, 23.038 V19.0.0, 23.040 V19.0.0, 24.008 V19.5.0, 24.011 V19.0.0, 24.301 V19.8.0, 24.501 V19.8.0, 25.101 V15.3.0, 25.133 V10.4.0, 25.213 V15.0.0, 25.223 V15.0.0, 25.331 V15.4.0, 25.401 V15.0.0, 36.104 V19.2.0, 36.133 V13.4.0, 36.211 V15.14.0, 38.104 V19.6.0, 38.133 V15.35.0, 38.211 V15.10.0, 38.413 V15.13.0, 45.005 V15.3.0, 45.008 V19.0.0.

The reader gives each record a label: `<service>/0x<message, 4 hex digits> <req|resp|ind>`, at most 40 characters. If the packet has no frame and its message is not one of chapter 3, the service is not known and a `?` stands in its place.
