# How Unidentified decides (2026-12-30)

This page describes every rule of the analysis engine: what it looks for, why, where the idea comes from, what else
causes the same sign, and which data source can feed it. The rules are in `www/index.html` (`RULES`, `evalRule`,
`evalRuleExt`); their weights and switches are on the Rules tab.

A score is evidence, not proof. No rule here has been tested against a real rogue base station: the attack cases in the
tests are made-up data. On the only real captures available during development (one phone) no
cell reached the Watch level without a reference database.

## 1. What a phone cannot see

- **The conversation with the network.** The decisive evidence is in the signalling messages: an identity request that is
  not followed by authentication, a release that sends the phone to 2G, broadcast information that ranks 2G above 4G.
  An app gets none of this. Tools that read the modem's diagnostic port (EFF's Rayhunter on a hotspot, SnoopSnitch on a
  rooted Qualcomm phone) do. Unidentified reads such messages only where a log contains them.
- **Identity requests on an iPhone.** The rule exists, but iPhone logs do not show these requests. "No identity requests"
  on an iPhone means "not recorded".
- **Missing encryption on an iPhone.** No modem message known to us proves that encryption is off, with an Apple modem or with a
  Qualcomm modem. That the encryption rule stays silent on an iPhone recording proves nothing.
- **Passive receivers.** A device that only listens transmits nothing and leaves no trace on the phone.
- **A perfect copy.** A transmitter that repeats every value of a real cell and appears where that cell is expected
  looks like the real cell. What remains is signal strength and what it does to the phone. The authors of
  [Devilray](https://arxiv.org/abs/2605.19232) built such a configurable attacker to show how much detectors miss.
- **A cell the phone never used or listed.** A brief connection between two readings is lost as well.
- **Interception inside the network.** Lawful interception, SS7 or Diameter abuse, or malware on the phone involve no fake cell.

"No signs of a fake cell tower" therefore means: nothing in this data looks wrong.

## 2. From readings to a verdict

1. Readings are grouped by network code, area code and cell ID. A 4G/5G reading without an area code joins the cell with
   the same ID if only one area is known for it.
2. Every rule returns a strength from 0 to 1, or *not applicable* when the data it needs is missing. Not applicable is
   different from "fine": it adds nothing and is shown as such.
3. Score = sum of weight × strength, limited to 0..100. **Watch** from 15, **Suspicious** from 40, **Likely rogue** from 70.
4. Rules belong to families (*identity*, *radio*, *protocol*, *context*). "Likely rogue" needs rules of at least half
   strength from two families; otherwise the score stops at 69. With identity evidence alone and no reference database it
   stops at 39.

Weights and thresholds were set by hand, guided by the projects in section 6. They are not fitted to measured attacks.

**Missing values.** Logs write "not measured" as 0, -1, 99, 2147483647 or an empty field. These count as missing, never as a
value. Received power is always far below one milliwatt, so only negative signal values are used.

**Days** are calendar days of the device that runs the app. In UTC, one evening in New York can count as two days.

**SDR scans** (grgsm_scanner, srsRAN cell_search, kalibrate, LTE-Cell-Scanner) list what is on the air. They carry no
history of one phone, so rules about the phone's behaviour ignore them, and lines without a cell identity skip identity rules.

**Messages without a cell.** An iPhone log can hold a reject or a silent SMS without saying which cell sent it. The app then uses
the network alone and collects such messages in one entry per network (and area, if that is known), shown as "cell not known". It
is not a tower:

- Only rules about the messages themselves and about events on the phone apply: rejects, silent SMS, identity requests, encryption,
  correlated device anomaly. All rules that need a cell are "not applicable", ephemeral cell and location model included, and so are
  the two that lower the score: the entry cannot be marked as trusted. Three serious rejects alone give it 12 points, one silent
  SMS 15, both together 27.
- Live, every new silent SMS, identity request, missing encryption or non-routine reject in it alerts again, because it can come
  from another cell, as long as the entry has the score from which the user wants alerts. Like any other entry it also alerts once
  per verdict, whatever led to it. The limits for all alerts hold: one round in 2.5 seconds with one notification for the worst entry
  ("2 more flagged"), one per import, and a newer notification about the same entry replaces the older one.
- The timeline shows each message as a moment, not as a period, and the map draws each at its own place: where the phone was. The
  average of messages from different cells would be a place where nothing happened. Nothing of it goes into a community report.
- If not even the network is known, the message is in no list. The import message and the live view then say how many there were.

## 3. Data sources

| Source | Identity, PCI, channel | Signal | Neighbours | Position | Bandwidth | Rejects, silent SMS | Encryption | Identity requests |
|---|---|---|---|---|---|---|---|---|
| Android live capture | yes | yes | yes, few details | yes | LTE, if the modem tells | rejects from Android 15 on, no silent SMS | no | no |
| iPhone log without the Baseband profile | yes, from text lines | partly | partly | no (add a track) | partly | no | no | no |
| iPhone log with the profile, Apple modem | yes | yes | yes | no (add a track) | yes | yes | not reliably | no |
| iPhone log with the profile, Qualcomm modem (never tried on a real one) | yes, but in the packets 5G cell IDs are often incomplete and 4G channels cut to 16 bits | yes | their number, without 5G ones | no (add a track) | not in the packets | yes | no | no |
| Imported table (CSV, JSON) | what the file has | | | | | if the file has it | if the file has it | if the file has it |
| SDR scan | partly | yes, uncalibrated | no | typed in | LTE scans | no | no | no |

The neighbours' signal in the iPhone's *text* lines is not in dBm. It is a 3GPP index: for 5G, dBm = value - 157 (TS 38.133); for
LTE the last digit is missing, so dBm = 10 x value - 135, good to about 5 dB (TS 36.133). In the packets the index is whole: 5G is
index - 157, 4G is index - 141, each the lower edge of a step of 1 dB. The packets of the same moments prove the text's scale, see [ios-sysdiagnose-findings.md](ios-sysdiagnose-findings.md). Zero, other technologies and values outside the
range count as "no value". The serving cell's signal comes from another line, which does not name its cell: about one
reading in four is more than 6 dB away from what the packets say. The rules use medians, which softens this.

Rules that need a **reference database** (imported, downloaded or, in the Android app, looked up on request) stay silent without one.

## 4. The rules

Weight in brackets. "Needs" names the data without which the rule is not applicable.

### Identity family

**Not in reference database** (`ref_unknown`, 25). The cell is missing from the loaded database. Needs: a reference
database that has cells of the same country code (a list for 310 says nothing about a cell of 311), an area code. Source: CellGuard, whose main test is Apple's cell database. *False positives:* new towers, small
cells, gaps in a crowd-sourced or partial database. For 72 hours a cell with known neighbours or known cells of the same area nearby counts
half. Network codes 004, 04 and 4 are treated as the same. *Misses:* a copy of a real cell.

**Far from database location** (`ref_distance`, 20). The phone was much farther from the registered place than a cell
reaches; strength grows from 3 to 20 km. If the average is fine but at least three readings lie beyond 20 km, the rule fires
in full, because a copy used elsewhere would otherwise vanish in the average. Needs: database and positions. Source:
CellGuard, Crocodile Hunter. *False positives:* estimated database positions, large rural cells, a wrong track.

**PCI / channel mismatch with database** (`ref_mismatch`, 20). Known cell ID, different physical cell ID or channel. Needs:
a database with these columns. Source: CellGuard. *False positives:* re-planned cells, stale database.

**Ephemeral cell** (`ephemeral`, 10). Seen once for under 15 minutes in a place where other cells have been known for days.
Needs: a cell identity, positions, and several days of data for full effect. Source: Crocodile Hunter (cell new to a place). *False positives:*
driving past the edge of a cell. With two SIMs the live capture switches between them, which can hide a brief cell.

**Area code inconsistent with surroundings** (`area_mismatch`, 10). No other cell of this operator within 2 km has this
area code. A foreign area code makes phones register, which is when identities are requested. Needs: positions, two or more
other cells. Source: SnoopSnitch (A2, A5). 4G, 5G and 2G/3G number their areas separately; they are compared only where the
operator evidently shares numbers. *False positives:* area borders.

**Location model anomaly** (`location_model`, 15). The app learns per square of about 500 m which cells serve there and how
strong. Fires for a cell that is rare there (under 5 % of the readings and under 5 % of the 10-minute windows), or at half
strength for an unusual signal. Needs: a cell identity, positions on two days with at least 24 hours between the first and the
last, and a place visited in six 10-minute windows. A cell that appears in a single window is therefore rare only after about
three and a half hours of recording there. Source: anomaly detection on signal strength, for example
[arXiv 2207.10999](https://arxiv.org/abs/2207.10999); this model is much simpler. *False positives:* network changes,
rarely visited spots.

**Test or impossible network identity** (`odd_identity`, 15). Four signs:
- *Network code 001* is reserved for tests, and base station software ships with it. Full strength.
- *Network code 999* is for private networks (0.6). *A country code that does not exist*: 1, or 0.4 for a single reading.
- *Factory settings* of srsRAN, OpenAirInterface, OpenBTS/YateBTS or OsmoBSC in area code and cell ID, under any network code: 0.7.
- *A country code from another part of the world* (0.8), only if the usual one was seen within the hour before **and**
  after. Neighbouring regions (Spain and Morocco, Mexico and Guatemala, Turkey and Iraq, American Samoa with its US and its
  own code) are exempt, so borders, flights and ferries stay silent.

Drops to 0.3 when a test, private or unassigned code makes up half of the data, or the cell has been there for three days:
then it is probably a network you use. The factory settings are the values a phone sees: in OpenAirInterface's 4G software
the configured eNB number 0xe00 is the whole cell ID, 3584. Needs: identity only. Source: Crocodile Hunter (country and
network code checks), CellGuard (country check, disabled there), the projects' example configurations. *False positives:*
company networks, laboratories, trade fairs; captures of two phones on two continents merged into one data set (12 points,
below Watch). *Misses:* any attacker who sets a real network code, which is the normal case. A phone also rarely camps on a
foreign code by itself, so this shows up mainly in scans, neighbour data and rejects.

**Same cell ID, different radio details** (`id_conflict`, 15). The same cell ID with another PCI, channel or (4G/5G) area
code, and then the old values again: full strength. A change that lasts counts 0.4, because operators re-plan cells; so does
a pair of values seen side by side for three days, and a 5G cell that differs only in channel. Ignored: single readings; a
stretch under a minute whose PCI and channel belong to another cell seen within ten minutes (phones log the new cell's
values under the old ID during a handover); PCI 0; channel numbers that agree in their lower 16 bits (some iPhone log lines
cut them) or that stand for one frequency in overlapping LTE bands (4 and 66, 12 and 17, 5 and 26, 2 and 25: 3GPP TS 36.101,
table 5.7.3-1). In 2G/3G, only the same area is compared, since cell IDs repeat there. Not applicable to network codes 001,
901 and 999, which many separate networks share: two ships may use the same cell ID. Needs: PCI or channel, no database.
Source: SnoopSnitch A4 ("may happen when cells are reconfigured, but this should be rare"), Crocodile Hunter (same cell, new
area code). *False positives:* a re-planning that is undone before the third day; a table from another app that writes the second
carrier of a connection under the ID of the first. *Misses:* a copy with identical values, or one the phone met only once.
The estimated position on the map then uses only the readings of the copy.

### Radio family

**Low bandwidth** (`bandwidth`, 8). 1.4 MHz: 1, 3 MHz: 0.8, up to 5 MHz: 0.5; or well below what this operator uses for the
same technology. Needs: bandwidth of a 4G/5G cell. Source: CellGuard. *False positives:* rural sites, narrow licences.

**Signal far stronger than neighbors** (`signal_outlier`, 10). 15 to 35 dB above the median of the neighbours, or, without
neighbour values, above other cells seen within five minutes. Only like is compared with like: GSM reports the power of the
whole carrier, LTE and 5G (RSRP) a small part of it, and SDR tools are not calibrated. The comparison with neighbours is
halved while driving fast. Source:
CellGuard; Crocodile Hunter compares with the cell's own history instead. *False positives:* a small cell on the ceiling. *Misses:* a weak attacker that wins by priority.

**Technology downgrade to 2G/3G** (`downgrade`, 15). 2G (1) or 3G (0.6) within ten minutes of 4G/5G on the same operator.
2G does not prove the network's identity to the phone. Reduced while moving fast or with poor GPS. Needs: a phone's own
readings. Source: Rayhunter. The app sees only the result, not the message that caused it. *False positives:* coverage holes, calls on
networks without VoLTE.

**Empty or tiny neighbor list** (`neighbors`, 8). No neighbours: 1, fewer than two on average: 0.4. Halved where the operator
generally shows few. Source: SnoopSnitch (K1). The app sees the neighbours the *phone measured*, not the list the cell
broadcast. With a strong signal a phone may stop measuring neighbours (3GPP TS 36.304), so an empty list
next to a good cell is ordinary. This is the weakest rule here.
From an iPhone's modem packets a list without a neighbour is passed on as "unknown" and never as "none", on purpose: a good part of the cell lists in
everyday recordings names no neighbour, and as "none" they would pull ordinary cells into
this rule. So from packets only the case "fewer than two on average" can arise. The number is also unknown if the log has cut the
packet, because the decoder cannot tell which part is missing.

**2G where 2G was switched off** (`retired_2g`, 15). A 2G cell where the last public network is gone, counted from the
second month after the shutdown. One reading counts half. A wrong entry accuses real cells, so an entry needs a notice that
the shutdown *is done*:

| Network | Last public 2G | Notice |
|---|---|---|
| Japan (440, 441), South Korea (450) | never GSM | other systems were used |
| Singapore (525) | April 2017 | regulator IMDA |
| Taiwan (466) | June 2017 | press report of the regulator's shutdown |
| Macau (455) | August 2019 | regulator CTT, press report on CTM |
| Brunei (528) | June 2021 | regulator AITI, operator UNN |
| Switzerland (228) | September 2023 | regulator BAKOM; the railway code 228-06 is exempt |
| New Zealand (530) | March 2026 | operator One NZ, the last one |
| Hong Kong, codes of the four operators | June 2026 | regulator OFCA |
| Telstra (505-01) | December 2016 | operator; only readings on the mainland, 2G stayed on Christmas Island |
| Optus (505-02), Vodafone (505-03) in Australia | August 2017, June 2018 | operators |
| AT&T (310-410), T-Mobile (310-260) in the USA | January 2017, August 2026 | operators |

Left out on purpose: the rest of Australia (state railways 505-13, 505-16, 505-21 run GSM-R; Norfolk Island 505-10 had GSM
until 2021), other Hong Kong codes (the express rail link runs GSM-R, its code is not published) and the United Arab
Emirates (a shutdown was announced for the end of 2023, no notice says that it is done, and the railway there uses GSM-R).
Needs: identity only. Source: the idea is in CellGuard (disabled there) and Murat; the dates were checked on 2026-12-30.
*False positives:* an unlisted railway or leftover network, a wrong technology label. *Misses:* every country where 2G still
runs, which is most of Europe. The list needs care: remove a country if a network returns, add one only on an operator's or
regulator's word.

### Protocol family

These rules need messages from the modem: an iPhone log with the Baseband profile (rejects and silent SMS), or an import that
has them. The Android live capture has rejects only, from Android 15 on. Rejects, identity requests and silent SMS are shown
as "none" also where the source cannot record them: there it means "not recorded". Only the encryption rule says that it is
not applicable.

**Network reject messages** (`rejects`, 12). Weights per cause: 1 for causes that bar the phone or the subscriber (2, 3, 6,
7, 8, 11, 14), 0.25 for routine ones (12, 13, 15, 16, 17, 22, 25, 27, 40, 62, refused data sessions, and a radio connection
that a busy cell refuses for the moment), 0.6 for the rest or an unknown cause; two serious rejects give full strength. A
number counts as a cause only if the text marks it as one ("cause 17", "#17") or starts with it. 27 (no standalone 5G in the
subscription) and 62 (no network slice for this phone) come from TS 24.501, annex A: ordinary for a SIM without that
service. The number in an iPhone's "RRC connection reject" is not from these lists and is not shown as a cause. For a
registration reject, an Apple modem gives a reason of its own and, by the published definitions, the number of these lists as
well; we have seen that number in one public example only, since our recordings hold no reject by a network. Refusals by the
phone itself are left out, except when authentication or security failed (20, 21, 23, 24 and 26, shown as "by the phone: #20 MAC
failure", and an Apple modem's own word "authentication failure"): a false cell can fail in just this way. Source: 3GPP TS 24.008,
24.301, 24.501, 36.331; CellGuard. *False positives:* roaming, an expired SIM, foreign networks that refuse the phone, which is
normal while it searches.

*What counts as one reject in an iPhone's modem packets.* A modem tells one refusal in several messages and repeats it with every
change of state, and each row would add to this rule. So the decoder makes one row of it:

- It is the same reject if domain (calls or data), technology, network and cause are the same. What one of two messages leaves out
  is no difference, and a technology number that stands in no list counts as left out. The cause is compared by its number if both
  messages have it, otherwise by the modem's name for it; for the phone's own causes that name is "authentication failure". The
  state of the registration does not matter.
- *Apple modem:* the reject lasts until a message says "normal service" or "no reject" for its domain. What the phone tries in
  between does not end it. While it lasts it counts again only if the modem marks it as new and the last row is at least 10 seconds
  old. The reply to a question about the registration (7/539) has no such mark.
- *Qualcomm modem:* Event Report, Network Reject and System Info can all tell the same reject. Within 10 seconds they are one, and
  the first message makes the row, because a row that has gone out live cannot be changed. The same kind of message again is a
  new reject. System Info repeats a reject until it is over, so there only a change of technology, domain, network or cause counts.
  If it names no network at first, the row follows as soon as one is known.
- *Not over, but told again:* after more than an hour without any packet of that SIM nobody knows whether the reject was over, so it
  is forgotten, and the next message about it makes a row. It also makes one in another area than before: the area that the message
  names or, if it says none, that of the serving cell, if it is known. At most one row per area, so that a phone at the border of two
  does not repeat it, and only areas of the same technology are compared. While a phone stays in one place, the same reject gives one
  row, however often the modem repeats it.
- *Which cell:* the serving cell, if it was named within the last five minutes and technology, network and area of the message fit
  it. Otherwise the row names the network without a cell: the one in the message or, if it says none, the one that this SIM's
  packets named last as the network the phone is in (a registration, a serving cell or System Info). A network that refused the phone
  is not that. If no network is known at all, the reject is counted and gives no row.
  If the network of the serving cell becomes known only later and is another one than the message named, an import takes the cell
  out of the row again; a live row has gone out by then and stays as it is.
- *Packets without a usable SIM number* (0 to 15) share one memory, as if they were of one SIM.

**Null or weak encryption** (`cipher`, 20). None (A5/0, GEA0, UEA0, EEA0, NEA0; also EIA0/NIA0, no integrity protection): 1.
Broken (A5/1, A5/2, GEA1, [GEA2](https://eprint.iacr.org/2021/819)): 0.5. The bare word NULL in at least half of all readings
means an empty column. Needs: a source that names the cipher: a text log, for example of SDR software or of the kind Rayhunter
writes, or a table with a cipher column. Source: Rayhunter, SnoopSnitch. *False positives:* emergency calls; countries and old
networks without encryption; A5/1, still common in 2G. *Misses:* on an iPhone, most likely all of it. With an Apple modem, one
message says "encrypted" also without any connection, and the other never says "connected". With a Qualcomm modem, one message
names encryption for 2G and 3G only, and its "none" is also what an idle phone says. An iPhone's "enciphered" alone therefore
leaves the rule not applicable, and the app shows it as "no proof". If an Apple modem ever reports "not encrypted" during a
connection, the rule fires, provided that cell and connection were both named within the last five minutes (a log can have gaps of
days); we have never seen that. So neither "encrypted" nor a silent rule on an iPhone recording means
that the connection was protected. Measurements: [ios-sysdiagnose-findings.md](ios-sysdiagnose-findings.md), last section.

**Identity (IMSI/IMEI) requests** (`identity`, 20). The network asked for the permanent identity. Source: Rayhunter,
SnoopSnitch, [Tucker et al., NDSS 2025](https://www.ndss-symposium.org/ndss-paper/detecting-imsi-catchers-by-characterizing-identity-exposing-messages-in-cellular-traffic/). *False positives:* switching on, a new SIM, landing after a
flight. Rayhunter now also checks whether authentication follows; this app cannot, because its sources do not record it.

**Silent / type-0 SMS** (`silent_sms`, 15). A message that is never displayed, used to locate a phone. It comes through the
operator, so it says little about the cell it arrived on. Source: SnoopSnitch. *False positives:* operator provisioning.
*Limits:* if an iPhone's packets have not named the serving cell within the last five minutes, the message is listed with the
network named last, not with a cell; if no network was named before, it is only counted, and the app says so. No recording of ours holds a packet with
an incoming SMS. Where the message type stands is known from one public example for Apple's and Intel's modems and from
published definitions for Qualcomm's. With a Qualcomm modem the time stamp of the message centre has to be a real date, so a
sender who controls the message centre can avoid the rule there. Whether the modem hands such a message to iOS at all, and
whether messages over IMS, usual on 4G and 5G, pass this way, is not known. "None" is no proof.

### Context family

**Correlated device anomaly** (`device_correlation`, 12). A reboot (1), a battery drop of 8 points within ten minutes (0.6, half
of that from 4 points) or a new access point under a known Wi-Fi name (0.5) within ten minutes of the cell. Bluetooth is left out on purpose: phones and
beacons change their address every few minutes and strangers' devices are everywhere, so an unknown one means nothing. Needs: device
events. Source: none in the literature; it is this app's own idea and shows coincidence, not cause. *False positives:* updates, mesh
Wi-Fi, a crowded train.

### Rules that lower the score

**Marked trusted by you** (`user_trusted`, -25) and **Matches learned baseline** (`baseline`, -20): seen on three days, within
1.5 km, with one PCI and one channel. Two numbers that mean the same LTE frequency are one channel: bands overlap, and an iPhone
writes some channel numbers with 16 bits. The baseline does not apply to a cell that asked for the identity, sent silent SMS,
switched encryption off or rejected the phone for a serious cause. Neither applies without a cell identity. *Risk:* an attacker who stays for days becomes familiar.

## 5. Looked at and left out

- **PCI above 503 (LTE) or 1007 (5G), channels in no band.** A radio cannot send such a PCI and a phone cannot tune to such a
  channel. If they appear, the log or the column mapping is wrong.
- **Reserved area codes (0, 65534).** Logs also write them for "unknown".
- **A second PCI under one channel, PCI collisions.** Normal in dense networks.
- **Authentication order, 2G priorities in broadcasts, incomplete broadcasts** (Rayhunter): not in any data the app receives.

## 6. Sources

- CellGuard: [code](https://github.com/seemoo-lab/CellGuard); Arnold, Hollick, Classen, "Catch You Cause I Can", RAID 2024. This
  app takes ideas for rules from it, not its code: [decoder-provenance.md](decoder-provenance.md).
- Rayhunter: [heuristics](https://github.com/EFForg/rayhunter/blob/main/doc/heuristics.md).
- SnoopSnitch: [catcher_analysis.sql](https://github.com/srlabs/snoopsnitch/blob/master/SnoopSnitch/app/src/main/assets/catcher_analysis.sql).
- Crocodile Hunter: [watchdog.py](https://github.com/EFForg/crocodilehunter/blob/master/src/watchdog.py).
- Murat: [arXiv 2102.08780](https://arxiv.org/abs/2102.08780). Devilray: [arXiv 2605.19232](https://arxiv.org/abs/2605.19232).
- Country codes: ITU Operational Bulletin, list of mobile country codes (E.212), 2017, with later additions from public lists.
  2G shutdowns: the notices named in section 4, found through Wikipedia, "2G".
- Factory settings: example configurations of srsRAN 4G, srsRAN Project, OpenAirInterface, OpenBTS, YateBTS, OsmoBSC.

## 7. Adding a rule

1. Add an entry to `RULES` (id, name, weight, desc, fp), its family to `FAMILY` and a short phrase to `SAY`.
2. Write `evalX(c, X, f)` and call it from `evalRuleExt`. Set `f.s` (0..1) and `f.detail`; set `f.applicable = false` when data
   is missing. `c` is the cell (see `aggregateCell`), `X` the rule index.
3. Never loop over all events or cells inside a rule: it runs once per cell. Put shared work into `ruleIndex` as a `lazy`
   entry; it is built once per run.
4. Text from the data may go into `f.detail` as it is; it is escaped when shown.
5. Add an attack case, the obvious harmless cases and the demo to the `detection rules` part of `scripts/smoke.js`, and update
   the rule count there and in the About text.
