# Facts about ARI packets

This file holds the facts from which this project's reader for ARI packets was written. ARI is the language in which an iPhone and its Apple or Intel modem talk to each other. A reader needs this sheet and the list of records that the program expects, nothing else.

## Where the facts come from

| Short | Source |
|---|---|
| `dylib:N` | aristoteles, `types/structure/libari_dylib.lua`, line N: names, numbers and lengths of messages and parts |
| `over:N` | aristoteles, `types/structure/override_ibi_nr_cell_info_t.lua`, line N |
| `ari.lua:N`, `codec/X:N` | aristoteles, `ari.lua` and `parsers/codec/X.lua`, line N |
| `enum:N` | aristoteles, `types/asstring/ari_tlv_as_string_data.lua`, line N |
| `example X` | a public packet in aristoteles, `examples/crashes/X` or `examples/captures/cellinfo_nosim.pcapng`. The crash examples were altered by a fuzzer: single bits are wrong, so they are hints and no proof |
| `TS …` | 3GPP standard with its clause, read in the ETSI edition |
| `measured` | measured on the project's own recordings (an Apple-modem iPhone) |
| `notes` | an edited copy of this project's own notes on its recordings ([docs/ios-sysdiagnose-findings.md](ios-sysdiagnose-findings.md) and internal working notes as of 2026-12-30, before the replacement); they also described which parts and byte positions the project's earlier decoder used; references to GPL projects had been cut out |

**aristoteles** is published under the MIT licence, Copyright (c) 2021 Tobias Kröll; commit 25cb9bb5c35993ed0c74248b96f0065d5479f447 was used. Numbers, names, lengths and layouts were taken from it as facts. Where it is wrong, this sheet says so.

**How the reader was written.** The facts were collected first, in an earlier edition of this sheet. The readers in this project (one in JavaScript, one in Python) were then written from the sheet by agents who were told not to open other decoders; their logs were searched afterwards for access to such files, and none was found. The rule for them was: this sheet, the list of records the program needs, and, if a question was left, the sources named here and the public standards. Other programs that read such packets, the project's earlier decoder and the recordings were forbidden to them.

Before they began they were also given ten decisions on points the earlier edition had left open (among them the edge of the steps of 4G power, what to do with a 3GPP cause number, what an encryption value says, and when a channel or a cell id counts as incomplete). They were made by the lead agent, who knew the earlier decoder, and they counted before the sheet; this edition contains them.

**What came afterwards.** After the first integration nine more decisions (numbers 11 to 19) were given by the same lead agent. Eight of them corrected something and one confirmed what the reader did. They were carried out by an agent under the same rules, who also wrote this published sheet. In this sheet they concern the number of the message 8/774 (7.5), `valid_mask` (6.3), the cause numbers that only the phone gives (7.3), empty entries in lists of neighbours (3.7), invented identities in the test packets, and the naming of the sources. The reviewers of the readers repaired defects in the code too.

**Test packets.** Made-up packets with their meaning are kept in [scripts/reader-vectors.json](../scripts/reader-vectors.json), not here. All identities in them are invented.

**Marks**, the same as in the comments of the reader:

- **[M]** measured.
- **[P]** agrees with public example packets, but was never seen in the project's recordings.
- **[D]** documented only.
- **[X]** a source says something else, and measurement contradicts that source.
- "Choice of this project": no source settles the point; this is how the reader does it.

**Limits of the measurements.** One phone was measured, on 4G and on 5G. There was no 2G, no 3G, no SMS, no reject by a network and no cut packet. Nothing about these five rests on the project's recordings.

**Names from Apple.** The names of messages and parts in aristoteles were extracted by its authors from a library of Apple. This project uses numbers, lengths and names as facts.

**What rests on the `notes` alone**, and was not measured again for this sheet:

- With another logging profile, long packets were cut at 1,000 bytes, and `Enable-Oversize-Messages` in the profile is the reason why others are whole (1.3).
- The oldest 4G variant holds channels above 65,535 reduced by 65,536 (3.4).
- In some 9/520, parts 18 and 19 are all ones although there is a cell (4.2).

**Notation**: `u8 u16 u32 u64` are unsigned and `s16 s32` signed numbers, all with the lowest byte first **[M]**. `@n` is byte n of the data of a part. "9/519" is group 9, message 519. Names in code letters such as `channelPart` are fields of the reader's record.

---

## 1. Framing

A log line comes from the process CommCenter, subsystem `com.apple.telephony.bb`, category `ARI.NN_name`, where NN is the number of the group. It reads `req: Bin=[…]`, `rsp: Bin=[…]` or `ind: Bin=[…]`. The brackets hold base64, or `<private>` if no logging profile is installed. **[M]**

### 1.1 Header, 12 bytes

`bN` is byte N. Source: `ari.lua:280-420`, with a drawing at 283-289. All of it was checked **[M]**.

| Field | Formula | Meaning |
|---|---|---|
| magic | b0..b3 = `DE C0 7E AB` | anything else is no ARI packet |
| group | `(b4 >> 3) + ((b5 & 1) << 5)` | 0 to 63 |
| message | `(b8 >> 6) + (b9 << 2)` | 0 to 1023 |
| length | `(b6 >> 1) + (b7 << 7)` | number of bytes **behind** the header |
| sequence | `(b5 >> 1) + ((b6 & 1) << 7) + ((b8 & 7) << 8)` | 0 to 2047, counts up for each direction |
| transaction | `(b10 >> 1) + (b11 << 7)` | a reply has the number of its request; 0 in indications |
| ack bit | `(b8 >> 3) & 1` | wants an acknowledgement; not needed |
| unknown | `b4 & 7`, `(b8 >> 4) & 3`, `b10 & 1` | always 0; ignored |

**[X]** `tools/libari/libari/packet.py:35` in aristoteles takes the three high bits of the sequence from b7. The measured packets fit b8, as in `ari.lua`. The same Python tool also computes the lengths of parts wrongly when it writes them (`tlv.py:46-51`).

Message numbers: 256 to 511 are requests of the phone, 512 to 767 are replies (number of the request + 256), and 768 upwards are indications, which the modem sends of its own accord. **[M]** A few replies in group 1 have numbers below 512 and are of no interest.

