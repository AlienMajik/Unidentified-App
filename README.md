<p align="center">
  <img src="android-icon-src.png" width="180" alt="Unidentified app icon: a flying saucer sending radio waves, with a cell tower in its beam">
</p>

<h1 align="center">Unidentified</h1>

<p align="center">
  <b>Finds signs of fake cell towers (IMSI catchers) in what your own phone records.</b><br>
  iPhone · Android · Linux, Mac or any browser · English, Spanish, German · GPL-3.0
</p>

A fake cell tower pretends to be your network so that your phone connects to it. Whoever runs one can find out that you
are there and, on old 2G connections, can listen in. Unidentified looks at the cells your phone used, scores each one with
twenty rules and explains in plain words why a cell looks normal or not.

All analysis happens on your device. There is no account, no advertising, no analytics and no server of the project.
**A high score is a sign, not proof,** and a low score does not prove that nobody listened: see
[What it cannot do](#what-it-cannot-do).

**Contents:** [What's new](#whats-new) · [Which way suits you](#which-way-suits-you) · [Install](#install) ·
[First steps](#first-steps) · [Check an iPhone](#check-an-iphone-with-a-capture) · [iPhone live by USB](#watch-an-iphone-live-by-usb) ·
[Android live](#watch-an-android-device-live) · [Other files](#import-other-files) · [Every tab](#every-tab-explained) ·
[Results](#understand-the-result) · [Community server](#share-within-a-group-optional) · [Limits](#what-it-cannot-do) ·
[Privacy](#privacy-and-erasing) · [Problems](#when-something-does-not-work) · [Developers](#for-developers)

## What's new

**December 2026** (Android 1.0.4, and the next TestFlight version for iPhone)

New:
- **iPhone live by USB.** Connect the iPhone to a Linux or Mac computer and watch every cell being scored as it is used.
- **Capture assistant.** Leads through an iPhone capture in three steps, counts down until the file is ready and reminds you
  before Apple's logging profile expires.
- **Radio watch** in the iPhone app: tells you when a SIM drops to 2G or 3G while the app is running.
- **Three new rules,** twenty in all: test or impossible network codes, one cell ID used by two different cells, and 2G in
  places where 2G has been switched off.
- **Offline street maps,** so that looking at the map tells nobody where you are.
- **"What now?"** Plain advice for every flagged cell, and instructions for turning off 2G on your phone.
- **Shortened reports** without cell IDs, exact places and times, for passing on.
- **The whole app in Spanish and German.**
- **Two ways to erase:** "Delete my history" and "Erase everything". Notifications no longer name cells unless you allow it.
- **iPhones with a Qualcomm modem** are decoded too. This has never been tried with a real capture.
- **A signed Android app** for download, without Google Play.

Fixed:
- The download of tower lists from OpenCelliD failed with "Load failed" although the network was fine. The apps now fetch the
  list themselves, and lists with millions of towers load in seconds. The download has worked on an Android tablet; on an
  iPhone it has not been tried yet.
- Android tablets that use a SIM only for data were refused.
- Fewer false alarms: a 4G cell shown as 5G during a change of cell, "not measured" taken for "no neighbours", one
  rejection counted several times, real cells of a country that is not in your tower list, and the second cell of a familiar
  place reported as unusual after a long recording on the first.
- Analysis is much faster: 50,000 readings take less than half a second.
- Android keeps recording with the screen off, reads every SIM and says so when notifications are switched off.
- Two open tabs no longer overwrite each other's history.
- A security and privacy audit had 70 findings, none of them critical; 59 are repaired. What is left open, and why:
  [the audit](docs/security-audit-2026-12-30.md).

## Which way suits you

| You have | Do this | You get |
|---|---|---|
| **An iPhone** | Install the app and [share a capture with it](#check-an-iphone-with-a-capture) | The cells of about the last half hour. With Apple's free logging profile also rejections by the network and silent SMS |
| **An iPhone and a Linux or Mac computer** | [Connect it by USB](#watch-an-iphone-live-by-usb) | The same, live, as long as the cable is connected |
| **An Android phone, or a tablet with a SIM** | [Install the app and start the capture](#watch-an-android-device-live) | Live, also with the screen off |
| **A file** from another tool | [Import it](#import-other-files) in any version | The analysis of that file |
| **Nothing yet** | Press **Demo** at the top | A made-up capture with two fake towers, to look around |

## Install

### iPhone (iOS 15 or later)
The app is being tested through Apple's TestFlight and is not in the App Store yet. You need an invitation from the project.
1. Install **TestFlight** from the App Store.
2. Open the invitation on the iPhone and tap **Accept**, then **Install**.
3. New versions appear in TestFlight. Each one works for 90 days.

### Android (7.0 or later)
The app is not in Google Play. You install it from a file and need no Google account.
1. On the phone, open [Releases](https://github.com/AlienMajik/Unidentified-App/releases) and download `unidentified-<version>.apk`.
   If nothing is listed there, the first release has not been published yet; [developers can build the file](docs/android-release.md).
2. Open the file. Android asks whether this source may install apps: allow it, go back, tap **Install**. Play Protect may say
   that it does not know the app; choose to install it anyway.
3. Afterwards, switch the permission to install unknown apps off again.

With a computer and USB debugging: `adb install -r unidentified-<version>.apk`. To make sure that the file is complete, put the
`.sha256` file next to it and run `sha256sum -c unidentified-<version>.apk.sha256`. An update keeps your history. If Android
says that the app conflicts with an installed one, that one was signed with another key: uninstalling it first deletes its history.

### Linux or Mac, for an iPhone by USB
You need Python 3.9 or later and one more tool, `pymobiledevice3`.
```
sudo apt install git pipx usbmuxd          # Debian, Ubuntu. On a Mac: brew install pipx
pipx install pymobiledevice3
git clone https://github.com/AlienMajik/Unidentified-App.git
cd Unidentified-App
python3 scripts/iphone-bridge.py doctor    # says what is missing
```

### Any browser, for files
```
cd Unidentified-App
python3 -m http.server 8123 --bind 127.0.0.1 --directory www
```
Open http://127.0.0.1:8123. Use this address instead of opening the file `index.html` directly: other local pages could read
what such a page stores. A hosted copy can be installed from the browser menu ("Add to Home Screen" or "Install app") and then
also opens without a network.

## First steps
1. Press **Demo** at the top. You see a made-up capture with two fake towers. Tap **See why** and look around; **Exit demo** ends it.
2. Open **Settings** and choose language, theme and time zone.
3. Look at **Protect this phone** there, and turn off 2G if your phone allows it. That is the most effective protection.
4. Check your own phone, as described next.

## Check an iPhone with a capture
An iPhone lets no app see its cells. It does write them into a log, and a *sysdiagnose* is a copy of that log. The **Capture**
tab leads through all of this.

**Once a week: Apple's logging profile.** Without it you see which cells were used. With it you also see rejections by the
network and silent SMS.
1. In the **Capture** tab press **Get the profile**, sign in with your Apple Account and download the Baseband profile for iOS.
2. Open the iPhone's **Settings**, tap **Profile Downloaded**, then **Install**. Do it within 8 minutes.
3. Back in the app, press **I installed it just now**. The profile removes itself after 7 days; the app can remind you the day before.

**Each capture:**
1. Press both volume buttons and the side button together for about a second and let go. Do it within half an hour of what
   you want checked. In the app press **I've started it** to get a countdown.
2. Wait about 10 minutes.
3. Open **Settings → Privacy & Security → Analytics & Improvements → View Analytics Logs** (up to iOS 26: *Analytics Data*),
   search for `sys` and open the newest entry. While its name starts with `IN_PROGRESS_`, wait.
4. Tap the share button and choose **Unidentified**. Keep the app open until the result appears.

The file has 300 to 500 MB. It is read on the phone and uploaded nowhere. **It contains your phone number and the IDs of your SIM
and phone, so do not pass it on.** All details and what to do when it fails: [docs/capturing-a-sysdiagnose.md](docs/capturing-a-sysdiagnose.md).

## Watch an iPhone live by USB
1. Unlock the iPhone and connect it with a cable that carries data. Tap **Allow**, and **Trust** if it asks.
2. In the project folder check the connection, then start:
   ```
   python3 scripts/iphone-bridge.py doctor
   python3 scripts/iphone-bridge.py
   ```
3. Your browser opens with the **Live** tab. To test it, switch airplane mode on for 10 seconds and off again: a new reading
   should appear within a minute.
4. Press Ctrl+C in the terminal to stop.

| Command (after `python3 scripts/iphone-bridge.py`) | What it does |
|---|---|
| *(nothing)* | Live analysis, recorded to `~/Unidentified-live` |
| `doctor` | Checks computer, cable and phone and says what to fix. Add `--share` for a version without names and IDs that you can send to somebody |
| `pull -m 30` | Fetches the last 30 minutes of the log. Takes seconds and needs no sysdiagnose |
| `sysdiagnose --wait` | Waits for a sysdiagnose that you start on the phone, then copies it |
| `--source demo` | Shows a made-up session without an iPhone |
| `--source replay:<file>` | Plays a recording again |
| `--no-record` | Keeps no recording |

While the bridge is running, the **Capture** tab can also **Fetch the recent log** at the press of a button. The logging profile
helps here too. Recordings are as private as a sysdiagnose. More: [docs/ios-live-capture.md](docs/ios-live-capture.md).

## Watch an Android device live
You need a SIM with service, and **Location** switched on: Android shows cell IDs to apps only then. Mobile data is not necessary.
1. Open the **Live** tab and press **Start capture**. Allow **precise** location and notifications.
2. The number of readings rises about every 5 seconds; you can change the interval. With the screen off, Android asks the modem only
   about every 10 seconds.
3. Choose under **Alerts** whether you want a notification, vibration or sound, and from which verdict on.
4. Press **Stop** in the app or in its notification to end the capture. Your readings stay.

If the phone stops the capture after a while, set the battery use of Unidentified to "Unrestricted" in the phone's settings.
Continuous capture costs battery. The app works without Google Play services and without root.

## Import other files
Press **Import…** at the top and choose one or more files, or drop them on the page. The app recognises the type by itself.

| File | Examples |
|---|---|
| iPhone | `sysdiagnose_….tar.gz`, recordings and logs fetched by the USB bridge |
| Other detectors | CellGuard exports (JSON) |
| Tables | Any CSV with columns such as time, mcc, mnc, area and cell. The list of names is in the dialog under **Advanced** |
| Radio receivers | Results of grgsm_scanner and of the srsRAN cell search |
| Where you were | GPX tracks and Google Timeline exports. They give a place to readings that have none |
| Known towers | Lists from OpenCelliD or Mozilla, or any CSV with cell and position |

**Advanced** also lets you choose the type yourself, enter one fixed position, or paste text.

## Every tab, explained

| Tab | What it is for |
|---|---|
| **Overview** | The verdict in one sentence, what to do now, the flagged cells, the rules that applied, and how sure the app is |
| **Live** | Live readings, alerts, and buttons for airplane mode and 2G. On the iPhone also the radio watch and an optional location track |
| **Capture** | The assistant for iPhone captures, the logging profile and the list of your imports |
| **Cells** | Every cell with score, signal, neighbours and days seen. Filter, search and sort; open a cell to see each rule and its reason |
| **Map** | Where cells were seen and where a flagged one probably stands |
| **Timeline** | The score over time, and the periods in which something was flagged |
| **Events** | Every single reading and message |
| **Detection rules** | Switch rules on and off, change weights and limits. The result changes at once; **Reset to defaults** undoes it |
| **Reference DB** | Lists of known towers |
| **Evidence** | Fingerprints of all imported files, to show later that a file was not changed |
| **Report** | A report as text, JSON or CSV |
| **Settings** | Your data, protection of the phone, appearance and language, trusted towers, community server |
| **About** | Limits, privacy, licences |

### Cells you know
Open a cell and press **Mark as trusted tower** if you know that it is real, for example the one on your office roof. In
**Settings** you can trust every cell seen on 3 days or more, or clear the list. The app also learns by itself: a cell that
appears on several days at the same place gets a lower score. So leave your history switched on for a few days.

### Map
Without a street map you see a grid with distances. For streets there are two ways:
- **Offline map (recommended).** Make a file for your area on a computer and open it with **Load map file…**. Nobody learns which area
  you look at. The app shows the finished command under **How to get an offline street map**; instructions: [docs/offline-maps.md](docs/offline-maps.md).
- **Street tiles.** Tick *street tiles*. OpenStreetMap then learns the area you are looking at. Off at first.

Further switches show your track, known towers, the estimated place of flagged cells and reports of your group.

### Known towers (Reference DB)
With a list of known towers the app notices when a cell is not registered, or is registered somewhere else.
1. Get a free token at [opencellid.org](https://opencellid.org).
2. In the iPhone or Android app open **Reference DB**, choose your country, enter the token and press **Download & store**.
   Use Wi-Fi: a country can have up to 200 MB. OpenCelliD allows each file only twice a day,
   and attempts that failed can count too.
3. In a browser this is not possible, because OpenCelliD does not allow it. Download the file there and choose it under **Import a reference file**.

Some countries have several codes, the USA 310 to 316: load the ones that your phone uses. A list is only used for the codes it contains.

No list is complete. A cell that is missing from it is not fake for that reason alone. The Android app can also ask Apple's
location service about the cells your phone used; this is off at first and not part of the iPhone app.

### Reports and evidence
**Report** opens with the shortened version: no cell IDs, exact places or times. Choose **Full, as evidence** for somebody who is to
examine the case. If you want to use a capture as evidence:
1. Keep the original file unchanged.
2. Right after the import, send the newest chain hash from the **Evidence** tab to somebody you trust.
3. Hand over the file, the full report and the records (**Copy as JSON**).

## Understand the result

| Verdict | Score | What it means |
|---|---|---|
| **Trusted** | below 15 | Nothing worth mentioning |
| **Watch** | from 15 | Something is unusual; it often has an ordinary cause |
| **Suspicious** | from 40 | Worth checking |
| **Likely rogue** | from 70 | The pattern of a fake tower. At least two different kinds of signs must agree |

| Kind of sign | Rules |
|---|---|
| Identity | Not in the tower list · far from its registered place · other radio details than registered · seen only briefly · area code does not fit · unusual for this place · test or impossible network code · one cell ID, two different cells |
| Radio | Narrow channel · much stronger than its neighbours · no neighbours · drop to 2G or 3G · 2G where 2G was switched off |
| Messages | Rejection by the network · missing or weak encryption* · request for your identity* · silent SMS |
| Phone | Restart, sudden loss of battery or new Wi-Fi access point at the same moment |
| Lowers the score | Known for several days · marked as trusted by you |

\* Neither an iPhone nor an Android app without root reports these reliably, or at all. They count in imports that contain them.
Live on Android, rejections are seen from Android 15 on, and silent SMS not at all. Every rule with its source and its known false alarms: [docs/detection.md](docs/detection.md).

**If a cell is flagged:**
1. Read the reasons (**See why**). New towers, roaming, SIM problems and crowded networks cause the same signs.
2. Switch airplane mode on if you do not want to be found at that place.
3. Turn off 2G (**Settings → Protect this phone**). In a few countries with old networks, emergency calls can fail while 2G is off;
   the app names them.
4. Until you know more, use Signal or WhatsApp instead of normal calls and SMS.
5. Keep the original file and note where you were.

## Share within a group (optional)
A group can run its own small server and see each other's flagged cells. It needs a Cloudflare account; the instructions are at the top of
[community-worker.js](community-worker.js). Everybody enters its address and the shared token under **Settings → Community layer**
and ticks *allow it*.
- **Share flagged cells** shows you the list first, then sends identity, technology, score, rules, day and the place to about 1 km.
  Never times, never your trusted towers.
- **Load nearby reports** sends the area where the phone was last, rounded to about 50 km.

Nothing is sent until you press one of the two buttons.

## What it cannot do
- **It has never been tested against a real fake tower.** The rules rest on published research and on made-up attacks.
- **It cannot read an iPhone's modem by itself.** The data comes from a sysdiagnose or by USB, and details need Apple's logging profile.
- **It cannot tell reliably on an iPhone whether a connection was encrypted.** That no warning appears proves nothing.
- **It does not see a passive listener.** Somebody who only receives and sends nothing leaves no trace in your phone.
- iPhones on iOS 18 or older probably write their plain-text cell messages in another format that the app cannot read yet.
- In Lockdown Mode an iPhone cannot read captures itself. Open them on a computer or another phone.

What has been tried with real devices so far: one iPhone (capture, USB live, log download, the app from TestFlight)
and one Android tablet. **Reports about other devices help:** [docs/device-test-checklist.md](docs/device-test-checklist.md)
says what to try and what to send.

## Privacy and erasing
Your history shows where you were. It stays on your device, and the app has no lock of its own: whoever can open your phone can read it.

| Goes out only when you | To | What |
|---|---|---|
| tick *street tiles* | OpenStreetMap | The area you look at |
| press **Download & store** (apps only) | OpenCelliD | Your token and the country |
| allow the Apple lookup and start it (Android only) | Apple | The cells your phone used |
| allow the community layer and press a button | The server of your group | Flagged cells, or your rough area |

Whoever runs such a server also sees your internet address.

In **Settings → Your data**:
- **Delete my history** removes what shows where you were and what the app found. Settings, tower lists and the map stay.
- **Erase everything** removes these as well. The app then starts like new.
- Switch off **keep my history on this device** if nothing is to be kept at all.

Files that you saved elsewhere, recordings of the USB bridge in `~/Unidentified-live` and the sysdiagnose in the iPhone's settings
are not deleted by the app. The full text: [docs/privacy.md](docs/privacy.md).

## When something does not work

| What you see | What helps |
|---|---|
| The capture shows cells but no rejections or packets | The logging profile was missing or had expired. Install it and capture again |
| **Profile Downloaded** does not appear | More than 8 minutes have passed. Download it again |
| No sysdiagnose in the list | Wait 10 minutes. If there was no vibration, press the buttons again |
| `doctor` finds no iPhone | Use another cable (some only charge) and unlock the iPhone |
| `doctor` says usbmuxd is stuck | Unplug the iPhone, run `sudo pkill -9 usbmuxd`, unlock the iPhone and plug it in again |
| Android: "Location is switched off" | Switch on **Location** and allow *precise* location for the app |
| Android: no readings | Check that the SIM has service and airplane mode is off |
| OpenCelliD does not accept the token | Compare it with the one in your account at opencellid.org |
| Many ordinary cells are flagged | Load a tower list, let the app learn for a few days, and mark cells you know as trusted |

Still stuck? Open an [issue](https://github.com/AlienMajik/Unidentified-App/issues) with phone model, system version and the exact message.
**Never attach captures, recordings or screenshots with cell IDs:** they can show where you were.

## For developers
The app is one file, `www/index.html`; [Capacitor](https://capacitorjs.com) wraps it for iPhone and Android. How to build, test and
release it, the layout of the project and how the log is decoded: **[docs/development.md](docs/development.md)**.
```
npm ci
npx playwright install chromium
node scripts/smoke.js
```

| Document | About |
|---|---|
| [detection.md](docs/detection.md) | How a score comes about; every rule |
| [ios-live-capture.md](docs/ios-live-capture.md) | The USB bridge |
| [android-release.md](docs/android-release.md) | Building the signed Android app |
| [privacy.md](docs/privacy.md) | What is kept and what can be sent |
| [security-audit-2026-12-30.md](docs/security-audit-2026-12-30.md) | The latest security and privacy audit |
| [decoder-provenance.md](docs/decoder-provenance.md) | Where the decoder for modem packets comes from |

## Licence
Copyright (C) 2026 AlienMajik. Free software under the [GNU General Public License, version 3](LICENSE), without any warranty. The projects
this one builds on, among them [aristoteles](https://github.com/seemoo-lab/aristoteles) and
[macos-UnifiedLogs](https://github.com/mandiant/macos-UnifiedLogs), are named in [NOTICE](NOTICE).
