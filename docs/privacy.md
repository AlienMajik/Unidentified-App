# Privacy

*State of 2026-12-30. This page describes the code in this repository; the function names in brackets say where to check.*

Unidentified works on your device. There is no account, no advertising, no analytics, no crash reporter and no server of the
project. The people who write the app receive nothing from it. Four functions can send something to somebody else in the
Android app; the iPhone app and the page in a browser have three of them. All are off, or wait for you to press a button, until
you decide otherwise.

A short form of this page is in the app itself, in English, Spanish and German: under About, and behind the button "Privacy" in
Settings > Your data (`Privacy` in `www/index.html`). Both have to say the same.

What the app keeps can still harm you if the wrong person gets hold of your device: it shows where you were, and that you use
this app. The app has no lock of its own. How to erase it is described below.

## What is kept on your device

| What | Where | How long |
|---|---|---|
| **History:** readings (time, cell, signal and, if known, the place), the list of imported files (name, time, state of the Baseband profile), location track | The app's database in the web view or browser (IndexedDB) | Until you delete it. With "keep my history on this device" switched off, only in memory until the app closes |
| **Evidence records:** name, size, time and fingerprint (SHA-256) of each imported file | Browser storage (localStorage) | The same: with the history off, only in memory |
| **Trusted towers:** the cells you marked, and when | localStorage | The same: with the history off, new marks are forgotten when the app closes |
| **Answers from Apple** (Android app only): where the cells you asked about are | IndexedDB | The same. An iPhone that still has some from an earlier test version deletes them when a version without the lookup starts for the first time |
| **What you shared:** cell, day and verdict of each report that a community server accepted, so that it is not sent twice | localStorage | The same |
| **Tower lists** you loaded (OpenCelliD or a file) | IndexedDB | Until you delete them, also with the history off |
| **Settings,** with your OpenCelliD token and the address and token of a community server | localStorage | Until you erase everything |
| **State of the capture assistant:** when you made your last sysdiagnose, dates of the Baseband profile | localStorage | Until you delete the history, also with the history off |
| **Map squares** you looked at with "street tiles" ticked | The cache of the web view or browser, which also drops them by itself | In the installed apps until you delete the history, also with the history off. In a browser only the browser can clear them |
| **Notifications,** and on the iPhone the reminders of the capture assistant | The notifications of the phone or computer | Until you dismiss them or delete the history, also with the history off |
| **Offline map** | The web view's file storage or IndexedDB | Until you remove it |

**With the history switched off,** new history is gone when the app closes. This stays all the same, until you press "Delete my history":

- the state of the capture assistant: when you made your last sysdiagnose, and the dates of the Baseband profile;
- in the installed apps: map squares you looked at with "street tiles" ticked, in the cache of the app;
- on Android: notifications that you have not dismissed; on the iPhone: notifications that you have not dismissed, and reminders;
- on the iPhone: the location track and the radio log, if you switched these recordings on;
- what was stored before you switched the history off, if you did not delete it then.

Settings with your tokens, tower lists and the offline map stay until you remove them or press "Erase everything".

In a browser it is different: The browser may keep map tiles you looked at in its own cache; only the browser can clear that.
Notifications can stay until you dismiss them. If you use the USB bridge, its recordings stay on your computer, normally in the
folder Unidentified-live.

The app has the same sentences (`Privacy.stays`), and `scripts/smoke-ui.js` compares them with what is there after a restart. On
Android the capture service also keeps the three small notes named below. Downloaded tower lists and answers of a community server
are kept out of the browser's cache, because their addresses hold your token or the area where you were.

The files you import are not kept: the app reads them, takes the cells out and lets go of them. A file that you share to the
installed app is copied into the app's cache for reading and deleted after the import. On the iPhone the file chooser makes a
copy too; the app deletes it after the import, or at its next start.

**Android only.** While the app is closed, a running capture writes readings into a file of the app, at most 16 MB, and the
page takes them over at the next start. With the history off nothing is written there. Wi-Fi names and addresses leave the
capture service only as salted hashes. The service also remembers its last settings, the salt of these hashes and how often
the phone was started. Backups to the cloud and the transfer to a new phone are switched off for the app (`allowBackup=false`,
`data_extraction_rules.xml`).

**iPhone only.** If you switch on background recording, the app notes where the phone was after larger moves (`track.jsonl`,
about 60,000 points at most). If you switch on the radio watch, it notes changes of the radio technology (`radio.jsonl`, at
most 2,000), and which technology each SIM used last. Both are off at first. These files stay until you delete them, also
with the history off; the app says so next to the switches. They and the app's database are marked as not to be backed up;
Apple calls that mark guidance, not a guarantee. They are encrypted while the phone has not been unlocked since its last
start. After that, a tool that copies files off a phone can get them although the screen is locked. If you expect that,
switch the phone off.