### 1.2 Parts

Behind the header stands a list of parts. Each has a head of 4 bytes and then its data (`ari.lua:85-165`) **[M]**:

| Field | Formula |
|---|---|
| number | `(b0 >> 1) + ((b1 & 31) << 7)` |
| version | `b1 >> 5` (0 or 1; ignore) |
| length | `(b2 >> 2) + (b3 << 6)`, bytes of data; 0 is allowed |
| unknown | `b0 & 1`, `b2 & 3`: always 0; ignore |

- There is no padding between parts. The last one ends exactly at `12 + length` **[M]**.
- Part numbers rise within a packet and none occurs twice **[M]**. If a hostile packet repeats a number, the **first** part that is completely there counts, also when its length is wrong and it cannot be read. Choice of this project.
- Unknown part numbers occur. They are skipped by their length.
- Absent parts are normal. Which parts are sent depends on the iOS version.
- A part whose length is not the one described is left unread, as if it were absent. Section 3.2 has the exceptions.

### 1.3 Whole, cut, broken

Let `end = 12 + length` and `n` = the number of bytes present.

| State | Test | Treatment |
|---|---|---|
| no packet | n < 12 or wrong magic | error |
| whole | n = end and the parts fill it exactly | read |
| **cut** | n < end | read every part that lies completely inside n; drop the last, incomplete one (its data is short, or fewer than 4 bytes of its head are left) |
| broken | n > end; or a part head or part data reaches beyond `end` | contradiction, not a cut: error. Test this **before** the test against n, because it also shows in a cut packet |

- Long packets are common; some have more than 8,000 bytes **[M]**.
- The project's recordings hold no cut packet, because the logging profile sets `Enable-Oversize-Messages`. With another profile, long packets were cut at 1,000 bytes (`notes`) **[D]**.
- A packet cut exactly between two parts looks whole except for the length in its header. So the length is always compared.
- **What a cut takes away** (positions in the packet, constant in the iOS version measured):

| Message | Whole length | Left after 1,000 bytes | Lost |
|---|---|---|---|
| 9/519 | 4,815 (older iOS 1,627) | parts 1 to 30 | everything from part 31 on: **all 5G parts** and all newer 4G parts |
| 9/775 | 4,803 (older iOS 1,615 and 2,359) | parts 1 to 28 | everything from part 29 on, likewise |
| 9/515 | 6,268 | parts 1 and 3 (part 4 is cut) | all of 4G and 5G |
| 9/772 | 138 (5G), 194 (4G); older iOS 1,234 | all in the iOS version measured | part 8 in older iOS |

**Rule: a cut 9/519 or 9/775 without a cell does not mean "no cell", and its number of neighbours is not known.** On 4G the oldest variant survives, with a channel number of 16 bits.

### 1.4 The SIM

Part 1 (`nInstance`, u32) of every message below is the SIM: 0 is the first and 1 the second (`ari.lua:484-491` shows the value + 1). **[M]** With this reading the cell data agree with the text lines that the log writes for each SIM.

---

## 2. "Not available"

| Pattern | Where | Mark |
|---|---|---|
| all bits 1 in the width of the field (u8 FF, u16 FFFF, u32, u64) | country and network code, area code, cell id, routing area in 9/769 and 9/520; measured values and blocks of other technologies in 9/772 | [M] |
| u64 = `0x00000000FFFFFFFF` | 5G cell id in 9/515 and in 9/772 part 11 | [M] |
| whole struct zero, count part 0, valid flag 0 | cells and neighbours in 9/519, 9/775 | [M] |
| cell id 0 | 4G cell in 9/772: the cell is not known yet | [M] |
| technology 0 | 9/520, 7/539: no service | [M] |
| network code FFFF with following u32 = 0 | network in 9/520 and 7/539 of a SIM without service | [M] |
| index 0 in a neighbour list | not measured | [M] |
| index above its maximum (255, 99, 127) | signal; TS 27.007 8.69 | [D] |
| error 255 | registration: no cause number | [M] |

Limits of what is plausible:

- Country and network code: 0 to 999.
- Cell id: 2G 16 bits (TS 23.003 4.3.1), 3G 28 bits (radio controller above, 16-bit cell below; read from the public examples), 4G 28 bits (19.6), 5G 36 bits (19.6A).
- Area code: 16 bits (4.1, 19.4.2.3), in 5G 24 bits (28.6). The values 0 and FFFE (5G: 0 and FFFFFE) are reserved there and are treated as missing.
- Channel: 5G 0 to 3,279,165 (TS 38.104 table 5.4.2.1-1), 4G 0 to 262,143 (TS 36.355, constant maxEARFCN2), 2G and 3G everything but all ones.
- Physical cell id: 4G 0 to 503, 5G 0 to 1007; 3G scrambling code 0 to 511. This is common knowledge of the radio standards (TS 36.211, 38.211, 25.213); the clauses were not looked up for this sheet. No measured or public value lies outside.

A value outside its limit makes the field missing. All measured cells lie inside the limits: every channel lies inside the band that the same packet states (TS 36.101 table 5.7.3-1 for 4G).

---

## 3. Cell information: 9/519, 9/775, 9/521, 9/776

- **9/519** `IBINetGetCellInfoRespCb` is the reply to 9/263 (`dylib:13804`, `over:387`) **[M]**.
- **9/775** `IBINetGetCellInfoIndCb` has the same content and is sent by the modem itself (`dylib:15123`, `over:1652`) **[M]**.
- **9/521** and **9/776** are "V1" of the two (`dylib:14292`, `dylib:15507`). They use the same structs, without valid flags and without 5G. Never seen **[D]**.

### 3.1 Failed reply

9/519 and 9/521, part 3 (`IBICellResponseT`, 8 bytes, `dylib:13815`): two u32. **[M]** If both are 0, cell data follow. If the first is 1, **the request failed and every cell part is zero**. The second value was then 1 for a SIM without service and 3 in other cases; what it means is not known. The reader delivers `failed`.

### 3.2 Which part holds what

