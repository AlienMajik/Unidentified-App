# Where the packet reading and the location lookup come from

Until 2026-12-30 two parts of Unidentified rested on other projects under the GPL-3.0: the reading of modem packets was ported
from [CellGuard](https://github.com/seemoo-lab/CellGuard), and the location lookup followed
[BaseTrace](https://github.com/seemoo-lab/BaseTrace), both by SEEMOO Lab, TU Darmstadt. (The form of the log lines that hold the
packets, `Bin=[…]`, was first learned from BaseTrace too; it is Apple's, and the project's recordings show it.) That was allowed
and was credited. But an app store adds terms that the GPL does not let anyone add to other people's code unless its authors
agree. So both parts were replaced.

This page says what the new parts are based on, how they were made, and what that does not prove. It is not a legal opinion.

## 1. The packet readers

The blocks marked `packet reader: ARI`, `packet reader: QMI` (in `www/index.html` and `scripts/ari2cells.py`) and `packet writer:
ARI` (in `scripts/ari2cells.py`, for the demo session). They turn the bytes of one packet into one plain record. Everything behind
them (the class `Decoder`: which cell a SIM is on, what becomes an event) works with these records only and is Unidentified's own.

### Sources

| Source | Licence | Used for |
|---|---|---|
| [aristoteles](https://github.com/seemoo-lab/aristoteles), commit `25cb9bb5` | MIT | ARI: frame, message and part numbers, enumerations, cell structures |
| [libqmi](https://gitlab.freedesktop.org/mobile-broadband/libqmi), commit `1cad4859`, definition files and enumeration headers; reference of libqmi-glib 1.30.8 | LGPL-2.0-or-later, facts only | QMI: layouts and numbers of the NAS and WMS messages |
| [gobi3k-sdk](https://chromium.googlesource.com/chromiumos/third_party/gobi3k-sdk), commit `825fc302` | BSD-3-Clause, facts only | QMI: the frame around a message, when a packet is to be refused, numbers, several layouts |
| [mcm](https://git.codelinaro.org/clo/le/mdm/mcm), commit `5ee10fc6`: `mcm_nw_v01.h`, `mcm_sms_v01.h` | BSD-3-Clause, facts only | QMI: units and limits of measured values |
| [Qualcomm Telematics SDK](https://docs.qualcomm.com/doc/80-PF458-12), public reference | published documents, facts only | QMI: ranges of measured values |
| 3GPP specifications | published standards | cause numbers, codes of networks and cells, power scales, short messages |
| The project's own iPhone recordings | own data | which of several forms the modem really sends, scales, order of the messages |

aristoteles is by the same laboratory as CellGuard, but it is a separate project with its own licence. The facts, each with its
source, are written down in [decoder-facts-ari.md](decoder-facts-ari.md) and [decoder-facts-qmi.md](decoder-facts-qmi.md).

### How the separation was done

1. **Requirements.** Whoever had worked with the old decoder split it into packet reading and own logic, and described what the
   logic needs from a reader: names and meaning of the fields. It leaves the build of the packets to the sources, but it gives
   three hints: some packets have room for only 32 bits of a 5G cell id or 16 bits of a 4G channel number; one message can hold
   an older and a newer form of the same list; and the writers should decide for themselves about a reject cause named "internal
   failure", which the old decoder had treated as CellGuard does.
2. **Fact sheets.** Two agents who were not to open CellGuard, BaseTrace, the old decoder or any other GPL decoder wrote the
   sheets from the sources above. **This separation has a gap:** both were also given an edited copy of this project's own notes on
   its recordings. References to GPL projects had been cut out of it, but it still described which parts and byte positions the
   old decoder used, one size that had been compared with CellGuard, and (seen by one of them, who reported it) the reject causes
   the old decoder counted as the network's. The author of the ARI sheet checked these points again, on aristoteles and on thousands of
   recorded packets, and contradicted the notes in six places. The sheet names the few facts that still rest on the notes alone.
3. **Writers.** Two other agents, who never opened those notes, wrote the readers and their tests from the sheets, under the
   same rules. Before they began, the lead agent, who knew the old decoder, had settled ten points that the sheets had left
   open; these decisions counted before the sheets and are part of the published ones. Two more checked them against the sheets,
   each with an independent reading of its own, and repaired defects in the code.
4. **Corrections.** After the first integration and after a review, the lead agent gave nine more decisions, eight of which
   changed something (for example: what an encryption message says when it declares nothing valid; which reject numbers only a
   phone can give). An agent under the same rules carried them out and wrote the published fact sheets.
5. **Log check.** The records of all these agents were searched for access to CellGuard, BaseTrace, the old decoder and other
   decoders, once by the lead agent and once by a reviewer who had taken no part. None was found, apart from the notes in step 2.
6. **Comparison of behaviour.** Afterwards the old and the new version read the same two recordings. They name
   the same cells and give the same verdicts. The differences are explained one by one: 4G power is 1 dB lower (the lower edge of
   each step, as for 5G; the measurements do not decide between the two), and statements about encryption without a radio
   connection are no longer used. In some rows the channel width and in a few the number of neighbours is there now, where it was
   missing before.
7. **Comparison of the text.** All program files were compared with all program files of CellGuard (commit `7f34b107`) and
   BaseTrace (commit `746c1c21`): equal runs of 14 or more words and signs, and rare names. The test packets were compared byte by
   byte with those of both projects. A reviewer then read the readers and the project's own logic side by side with both, and with
   the old decoder. A last reviewer repeated it on all files, with shorter runs. In the readers and in the project's own logic
   nothing of theirs was found: what is equal is Apple's (names of functions, the text of log lines, addresses, a file path) or a
   public file format. Four remains were found elsewhere and replaced: in the tests one packet and the beginning of one string in
   two places, and in the app the text of one notification (that the logging profile runs out).

What was lost: the message with number 0x5556 that Qualcomm iPhones send was known only from CellGuard and is not read any more.
Such phones therefore show no channel width, and a 5G cell id often only in part.

### Limits

- **All authors were AI agents of the same model.** It may have met public code in its training, CellGuard and BaseTrace included.
  Rules and log checks cannot rule out that something of it shows. The comparison of the text looks for that; it cannot prove its
  absence. How far copyright protects what such agents write, and so how far this project's own licence binds others, is not
  settled either.
- **One lead agent gave out the work, settled the open points and put the parts together, and it knew both sides.** Its decisions
  for the writers are written into the fact sheets as choices of this project.
- **Names from Apple's software.** The authors of aristoteles extracted the names and sizes of messages and parts from a library
  of iOS. Their MIT licence speaks for their own work. This project uses numbers, sizes and names as facts; whether Apple sees that
  differently is not known.
- **Same facts, similar results.** A packet has one layout. Programs that read it must use the same offsets and numbers.
- **Old versions.** Earlier versions of Unidentified contain the ported decoder, under GPL-3.0 with its credits.
- **Nobody with legal training has looked at this.** Whoever needs certainty should ask a lawyer, or the authors.

## 2. The location lookup (`PB`, `WPS` and `ALS` in `www/index.html`)

The iPhone app does not contain it: `scripts/store-www.js` takes it out of the page and a build check looks for remains. It was
written on 2026-12-30 from two projects under the MIT licence:

- **G**: [GrapheneOS NetworkLocation](https://github.com/GrapheneOS/platform_packages_apps_NetworkLocation), commit `5d3ebf5e`
- **K**: [ALS_Kt](https://github.com/cdr-chakotay/ALS_Kt) by Florian Künzig, commit `73277303`; its message descriptions come
  from G, and it thanks the author of BaseTrace for help with 3G and for feedback. In names and structure it resembles the lookup
  in CellGuard, which in turn credits K for one rule; who followed whom is not visible from outside. So from K alone only four
  facts were taken: cell numbers begin at 0, an accuracy of 0 is no position, 3G cells are asked for in the 2G list, and an answer
  without the asked cell counts for nothing

This is a rewrite, not a clean separation: whoever rewrote it had the earlier version in front of them. What can be checked is
that every value has a place in G or K:

| Value | G: `proto/apple_wps.proto` | K: `apple-location-services.proto` |
|---|---|---|
| Question: 2G and 3G list 1, 4G list 25, 5G list 29, sender 33 | lines 8, 20, 26, 32 | lines 14, 21, 27, 33 |
| Sender: software build 1, product 2 | 35, 36 | 36, 37 |
| Answer: 2G and 3G list 1, 4G list 22, TD-SCDMA list 23, 5G list 24 | 53, 57, 58, 59 | 54, 57, 58, 59 |
| Position: latitude 1, longitude 2, accuracy 3, reach 12 | 63, 64, 65, 72 | 63, 64, 65, 72 |
| 2G/3G cell: country 1, network 2, cell 3, area 4, position 5, channel 11, scrambling code 12 | 77–84 | 78–85 |
| TD-SCDMA cell: the same numbers | 127–134 | 109–116 |
| 4G cell: country 1, network 2, cell 3, area 4, position 5, channel 6, PCI 7 | 117–123 | 98–104 |
| 5G cell: country 1, network 2, cell 3, area 4, position 5, channel 6 | 138–143 | 121–126 |

| Value | G: `ApplePositioningService.kt` | K: `ALSClient.kt` |
|---|---|---|
| Address `https://gs-loc.apple.com/clls/wloc`, POST | lines 102, 39 | lines 41, 154 |
| `Accept`, `Accept-Language`, `Content-Type`, `User-Agent` | 40–46 | 48–51 |
| Head of the question: 1 (2 bytes); locale, service and version, each with its length (2 bytes); 1 (4 bytes); length of the message (4 bytes); high byte first | 57–66 | 195–202, 145 |
| `en-US_US`, `com.apple.locationd`, `15.4.24E248` | 52–54 | 53–55 |
| `macOS15.4/24E248`, `arm64` | 26, 27 | 58, 59 |
| 10 bytes before the message in the answer | 74 | 39 |

| Behaviour | Source |
|---|---|
| Degrees are stored × 10^8 | G `cell/AppleCellPositioningService.kt` 251, 252; K `ALSQueryModels.kt` 54 |
| Latitude −180° means "not known" | G the same file, 248; K the same file, 55 |
| Only a position with an accuracy above 0 and a cell number from 0 up counts | K `ALSQueryModels.kt` 48, 102 |
| 3G cells are asked for in the 2G list | K `ALSClient.kt` 126 and README, "Note on the WCDMA return type" (G uses the TD-SCDMA list) |
| Without a number of surrounding cells Apple sends about 120 | G `cell/AppleCellPositioningService.kt` 167, 168; K leaves the number out for 4G and 5G |
| Encoding of the messages | [protobuf.dev, "Encoding"](https://protobuf.dev/programming-guides/encoding/) |
| Consent, order of the questions, pause between them, time limits, what is stored | Unidentified's own |

What changed with the rewrite: the sender is the Mac that G and K name, no longer an iPhone; the number of surrounding cells and
the Wi-Fi settings are left out; an answer with an accuracy of 0 is not taken as a position any more; the length in the head of
an answer is not looked at, a damaged message is refused instead.

How it was tested: against Google's protobuf library with G's `apple_wps.proto`, both directions, with made-up cells (200
questions, 300 answers with 1,980 cells, 80 cut-off answers). **No question was sent to Apple**, so whether Apple still answers
as G and K describe has to be tried in the installed app.

## 3. The place of the logging profile's file (removed)

Until 2026-12-30 the iPhone app looked whether `/private/var/preferences/Logging/Subsystems/com.apple.CommCenter.plist` exists,
to tell whether Apple's Baseband profile is installed. The path was first taken from CellGuard. The look is gone, and the path
with it: the file lies outside the app's own area, which Apple's review does not allow. The app now learns about the profile
from an imported sysdiagnose or from the button "I installed it just now".

## 4. What remains of CellGuard and BaseTrace

Respect, and credit. The research group behind them showed that an iPhone's logs can reveal false base stations: Arnold, Hollick,
Classen, "Catch You Cause I Can", RAID 2024. Several rules follow ideas of CellGuard; [detection.md](detection.md) names the
source of each. The app reads CellGuard's export files. Their code is not used any more.

## 5. Licence texts

aristoteles, NetworkLocation and ALS_Kt are under the MIT licence. Their copyright lines are in [NOTICE](../NOTICE). The apps
carry them together with the text of the licence in `www/licences.txt`, shown under About; the iPhone app without the two projects
of the lookup, which it does not contain.