**In a browser.** The history belongs to the address you opened. A page that was opened as a file (`file://`) keeps no
history unless you allow it there, because in Chromium any other HTML file you open can read it. At `127.0.0.1` it can be
read by whatever program uses the same port later. The server the page comes from sees the requests for the page itself.

**On a computer with the USB bridge.** `scripts/iphone-bridge.py` writes recordings and fetched logs to
`~/Unidentified-live`, readable by you only. They hold much more than the app does: subscriber number, phone numbers and SMS
packets can be inside. The app does not delete them; you have to. What the running bridge holds in its memory for the page
and a log it has fetched for it go with both ways to erase described below. A sysdiagnose is just as sensitive, and stays in the
iPhone's settings, where you shared it from.

## Who can receive what, and only after which switch

Whoever runs a server also sees the internet address (IP) of your device and the time of the request. That holds for every
receiver below.

| Function | Android app | iPhone app (App Store and TestFlight) | Page in a browser |
|---|---|---|---|
| Street tiles from OpenStreetMap | yes, off at first | yes, off at first | yes, off at first |
| Tower lists from OpenCelliD | yes, on a button | yes, on a button | no: OpenCelliD lets no web page read its files. You get the file yourself and import it |
| Community layer | yes, off at first | yes, off at first | yes, off at first |
| Lookup of cell locations at Apple | yes, off at first | **not in the app** | shown, but browsers block it: nothing is sent |

The code of the lookup is not in the iPhone app: `scripts/store-www.js` takes it out of the page when the app is built, and the
build stops when the app holds any other page than that one, byte for byte. Tower lists that you import work in every version.

| Receiver | Only after | What is sent |
|---|---|---|
| **OpenStreetMap** (`tile.openstreetmap.org`) | You tick "street tiles" on the map. Off at first; an offline map needs no request | The numbers of the map squares you look at: that shows the area, and up close a few streets. The request can also show that it comes from this app |
| **OpenCelliD** (`opencellid.org`), in the two apps | You enter your own token and press Download | Your token and the code of the country you chose. The app calls itself "Unidentified" there, without phone model or system version (`downloadTowers`) |
| **Apple** (`gs-loc.apple.com`), Android app only | You allow the lookup under Reference DB and press the button | The identity (country, operator, area, cell) of the cells your phone used. Apple knows where they are, so the list shows where you were. No times |
| **A community server** that you or your group chose | You allow it in the settings, enter an address and token, and press one of the two buttons | *Share:* identity, technology, score, verdict, rules and day of each flagged cell and the place to about 1 km. Never a time, never your trusted towers, and you see the list first. *Load:* the area where the phone was last, to half a degree (about 50 km) |

There is no other outgoing connection (search `www/index.html` for `fetch(`, `new Image` and `.request({` to check; the last one
is the lookup at Apple, and `node scripts/store-www.js <new folder>` writes the page of the iPhone app, without it). The page
also talks to the USB bridge on your own computer. With `--lan` the bridge can be reached from your network, unencrypted.

**Community server.** The project runs none. The one in `community-worker.js` is for a closed group: everybody who has the
token can read all reports, and so can whoever runs the server. It stores the reports without time, address or sender and lets them expire 180
days after their day. Cloudflare, which it runs on, and whoever holds that account can see IP addresses. There is no way to
take a report back.

**Reports.** Copying or saving a report gives it to you, not to anybody else. The default report leaves out cell IDs, exact
places, exact times and file names; country, operator, days and the area to about 10 km stay in it. The full one holds
everything.

**Notifications.** In the installed apps the text of an alert is neutral, because it can be read on a locked phone,
unless you choose otherwise. In a browser it names the finding.

**The systems below the app.** TestFlight and the App Store know who installed it. The Android app is not in Google Play; whoever
downloads it from GitHub shows GitHub their internet address. TestFlight sends crash
reports of test versions to the developer, and also tells the developer how often a tester opened the app and, after an
invitation by email, the tester's name and email address ([testflight.apple.com](https://testflight.apple.com/), read on
2026-12-30). Apple and Google pass on crash reports of other versions if you allowed that in the phone's settings. Such a
report holds the program's state in the crash, no history. The app itself adds nothing to it. Android's web view can send
usage statistics to Google; the app switches that off (`MetricsOptOut`).

## Permissions

- **Location.** Android gives apps no cell identities without precise location; that is why the capture needs it. On the iPhone
  it is only asked for the "Me" button on the map and for background recording.
- **Notifications** for alerts and, on Android, for the sign that a capture is running.
- **Camera, microphone** (iPhone): not used. iOS requires the texts because its file chooser also offers to take a picture.