The table gives the number of the part: valid flag (u8) / count (u32) / data. The length is the one that occurs. In all measured packets it was the same **[M]**.

| Content | 9/519 | 9/775 | 9/521 | 9/776 | Entry | Length of the part | Seen |
|---|---|---|---|---|---|---|---|
| 3G serving | 8/9/10 | 6/7/8 | -/6/7 | -/4/5 | 28 | 28 | empty only |
| 2G serving | 11/12/13 | 9/10/11 | -/8/9 | -/6/7 | 24 | 24 | empty only |
| 4G serving, oldest | 14/15/16 | 12/13/14 | -/10/11 | -/8/9 | 32 | 32 | yes |
| 3G neighbours | 17/18/19 | 15/16/17 | -/12/13 | -/10/11 | 8 | 256 | empty only |
| 2G neighbours | 20/21/22 | 18/19/20 | -/14/15 | -/12/13 | 4 | 128 | empty only |
| 4G neighbours, oldest | 23/24/25 | 21/22/23 | -/16/17 | -/14/15 | 8 | 256 | yes |
| TD-SCDMA serving | 26/27/28 | 24/25/26 | -/18/19 | -/16/17 | 28 | 28 | empty only |
| TD-SCDMA neighbours | 29/30/31 | 27/28/29 | -/20/21 | -/18/19 | 8 | 256 | empty only |
| 4G serving, V1T | 50 | 42 | 28 | 26 | 36 | 36 | no [P] |
| 4G neighbours, V1T | 51 | 43 | 29 | 27 | 12 | 384 | yes |
| 4G serving, R15 | 52 | 44 | - | - | 36 | 36 | yes |
| 5G serving, first | -/53/54 | -/45/46 | - | - | 52 | **104** | yes |
| 5G neighbours, first | -/55/56 | -/47/48 | - | - | 24 | 768 | yes |
| 4G serving, R15 V2 | 57 | 49 | - | - | 52 | 52 | yes |
| 4G neighbours, V2T | 58 | 50 | 30 | 28 | 24 | 768 | yes |
| 5G serving, V2 | 59 | 51 | - | - | 60 | **120** | yes |
| 5G neighbours, V2 | 60 | 52 | - | - | 32 | 1,024 | yes |
| 5G serving, V3 | 61 | 53 | - | - | 68 | **136** | yes |
| 5G serving, V4 | 62 | 54 | - | - | 84 | **168** | yes |

- The newer variants have no count of their own. They use the counts 15 (in 9/775: 13) and 24 (22) for 4G, and 53 and 55 (45 and 47) for 5G.
- Closed-group data in parts 4 to 7 (9/775: 2 to 5) are not needed.
- Cells of the American technologies (9/519 parts 32 to 41, 48, 49; 9/775 parts 30 to 41) are not read. Choice of this project; they never occurred.
- TD-SCDMA counts as 3G: its cells and neighbours are delivered with `tech` = 3G. Choice of this project.
- For a serving cell the count is 0 or 1. It agrees with the flag and with "data not all zero" in every packet **[M]**. So a cell is taken if its data are not all zero and its count, if there is one, is not 0.
- Every packet with a serving cell had exactly one, of one technology **[M]**. The layout permits several.

**Lengths to accept**: for a serving cell of 2G, 3G or 4G exactly the length in the table. For 5G and for lists any whole multiple of the length of an entry, with at least one entry. With any other length the part is skipped and the next variant is used.

**[X] The 5G serving parts are arrays with room for two entries**: 104 = 2 x 52, 120 = 2 x 60, 136 = 2 x 68, 168 = 2 x 84. In every measured packet the count part was 1 and the second half was all zero. The entry lengths in `dylib:14130` (52, 60, 68, 84) are right. `over:713,748`, which gives the whole part as one struct of 104 or 120 bytes, is not. What a count of 2 would mean is not known; the reader takes the first entry.

### 3.3 5G serving cell

All four variants begin alike (`codec/IBINrCellInfoT.lua:32-95`, `codec/IBINrCellInfoT_V2.lua`). **[M]** Packets were compared with the `cellMonitorUpdate` text of the same moment. They are equal in every field marked T.

| At | Type | Field | Check |
|---|---|---|---|
| 0 | u32 | index | always 0 |
| 4 | u16 | country code | T |
| 6 | u16 | network code | T |
| 8 | u32 | band, 3GPP number | T |
| 12 | u32 | tracking area code | T |
| 16 | u64 | NR cell identity, 36 bits | T |
| 24 | u32 | NR-ARFCN (channel) | T |
| 28 | u32 | physical cell id | T |
| 32, 36 | u32 | latitude, longitude | always 0; **left unread** |
| 40 | u32 | channel width in MHz | T; always a width of TS 38.104 table 5.3.5-1 |
| 44 | u32 | subcarrier spacing: 0 = 15 kHz, 1 = 30 kHz | T |
| 48 | u32 | synchronisation raster number (GSCN) | T |
| 52 | u32 | from V2 on; probably throughput | always 0 |
| 56, 58 | u16 | from V2 on: bandwidth parts supported, highest transmit power | T |
| 60.. | | V3 (8 bytes), V4 (24 bytes): unknown | not all zero |

**[X]** `codec/IBINrCellInfoT.lua:87-95` reads the spacing as u16 at 42 and the raster number at 44. Measured, they stand at 44 and 48.
Known widths: 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 60, 70, 80, 90, 100 and, in millimetre bands, 50, 100, 200, 400 MHz (TS 38.104 tables 5.3.5-1, 5.3.5-2).

### 3.4 4G serving cell

| Field | Oldest, 32 bytes | V1T, R15 (36) and R15 V2 (52) |
|---|---|---|
| index | u16 @0 | u16 @0 |
| country, network | u16 @2, u16 @4 | same |
| band, 3GPP number | u16 @6 | same |
| tracking area code | u32 @8 | same |
| cell id (28 bits) | u32 @12 | same |
| EARFCN | **u16 @16** | **u32 @16** |
| physical cell id | u16 @18 | u32 @20 |
| latitude, longitude | @20, @24 (0) | @24, @28 (0) |
| channel width in resource blocks | u8 @28 | u8 @32 |
| deployment type | - | u8 @33 (1, 3, 7 seen; meaning unknown) |
| V2 only | - | throughput u32 @36, highest transmit power u32 @48 |

Sources: `codec/IBILteCellInfoT.lua:27-82`, `IBILteCellInfoR15.lua:28-84`, `IBILteCellInfoR15_V2.lua`, and `IBILteCellInfoV1T.lua`, which calls itself a guess (line 3) but fits the public capture **[P]**. The others are **[M]**: they are equal to the text of the log, and all variants agree in every packet.

Resource blocks to MHz (TS 36.101 table 5.6-1): 6 = 1.4, 15 = 3, 25 = 5, 50 = 10, 75 = 15, 100 = 20.

**The oldest variant holds only the low 16 bits of the channel.** Channels above 65,535 exist (bands 65 and up) and appear there reduced by 65,536 (`notes`) **[D]**. The reader sets `channelPart` = true whenever the 4G channel comes from part 16, 14, 11 or 9 or from a neighbour entry of 8 bytes, whatever its value. Choice of this project.

### 3.5 2G, 3G, TD-SCDMA serving cell **[P]**

| Field | 2G, 24 bytes | 3G and TD-SCDMA, 28 bytes |
|---|---|---|
| index, country, network | u16 @0, @2, @4 | same |
| band | u16 @6 (enumeration, unknown) | same |
| location area code | u16 @8 | u16 @8 |
| cell id | u16 @10 | u32 @12 (28 bits: radio controller << 16, then 16 bits); @10 is filler |
| channel | u16 @12 (ARFCN) | u16 @16 (UARFCN) |
| scrambling code | - | u16 @18 |
| latitude, longitude | @16, @20 | @20, @24 |

Sources: `codec/IBIGsmCellInfoT.lua:24-65`, `IBIUmtsCellInfoT.lua:27-77`, `IBITdsCellInfoT.lua` (the last two call themselves a guess, line 3). They were checked with the public examples `CellMonitor_2_processGsmCellInfo` (2G) and `CellMonitor_1`, `CellMonitor_3` (3G): network, channel, codes and cell numbers are sensible in all three. For TD-SCDMA there is not even an example **[D]**.

### 3.6 Which variant to trust

1. For each technology the **newest variant that is completely there** is taken: 5G 62, 61, 59, 54 (9/775: 54, 53, 51, 46); 4G 57, 52, 50, then 16 (9/775: 49, 44, 42, 14).
2. All variants agree in every packet **[M]**. So the order matters only for cut packets and for the channel number.
3. The oldest 4G variant comes last because of its 16-bit channel.

### 3.7 Neighbours

Lists have room for 32 entries. The count part says how many are used, and the used ones stand in front **[M]**. Very rarely a counted 4G entry was empty.

| Entry | channel | physical id | strength index | quality index | further |
|---|---|---|---|---|---|
| 5G, 24 bytes | u32 @0 | u16 @4 | u16 @6 | u16 @8 | spacing u32 @12, standalone u32 @16, width u32 @20 |
| 5G V2, 32 bytes | same | same | same | same | also u8 @28 bandwidth parts, u8 @29 type |
| 4G oldest, 8 bytes | **u16** @0 | u16 @2 | u16 @4 | u16 @6 | |
| 4G V1T, 12 bytes | u32 @0 | u16 @4 | u16 @6 | u16 @8 | |
| 4G V2T, 24 bytes | u32 @0 | u16 @4 | u16 @6 | u16 @8 | width u32 @16, type u32 @20 |
| 3G, 8 bytes **[P]** | u16 @0 | u16 @2 | **s16** @4 | s16 @6 | sorted by quality |
| 2G, 4 bytes **[P]** | u16 @0 | - | u16 @2 | - | sorted by strength |
| TD-SCDMA, 8 bytes **[D]** | | | | | layout unknown; report only that an entry exists |

- 5G and 4G entries were compared with the neighbours in the text of the log and agree, with a few exceptions **[M]**. In that text the 4G strength is the index divided by 10; the packet has the index itself.
- **The same list stands in every variant [M].** One variant is read for each technology; they are never added up.
- 5G neighbours also occur while the serving cell is 4G **[M]**.
- The serving cell itself is sometimes in the 5G list **[M]** and in one public 3G example **[P]**. The reader leaves it in, because a program can take it out itself.
- The text of the log adds an all-zero entry as a placeholder. It is no neighbour.
- The number of neighbours is the number of entries among the first `count` that are neither all zero nor without any value of their own (next point). It is never more than `length / entry length`, whatever the count says. If the count part is missing, all entries are looked at.
- **An entry in which every value of its own is "not available" is no neighbour.** Its own values are channel, physical id, strength and quality; each counts if it lies inside its limits:
  - channel and physical id as in chapter 2;
  - strength index 5G 1 to 126, 4G 1 to 97, 2G 1 to 63 (5.2; 0 = not measured); 3G level -5 to 91, except -1, which is a field of ones, and 0, which cannot be told from an empty field;
  - quality index 5G 1 to 127, 4G 1 to 34 (5.2). The scale of the 3G quality is not known, so this value alone does not count.
  - TD-SCDMA: the layout is unknown, so only an entry of ones (or of zeros) is empty.
- Spacing, standalone, width, type and bandwidth parts do not count: no source says how "not available" looks in them, and without a cell they say nothing.
- An entry with one single value of its own stays; what is missing is delivered as missing. If nothing is left of the newest variant, the next older one is read, as with an empty list.
- An entry of ones has never been seen. These rules are a choice of this project, the same as for QMI.

---

## 4. Which cell now: 9/769 and 9/520

### 4.1 9/769 `IBINetCellInfoIndCb`: the phone changed its cell (`dylib:14825`)