## How to erase it

Settings > Your data has two buttons:

- **Delete my history** removes what shows where you were or what the app found: events, captures, evidence records, the
  track, trusted towers, answers from Apple, the list of what you shared, notifications, reminders and, in the installed apps, the
  files of the capture and the map squares you looked at. Recording stops. Settings, tokens, tower lists and the offline map stay.
- **Erase everything** removes these as well. The app then starts like new.

What no button in the app can reach:

- what was already sent to one of the receivers above;
- reports, recordings and sysdiagnose files that you saved elsewhere or passed on;
- in a browser, map squares in the browser's own cache: clear it in the browser;
- traces that a laboratory may find in the memory chips after a deletion. If you have to expect that, erase the whole phone.

Uninstalling the installed app also removes all it has stored. For a browser, delete the data of the website there.

## Statements for the stores

Answers to the privacy forms for this state of the code. The two apps do not send the same things, so each form has its own
answers: only the Android app has the lookup at Apple. They are cautious on purpose: when in doubt, something counts as
collected, although the developer receives none of it. Look at both forms again when a function changes. Definitions:
[Google Play, Data safety](https://support.google.com/googleplay/android-developer/answer/10787469),
[Apple, App privacy details](https://developer.apple.com/app-store/app-privacy-details/) (both read on 2026-12-30).

**Google Play, Data safety (Android app, with the lookup at Apple).** Only needed if the app is ever offered in Google Play; since
2026-12-30 that is not planned. Google counts what a web view under the app's control
sends, places derived from other data, and everything finer than 3 square kilometres as precise.

| Question | Answer | Why |
|---|---|---|
| Does the app collect or share user data? | Yes | The opt-in functions in the tables above, all four |
| Approximate location | Collected; optional; purpose: app functionality | Map squares, area of the community search |
| Precise location | Collected; optional; purpose: app functionality | The place to about 1 km in a community report is finer than 3 km²; Apple can derive a place from cell identities |
| Shared with third parties? | No, by the exception for transfers that the user starts and expects | Each needs a switch or a button that names the receiver |
| Processed ephemerally? | No | It is not known how long the receivers keep it |
| Encrypted in transit? | Yes | All addresses are https; for the community server the app insists on it |
| Can users request deletion? | No | Nothing that was sent can be taken back; 180 days is more than the 90 Google asks for |
| Everything else (readings, Wi-Fi, history) | Not collected | It is processed on the device only |

**Apple, App privacy (iPhone app, without the lookup).** What can leave the phone: map squares, the country of a tower list with your
OpenCelliD token, and what the community layer sends.

| Question | Answer | Why |
|---|---|---|
| Data used to track you | None | |
| Data linked to you | None | There is no account with us, and we receive nothing. Your own OpenCelliD token does say who you are, but only to OpenCelliD, where you have the account, and only when you press Download. See the note below the table |
| Data not linked to you | Coarse location; purpose: app functionality | Places in reports have two decimals, below Apple's limit of three for "precise"; map squares show what you look at, which need not be where you are. No list of the cells you used goes to anybody; a report names the flagged ones only |
| Everything else | Not collected | It is processed on the device only |

The OpenCelliD token is the one open question in this table. Apple means by "collect" that data goes to the developer or to
partners whose code is in the app, and that they can read it for longer than the request takes. OpenCelliD is no such partner:
you use your own account there. That is why the answer is "None". Whoever wants to be more careful declares "User ID" as
linked to you, purpose app functionality, in the form and in the manifest.

`ios/App/App/PrivacyInfo.xcprivacy` has to say the same as the form, and it does: its list of collected data
(`NSPrivacyCollectedDataTypes`) holds coarse location, not linked to the user, not for tracking, purpose app functionality.
`scripts/ios-stubs/check.py project` compares it with the table above and fails when only one of them is changed. These
answers are a recommendation. The person who submits the app gives the final ones, in App Store Connect, and changes this table
and the manifest if they differ.

**The policy itself.** Apple wants it in two places
([App Review Guideline 5.1.1(i)](https://developer.apple.com/app-store/review/guidelines/#data-collection-and-storage), read on
2026-12-30): easy to find in the app, and as a public web address in App Store Connect. The first is done, see the top of this
page. The public address is that of this page. Google Play asks for a public address as well.

**No other system in the iPhone app.** Guideline 2.3.10 does not allow names of other mobile platforms in an app or its store
texts. `scripts/store-www.js` therefore also takes the texts about Android out of the iPhone app, and its check fails when the
word is left in one. The store description has to keep to that, too.

## Questions

Open an issue at https://github.com/AlienMajik/Unidentified-App/issues, without any data from your phone in it.