| Part | Type | Meaning | Mark |
|---|---|---|---|
| 2 | network, 8 bytes: country u16, network code u16, u32 | the last u32 is 1 if the network code has three digits, 0 if it has two or is not available | [M] |
| 3 | u32 | cell id, **low 32 bits only**: 5G is truncated | [M] |
| 4 | u16 | location area code; FFFF on 4G and 5G | [M]; a real value [P] |
| 10 | u8 | routing area code; FF on 4G and 5G | [M] |
| 13 | u32 | technology, see 4.3 | [M] |
| 14 | u32 | band: 4G = 100 + band, 5G = 284 + band [M]; 3G band I = 50 [P] | [M] |
| 16 | u16 | tracking area code on 4G; FFFF on 5G | [M] |
| 17 | u32 | kind of area code: 0 = 2G/3G, 1 = 4G, 2 = 5G (`enum:1304`) | [M] for 1 and 2 |
| 23 | u64 | **cell id, complete** | [M] |
| 24 | u32 | **tracking area code, complete** | [M] |

The other parts (5 to 9, 11, 12, 15, 18 to 22, 25) are not needed.

- The cell comes from part 23 and the area from part 24. If they are missing (older iOS, example `IBINetworkRegistrationDriver_1…`), part 3 is used and, depending on the technology, part 16 or 4. A 5G id from part 3 is incomplete: `cellPart` = true.
- On 2G and 3G the area code stands in part 4. Whether part 24 is filled there is not known, so part 4 is used.
- Compared with the text line `cellChanged` of the same second, almost all are equal **[M]**.
- **[X]** The message does not come at every change of cell. Some changes that 9/519 and 9/775 show had no 9/769 near them. So new cells are also taken from 9/519, 9/775 and 9/772.

### 4.2 9/520 `IBINetGetCurrCellInfoRspCb`: reply to 9/264 (`dylib:14195`)

| Part | Content |
|---|---|
| 3 | u32 result; 0 = answered. Any other value: `failed` |
| 4 | 68 bytes: network @0 (8 bytes as above), cell id low 32 bits u32 @8, location area u16 @12, routing area u8 @36, technology u32 @48, band u32 @52 (as in 4.1), tracking area u16 @60 (FFFF on 5G), kind of area u32 @64 |
| 6 | u32 "valid", **always 1, also when there is no cell**: useless |
| 18 | u64 cell id, complete |
| 19 | u32 tracking area code, complete |

**[M]** Id, area, network and band are equal to the cell known from 9/519 and 9/775. Part 4 has no layout in aristoteles; it was found by measuring.
For a SIM without service the technology is 0, and network, cell and area are all ones. In some packets parts 18 and 19 are all ones although there is a cell (`notes`). Then part 4 @8 is used, as an incomplete id.

### 4.3 The number of the technology, and when it is wrong

`IBIRat` (`enum:1927`): 0 none, 1 2G, 2 3G, 3 4G, 4 CDMA 1x, 5 EV-DO, 6 and 7 mixed forms of these, 8 5G. **[M]** for 0, 3, 8; **[P]** for 1, 2.

**[M]** In a few 9/520 the technology field already (or still) named the other technology, while id, area, band and kind of area belonged to the old cell. Therefore the technology is found in this order:

1. If the kind of area (@64 or part 17) and the band agree with each other (1 with 101 to 283, 2 with 285 and up), the technology follows from them.
2. An id from 2^28 to below 2^36 is 5G, if the technology field is 0 to 3 or missing.
3. Otherwise the technology field decides.

### 4.4 Order around a change (for the program, not for the reader)

9/769 names the new cell. A 9/519 within the next 0.1 s often still names the old one; then 9/775 and the next 9/519 name the new one **[M]**. A single 9/519 right after a 9/769 is no evidence of a change back.

---

## 5. Received power

### 5.1 9/772 `IBINetRadioSignalIndCb` (`dylib:15040`, `over:1576`)

| Part | Length | Content | Mark |
|---|---|---|---|
| 2 | 1 | strength index | [M] |
| 3 | 1 | quality index | [M] |
| 4 | 4 | highest strength index: tells the scale | [M] |
| 5 | 4 | highest quality index | [M] |
| 6 | 4 | technology of the serving cell | [M] |
| 7 | 1,120 | older iOS, in no source, unknown | [P], in a public capture |
| 8 | 52 | serving cell, older iOS | [P] |
| 9 | 72 | serving cell; its first 52 bytes are laid out like part 8 | [M] |
| 10 | 4 | technology of a second cell: 8 in 4G samples, else 0 | [M] |
| 11 | 52 | that second cell, 5G beside 4G | [M] |
| 12 | 1,032 | newest iOS, unknown, never seen | [D] |

**The cell a sample belongs to** (part 9, else part 8):

| Technology | cell id | channel | physical id | width |
|---|---|---|---|---|
| 4G | u32 @32 | u32 @36 | u16 @40 | u8 @42, resource blocks |
| 5G (part 9 only) | u64 @60 | u32 @52 | u16 @56 | - |
| 2G, 3G | bytes 0 to 15 and 16 to 31, **layout not known: leave unread** | | | |

**[M]** Id, channel and physical id are equal to a cell known from 9/519, 9/775 or 9/520, except when the 4G cell id is 0 = not known. Blocks of the other technologies are filled with ones. Bytes 43 to 51 (4G) hold further measured values, and u32 @68 (5G) is probably noise: not needed. The network is not in this message.
Part 8 is accepted with 52 bytes and part 9 with 72 or more, nothing shorter.

**Part 11**: strength u8 @0, quality u8 @1, maxima u32 @4 and @8, channel u32 @32, physical id u16 @36. It is filled only at times, otherwise all ones **[M]**. It never has a cell id.

### 5.2 Scales

The index is the 3GPP report value. The power in dBm is the lower edge of the step:

| Technology | Maximum in part 4 | dBm | Source | Mark |
|---|---|---|---|---|
| 5G (SS-RSRP) | 126 | index - 157 | TS 27.007 8.69 `<ss_rsrp>` | [M] by comparison with the text of the log |
| 4G (RSRP) | 97 | index - 141 | TS 27.007 8.69 `<rsrp>` | [M], but weakly. The upper edge would be -140. The step is 1 dB; the lower edge is a choice of this project, as for 5G |
| 2G (RXLEV) | 63 | index - 111 | TS 27.007 8.69 `<rxlev>` | [P] maximum 63 and technology 1 in one example |
| 3G (RSCP) | 96 | index - 121 | TS 27.007 8.69 `<rscp>` | [D] |
| 3G (RSCP level -5 to 91) | 91 | index - 116 | TS 25.133 9.1.1.3 | [D]; fits the signed values of the neighbour list [P] |
| any | 31 | 2 x index - 113 | TS 27.007 8.5 (+CSQ) | [D] |

If the maximum is not in this table, or does not go with the technology of part 6, no dBm value is given. An index above the maximum means not measured. Index 0 is the lowest step in the scales of TS 27.007. It is open below, so it gives no value. In the scale with maximum 91 it is an ordinary step (-116).
Quality, if wanted: 5G (maximum 127) index / 2 - 43.5 dB, 4G (34) index / 2 - 20 dB (TS 27.007 8.69) **[D]**.
Neighbour lists use the same scales; for 5G and 4G an index of 0 there means not measured **[M]**.

### 5.3 9/515 `IBINetSingleShotRadioSignalReportingRspCb` (`dylib:13742`): not read

This message gives nothing that 9/772 does not give, so the reader delivers it as `other`. Choice of this project. Its layout was measured and stands here so that nobody has to measure it again.

It has lists of a count u32 @0 and room for 32 entries: part 3 2G (580 bytes), 4 3G (1,156), 5 4G (4 + 32 x 48 = 1,540), 8 5G (4 + 32 x 44 = 1,412), 9 5G V2 (4 + 32 x 48 = 1,540). Layouts by measuring **[M]**, in no other source:

| Entry | network | area | cell id | channel | physical id | strength index |
|---|---|---|---|---|---|---|
| 4G | @4 | u32 @12 | u32 @16 | u32 @20 | u16 @28 | u8 @30 |
| 5G, both parts | @4 | u32 @12 | u64 @16 | u32 @24 | u16 @32 | u8 @35 |

The first entry is the serving cell. Entries without identity have ones there. Unused entries hold patterns of ones and zeros, not only zeros, so the count decides. Parts 5 and 9 have the same length and are told apart by their number.

---

## 6. Connection and encryption

### 6.1 9/809 `IBINetRadioConnectionStateIndCb` (`dylib:16050`)

Part 2 u32: 1 connected, 0 idle. Part 3 u32: technology, almost always that of the last 9/772 **[M]**. The message repeats the state, so not every one is a change.

### 6.2 9/770 `IBINetConnectionInfoIndCb` (`dylib:15006`)

Part 2 u32 `is_connected`, part 3 u32 `is_enciphered`, part 5 u32 domain (1 CS, 2 PS, 3 both; `enum:784`).

What was measured **[M]**, on a small number of connections:

- Part 2 was always 0, **also while 9/809 said "connected"**.
- `is_enciphered` = 1 comes from shortly before to shortly after the beginning of a connection, in most connections. Some connections have no report at all, a long one among them.
- `is_enciphered` = 0 comes, as a rule, shortly **before** 9/809 reports the end of the connection.

**What follows:**

- `is_enciphered` = 0 alone is the normal end of every connection. It is **not** a sign of missing encryption.
- Part 2 contradicts its name on the phone measured **[X]**. A rule "connected = 1 and enciphered = 0" is safe against false alarms, but may never fire on such a modem.
- The reader delivers both parts as they stand (`connected` from part 2, `enciphered` from part 3).
- A connection with encryption switched off would show as 9/809 connected and no 9/770 with 1 afterwards. This was never observed, and ordinary connections can look like that too. **Not usable as an alarm.**

### 6.3 3/569 and 3/786, data traffic

- 3/569 `IBICallPsSecurityStatusRspCb` (`dylib:5842`) is the reply to 3/313: part 3 u32 result (0 = answered), part 4 u32 `valid_mask` (`dylib:5865`), part 9 u8 `is_conn_encrypted` (`dylib:5900`).
- 3/786 `IBICallPsSecurityStatusInd` (`dylib:7358`): part 2 u32 `valid_mask` (`dylib:7374`), part 7 u8 `is_conn_encrypted` (`dylib:7409`). Never seen **[D]**.
- Parts 5 to 8 of 3/569 and 3 to 6 of 3/786 (8 bytes each: encryption, temporary identity, capabilities, paging with permanent identity) would be interesting. They were never sent, and their layout is not known.

**[M]** `is_conn_encrypted` was 1 every time, **also for a SIM without service**, which had no connection at all. So **1 proves nothing**. 0 was never seen; by its name it means "not encrypted" **[D]**. An idle phone answers 1, so the known harmless reason for a 0 is absent. Whether there are others is not known.

**What the reader delivers.** Choice of this project, except for the first point:

- Result of 3/569 not 0: `failed`. Result missing: no statement.
- `valid_mask` there and 0: nothing in the message is declared valid, so there is **no statement** (`enciphered` missing) **[D]**.
- `valid_mask` not there, or not 0: the value counts. 1 = enciphered, 0 = not enciphered, anything else no statement. A mask whose length is not 4 bytes is left unread and counts as not there.
- **What the single bits of the mask mean is not known.** So it is not known either which bit belongs to `is_conn_encrypted`: also with a mask that is not 0, this value may be one that is not valid.
- `connected` is always missing, because these messages do not name a radio connection. The program asks for one before it reports anything.

---

## 7. Registration and rejects

### 7.1 7/769 `IBINetRegistrationInfoIndCb` (`dylib:11581`) **[M]**

| CS | PS | Type | Meaning |
|---|---|---|---|
| 2 | 5 | u32 | status, table below |
| 3 | 6 | u32 | cause, own enumeration of the modem, 7.3 |
| 4 | 7 | u32 | error: **the 3GPP cause number**, 255 = none (7.4) |
| 16 | 17 | u32 | cause was updated: 1 new, 0 as before |
| 25 | 26 | u32 | reject is internal: 1 = by the phone itself |

Part 8 is the mode (0 automatic, 1 manual). Part 10 has 12 bytes: network (8 bytes as in 4.1) and technology u32 @8 (`codec/IBIPlmnWAcT.lua:17-28`). Part 11 is the band as in 4.1, part 12 roaming, part 19 the kind of area. Part 30 (12 bytes, area identity) was never sent, and its layout is not known. The message names no cell and no area code.

### 7.2 7/539 `IBINetGetRegistrationInfoRspCb` (`dylib:11055`): reply to 7/283 **[M]**

Part 3 CS status, 5 CS error, 6 PS status, 8 PS error, 9 mode, 11 network and technology, 13 roaming, 26 PS internal, 32 CS internal. **It has no cause and no "new" part**, so it is used for the state. An error number other than 255 would be a reject; never seen.

Status (`enum:1715`): 0 normal service, 1 failure, 2 limited service, 3 no service, 4 not registered, 5 service disabled, 6 detached, 7 emergency only (PS), 8 emergency limited (PS), 9 registered for SMS only, 10 registration in progress. **[M]** for 0, 3 and 6, by comparison with the text of the log. Registered: 0 and 9; 10 unknown; all others no.
On 5G the CS status is 6 (detached) while the PS service is normal. That is no fault.

### 7.3 Who gave the cause

`by` says who refused. There are four grounds, in this order:

1. Error number 20, 21, 23, 24, 26 or 71 in part 4 or 7: the phone, whatever the flag and the cause say. By the definitions of 3GPP (TS 24.008 annex G, TS 24.301 annex A, TS 24.501 annex A) only the phone gives these numbers: it sends them **to** the network when an authentication or a security check fails. See 7.4. **[D]**
2. Part 25 or 26 is 1: the phone (`by` = phone), whatever the cause **[M]**. Exception: cause 17 without an error number is no reject at all (`none`).
3. Any other error number 1 to 254 in part 4 or 7, and the flag is not 1: the network. Apart from the numbers of point 1, a 3GPP cause comes from a network.
4. Otherwise the name of the cause decides (`enum:1689`):

| No. | Name | flag = 0 | flag missing | Ground |
|---|---|---|---|---|
| 0 | NOT_REGISTERED | missing | missing | a state, no refusal |
| 1 | INVALID_SIM | network | missing | networks say "illegal MS", "IMSI unknown" (TS 24.008 10.5.3.6); a phone also finds a bad SIM itself |
| 2 | N_REG_REQ | missing | missing | meaning of the name unclear |
| 3 | NO_CELL | phone | phone | nobody was asked |
| 4 | NO_CARRIER | phone | phone | nobody was asked |
| 5 | PLMN_SEARCH | phone | phone | |
| 6 | PLMN_SEARCH_ENDED | phone | phone | |
| 7 | AUTH_FAILURE | network | missing | either side can fail the authentication |
| 8 | POWER_DOWN | phone | phone | |
| 9 | FORB_PLMN | network | network | a network gets into the "forbidden PLMN list" by its own refusal with cause 11 (TS 24.008 4.4.4.7) |
| 10 | FORB_LAI | network | network | likewise with causes 12, 13, 15 (same clause); seen in the public example |
| 11 | DETACHED | missing | missing | both sides can detach |
| 12 | DISABLED | phone | phone | |
| 13 | INVALID_PARAMETER | phone | phone | error of the request inside the phone |
| 14 | REJ_BY_NETWORK | network | network | the name |
| 15 | INTERNAL_FAILURE | phone | phone | "internal"; **no source says that a network gave it** |
| 16 | ATTACH_TEMP_BARRED | network | missing | the cell bars access, or a timer in the phone runs |
| 17 | NO_CAUSE | none | none | |
| 18 | ATTACH_NOT_ALLOWED | network | missing | |
| 19 | REGISTRATION_IN_PROGRESS | phone | phone | a state |
| 20 | USER_ABORT | phone | phone | |
| 21 | DUAL_SIM_CONFLICT | phone | phone | |
| 22 | NO_CARRIER_DUAL_SIM_CONFLICT | phone | phone | |
| 23 | CSG_UNAUTHORIZED | network | missing | network cause 25 exists; the phone also checks its own list |
| other | the number | missing | missing | |

The names have the prefix `IBI_NET_REGISTRATION_REJECT_CAUSE_`. Except for numbers 4, 10 and 17 the table is **[D]**: a judgement on names, and so a choice of this project.
Flag = 0 **alone** is no reject. It is also 0 in replies 7/539 of a SIM without service.

`isNew` is bit 0 of part 16 or 17. `place` is the network of part 10; the message has no area code.

### 7.4 The 3GPP cause number **[P]**, one example

The public example `RegistrationController_2` is a real reject: both domains have status 2 (limited service), cause 10 (FORB_LAI), **error 15**, updated 1, internal 0, on 4G. Cause 15 is "no suitable cells in location area / tracking area" (TS 24.008 table 10.5.95; TS 24.301 table 9.9.3.9.1). Precisely this cause makes a phone enter the area in its list of forbidden areas for roaming (TS 24.008 4.4.4.7), which is what cause 10 says. Two independent fields agree, twice.
It is one packet with altered bits: a strong hint and no proof. In the project's recordings the number is always 255.

Which list applies follows from technology and domain: TS 24.301 for 4G and PS, TS 24.501 for 5G, TS 24.008 for 2G and 3G. The numbers that matter are the same in all.
Range: 1 to 254. With 0, 255 or anything outside there is no number.
The reader delivers it as `cause3gpp` when the network gave the reject (7.3), beside `cause` and `code` of the modem's own cause if there is one. When the phone gave it, the number is left out.
The six numbers of 7.3, point 1, stand in place of the modem's own cause, with the words that the QMI reader uses for them:

| Number | `cause` | `code` |
|---|---|---|
| 20 | authentication code wrong | MAC_FAILURE |
| 21 | authentication out of step | SYNCH_FAILURE |
| 23 | security not acceptable to phone | UE_SECURITY_CAP_MISMATCH |
| 24 | phone refused security mode | SECURITY_MODE_REJECTED |
| 26 | authentication of wrong generation | NON_EPS_AUTH_UNACCEPTABLE |
| 71 | key number already in use | NGKSI_ALREADY_IN_USE |

None of them was ever seen in ARI **[D]**. Whether a modem reports its own refusal in parts 4 and 7 at all is not known. If it does, such a number must not pass for a refusal by a network.

### 7.5 Rejects on the radio level

- 9/808 `IBINetRrcConnectionRejectIndCb` (`dylib:16030`): part 2 s32 cause, optional. The meaning of the numbers is not known, so the raw number is reported. Never seen **[D]**.
- **8/774** `IBINetRRCRejectInd` (`dylib:13366`, group 8): only part 1, the SIM; no cause. Never seen **[D]**. It is easily mixed up with 7/774, which is `IBINetIceManualPlmnModeIndCb` (`dylib:11878`) and has nothing to do with it.

### 7.6 Not in ARI

No message was found for identity requests of the network (IMSI, IMEI). Group 63 "security" concerns the production of the device, not the radio (`dylib:40044-40515`). Part 22 of 7/769 (result of a data session) and 7/522 (fast dormancy) contain "cause" but are no registration rejects.

---

## 8. SMS: 4/769 `IBISmsIncomingIndCb` (`dylib:8666`)

Never seen in the project's recordings. **[P]**: one packet is printed in aristoteles, `assets/wireshark_sms.png`. The layout below was read from it and from TS 23.040.

| Part | Length | Content |
|---|---|---|
| 2 | 1 | protocol and transaction octet |
| 3 | 4 | stored on the SIM |
| 4 | 2 | position there |
| **5** | 184 | the message, below |
| 6 | 4 | domain (0 unknown, 1 CS, 2 IMS; `enum:1432`) |
| 7 | 1 | network source |
| 8 | 4 | 0 = 3GPP, 1 = 3GPP2 (`enum:1191`): with 1 do not read part 5 |
| 9 | 260 | 3GPP2 message, not needed |

Part 5:

| At | Content |
|---|---|
| 0 | u32, 3 in the example, meaning unknown |
| 4 | u8 **L** = number of bytes from @5 on that belong to the message (service centre + TPDU) |
| 5 | u8 **S** = length of the service centre address (type and digits; 0 = none, by the usual rule, not seen) |
| 6 | S bytes service centre: type and digits. **Do not read** |
| 6 + S | the TPDU, L - 1 - S bytes; behind it filler |

**[X]** `codec/IBISmsData.lua:17` starts the TPDU always at 13. The example shows that this is right only for S = 7.
The part is refused when S + 1 >= L or 5 + L > length of the part.

TPDU from the network (TS 23.040 9.2.2.1), positions within the TPDU:

| At | Content |
|---|---|
| 0 | type in bits 0 and 1: 0 = SMS-DELIVER; 3 is reserved and is treated like it (9.2.3.1); **2 = status report, has no TP-PID here**; 1 = other direction |
| 1 | number of digits D of the sender (at most 20: an address has at most 12 octets, 9.1.2.5) |
| 2 | type of that number |
| 3 | sender, (D + 1) / 2 bytes rounded down. **Do not read** |
| 3 + (D + 1) / 2 | **TP-PID** |
| next | TP-DCS, then 7 bytes time, 1 byte text length, text |

**TP-PID = 0x40 is short message type 0**, which the phone must acknowledge and discard without showing it (9.2.3.9): the silent SMS. Only the value 0x40 counts.
If the TP-PID is not reached (cut, D above 20, part 5 absent, other type), `pid` is missing.
Related messages without news for this program are delivered as `other`: 4/260 acknowledgement (`dylib:7864`), 4/262 sending (`dylib:7953`).
It is not known whether SMS over IMS (usual on 4G and 5G) pass through this message at all.

---

## 9. What is not known

1. Everything on 2G, 3G and SMS rests on public examples or on documents, and TD-SCDMA on documents alone.
2. No reject by a network was ever recorded. The 3GPP cause number in parts 4 and 7 rests on one altered example.
3. No message proves that encryption is **off**. 9/770 with 0 is the normal end of a connection. 3/569 says 1 even without a connection; its 0 was never seen, and what the bits of its `valid_mask` mean is not known.
4. The cause numbers of 9/808; the bytes from 60 on in 5G V3 and V4; "deployment type" of 4G; bytes 0 to 31 of parts 8 and 9 of 9/772; parts 7 and 12 of 9/772; u32 @0 of the SMS part; the second value of 9/519 part 3.
5. The meaning of a count of 2 for a 5G serving cell.
6. Whether a 5G cell that was added to a 4G cell is ever listed in the 5G serving parts. It shows in 9/772 part 11 and in the list of neighbours.
7. Only one iOS version was measured closely, beside public examples of an older one. Newer variants have so far been added at the end, with the beginning unchanged.

---

## 10. Messages in one table

| Message | Kind of record | Parts used |
|---|---|---|
| 9/519, 9/521 | `cells`; part 3 not zero: `failed` | 3.2 |
| 9/775, 9/776 | `cells` | 3.2 |
| 9/769 | `cellUpdate` | 1, 2, 3, 4, 13, 14, 16, 17, 23, 24 |
| 9/520 | `currentCell`; part 3 not zero: `failed` | 1, 3, 4, 18, 19 |
| 9/772 | `signal` | 1, 2, 3, 4, 5, 6, 9 or 8 (10, 11 optional) |
| 9/515 | `other` | 5.3 |
| 9/809 | `connection` | 1, 2 |
| 9/770 | `security`, about the connection | 1, 2, 3 |
| 3/569 | `security`, about data; part 3 not zero: `failed` | 1, 3, 4, 9 |
| 3/786 | `security`, about data | 1, 2, 7 |
| 7/769 | `registration` with rejects | 1 to 7, 10, 16, 17, 25, 26 |
| 7/539 | `registration` | 1, 3, 5, 6, 8, 11, 26, 32 |
| 9/808, 8/774 | `rrcReject` | 1, 2 / 1 |
| 4/769 | `sms` | 1, 5, 8 |
| all others | `other` | |

A reply that failed is `failed`, whatever else it holds. The reader gives each record a label: `<group>/<message> <public name without its prefix, if listed>`, at most 40 characters.
