# Testing with a real phone: a checklist

Most of steps 1 to 11 of the first list have worked once, with one iPhone on iOS 27 with an Apple modem (2026-12-30, Linux). Not
checked there: `doctor` with the iPhone unplugged (step 2) and the line that `stopped` prints (step 8). The short
Android list has worked on one tablet. Everything else has so far been tested with made-up phones. This list takes about 15 minutes with an iPhone and
10 with an Android phone; the longer lists for the installed apps can wait. Work from top to bottom; if a step fails, note
its number, do what the last section says, and go on where you can. One failed step is a useful result.

**Before you send anything to anybody.** Never send: a recording (`live-….ndjson.gz`), a log archive, a sysdiagnose, the
address the bridge prints after `open`, or screenshots of the Live, Cells, Events, Timeline or Map tabs. They show where
you were and can hold your phone number. What is safe to send is listed at each step and in the last section.

## iPhone (Linux or Mac, 15 minutes)

You need the iPhone, its passcode, a USB cable that carries data (not a charge-only one), and this repository on the
computer. Open a terminal in the repository's folder.

**Once, before the test**

| | Linux | Mac |
|---|---|---|
| USB service | `sudo apt install usbmuxd` | built in |
| The tool | `uv tool install --managed-python pymobiledevice3` or `pipx install pymobiledevice3` | the same |
| Neither `uv` nor `pipx` there? | `sudo apt install pipx` | `brew install pipx` |
| Python 3.9 or later (`python3 --version`) | there already | if a window offers to install Apple's command line developer tools, accept, and go on when it is done |

If you can, install Apple's Baseband logging profile first ([how](capturing-a-sysdiagnose.md)); without it steps 3 to 7
still work, but show serving cells only. No step tests for missing encryption: an iPhone does not report it reliably
([why](ios-sysdiagnose-findings.md), last section), so do not note the absence of a warning as a good result.

| # | Do this | You should see | If not, send |
|---|---|---|---|
| 1 | `python3 scripts/iphone-bridge.py --selftest` | After half a minute: `selftest PASS` | The last 20 lines |
| 2 | Leave the iPhone unplugged. `python3 scripts/iphone-bridge.py doctor` | ✓ for pymobiledevice3, one ✗ line that says no iPhone is there (Linux: or that usbmuxd is not running) | Output of `doctor --share` |
| 3 | Unlock the iPhone and plug it in. On the iPhone tap **Allow**, and **Trust** with the passcode if it asks (not if it was paired with this computer before). Run `doctor` again. If it says that usbmuxd is stuck, do what the line says | `✓ iPhone: … — paired and trusted`, then after 8 seconds `✓ <n> CommCenter log entries`. With the profile also `✓ <n> baseband packets readable` | Output of `doctor --share`, and what the iPhone showed |
| 4 | `python3 scripts/iphone-bridge.py` | `log stream is up`; the browser opens on the Live tab with a green **Live** and rising numbers for log lines. With the profile the number next to Packets rises as well, and does not say `redacted` | The line that starts with `waiting for the iPhone:`, and whether the browser opened |
| 5 | Switch airplane mode on, wait 10 seconds, switch it off | Within a minute a new entry under Recent readings on the page, and higher numbers next to Log lines. The terminal prints a new `serving` line only if the phone comes back on another cell | The words "no new reading"; the numbers next to Log lines and Packets |
| 6 | Lock the iPhone and leave it for a minute | Log lines keeps rising, if more slowly (so it was with one iPhone) | Yes or no, and any `waiting` line |
| 7 | Unlock, pull the cable out, wait 10 seconds, plug it in again | `waiting for the iPhone: the iPhone was disconnected …`, then `log stream is up` within 15 seconds. The page goes on by itself | The `waiting` lines and how long it took |
| 8 | Press Ctrl+C in the terminal | `stopped — <n> CommCenter entries, <p> packets …; recording: <file>`, and the prompt is back within 10 seconds | The line up to the word `recording`, and how long it took |
| 9 | `python3 scripts/iphone-bridge.py --source replay:<file> --speed 0 --no-browser --exit-when-done --quiet` (with the file from step 8) | `replay finished — <p> packets`, the same number as in step 8 | Both numbers |
| 10 | `python3 scripts/iphone-bridge.py pull -m 30 -o ~/unidentified-test` | `saved …/iphone-logs_<date>.tar (<size>)`. With one iPhone: 13 seconds, 42 MB | The `failed:` line, or time and size |
| 11 | `python3 -m http.server 8123 --bind 127.0.0.1 --directory www`, open http://127.0.0.1:8123 in a browser, choose **Import…** and pick the file from step 10. Do not open `www/index.html` as a file: other files could then read what it stores | "Added … events", and the number of cells at the top of the page. **Capture** tab, "Your captures", column Packets: with the profile more than 0 | These three numbers, no cell ids |

**If you have another 15 minutes:** `python3 scripts/iphone-bridge.py sysdiagnose --wait -o ~/unidentified-test`. When it says
so, press both volume buttons and the side button together for about a second and let go. Expect `the iPhone is
collecting the sysdiagnose`, then `saved …/sysdiagnose_….tar.gz` after 3 to 10 minutes. Note the time and the size.

**Another iPhone helps more than a second run.** Two kinds have never been tried: one with a **Qualcomm modem** (for example an
iPhone 12 to 16, except the 16e) and one with **iOS 18 or older**. Install the profile, take a sysdiagnose, and on a computer
with Rust run `./scripts/sysdiagnose2csv.sh <file>`. Send only the lines from `rows read:` to the one before `wrote`: they are
counts by kind of message. Never send the files it writes next to the archive: they hold cells, times and phone numbers.

**Afterwards** delete what the test wrote. In the browser: Settings > **Erase everything**, at both addresses (steps 4 and 11);
then Ctrl+C in the terminal. On the disk: `rm -r ~/unidentified-test` and the files of today in `~/Unidentified-live`.
To take back the trust: iPhone Settings > General > Transfer or Reset iPhone > Reset > Reset Location & Privacy (it resets
those permissions for all apps, and all trusted computers).

## Android (10 minutes)

You need the phone with a SIM that has service, and the app: the signed APK from Codemagic ([android-release.md](android-release.md)), opened on
the phone or installed with `adb install -r <file>.apk`. If a version signed with another key is on the phone, Android refuses:
uninstall that one first, which deletes its history.

Steps A1 to A5, A7, A8 and A19 have worked on one Android tablet. A modem that names no neighbour cells gives its cell a few points for that.

| # | Do this | You should see | If not, send |
|---|---|---|---|
| A1 | Open the app | The Overview, no error | Step number, phone model, Android version |
| A2 | **Live** tab > **Start capture**. Allow location (**Precise**, while using the app) and notifications | The button turns into **Stop**, and `<n> readings` rises every 5 seconds | What the page says instead; whether the phone's own Location switch is on |
| A3 | Pull down the notifications | "Unidentified is running", with a **Stop** button | Whether you allowed notifications |
| A4 | Note the number of readings. Screen off for 3 minutes, then look again | About 18 more readings: with the screen off Android asks the modem only every 10 seconds | Both numbers; the phone's battery saver setting for the app |
| A5 | Airplane mode on for 10 seconds, then off | Readings stop and start again; the app stays open | Whether it closed or stayed at the same number |
| A6 | Two SIMs only: look at Recent readings | Readings of both SIMs | How many SIMs, how many appear |
| A7 | Press **Stop** in the notification | The notification goes away; the Live tab shows **Start capture** again | Which of the two did not happen |
| A8 | Close the app, open it again | The readings are still there (Overview) | Whether they were gone |

If the app closes by itself, connect the phone to a computer with USB debugging on and send the output of
`adb logcat -d AndroidRuntime:E '*:S'`. It holds only crash reports. Read it first and delete lines of other apps.

### What the Android app shows to others, and what ends it (another 15 minutes)

No emulator or test on a computer can show these. Note the Android version and the maker of the phone with every answer.

| # | Do this | You should see | If not, send |
|---|---|---|---|
| A9 | Start a capture, lock the phone, switch the screen on without unlocking | Nothing of Unidentified on the lock screen. The first release of Android 13 may show "Unidentified is running" | What is shown, Android version |
| A10 | **Live** tab, "Alerts": "notification" ticked, "from" **Watch**. Leave the capture running with the screen off where the phone loses 4G (a lift, a basement), or set the preferred network type to 2G if the phone offers that | If the app raises an alert, the lock screen says "Urgent: open the app to see what changed." and no cell or technology. After opening the app, a banner gives the details | The words on the lock screen; whether the banner came |
| A11 | Tick "show details in notifications" and repeat A10 | Unlocked: the full text. Locked: what the phone's own setting for sensitive notifications says | Both, and that setting |
| A12 | Switch the app's notifications off in the phone's settings, return to the app, **Live** tab | "Notifications are off …" with a button **App settings**, without a restart of the app. The same when only the kind "Rogue cell alerts" or "Capture service" is switched off | What the page says |
| A13 | Capture running, app on screen: open the list of recent apps | An empty card or only the icon, from Android 13 on. Older versions show the last screen: known | Android version, what the card shows (no picture) |
| A14 | Capture running, app in the background: open several large apps and games for 10 minutes, then look at the notification and open Unidentified | The capture ran through; the page may load again | Whether the notification was gone, and the gap in the readings |
| A15 | Share a small CSV file to Unidentified from the file manager, go back, share another one. Then open the app from its icon | Each file is imported once; one Unidentified in the list of recent apps | How many appear, which file was missing |
| A16 | Leave a capture running overnight with battery use "Optimised" | Still running, or a notification "Unidentified has stopped" that asks you to start it again and does not say what the app does | Which of the two, or neither |
| A17 | **Start capture** once more, wait for two readings, then Settings tab > **Delete my history** | The capture notification goes away and the Overview is empty. Close the app and open it again: still empty, and your settings are as before | What was still there |
| A18 | Settings tab > **Erase everything** | The app closes. Opened again it starts like new and asks for location again | Whether it closed, and any message that begins with "Erased, except" |
| A19 | Before A17: **Reference DB** tab, the same as P13 | As P13 | As P13 |

With a computer, USB debugging and a debug build, A14 takes a minute: open `chrome://inspect` in Chrome, choose the page, send
`Page.crash` in the developer tools' Protocol monitor (not tried yet). Once with the app in the background, once on screen.
Expected: the notification stays both times; on screen the page loads again, and a second crash within a minute brings a question.

**Afterwards:** A18 has removed the readings of the test; otherwise Settings tab > **Erase everything**.

## The installed iPhone app (20 minutes, and a walk)

This needs a build from Xcode or TestFlight. On one iPhone the app has opened, imported a
sysdiagnose and downloaded a tower list from OpenCelliD (P13). The other steps have not been gone through on an iPhone yet; there the
app has only been checked against Apple's documentation.

| # | Do this | You should see | If not, send |
|---|---|---|---|
| P1 | In Files, touch and hold a small CSV file > Share or Open in > **Unidentified**. Do it with the app closed, and again with the app open | The import starts, both times | Which of the two failed, iOS version |
| P2 | The same with an attachment in Mail | The import starts | iOS version |
| P3 | Connect the iPhone to a computer it trusts and look at its files in Finder or iTunes | Unidentified is **not** in the list of apps with files | Whether it is |
| P4 | Open the **Map** tab, go to the home screen, open the app switcher | A black card, not the map. After opening it the page is there at once, also after turning the phone | What the card shows (no picture), iOS version |
| P5 | With a passcode, "Show Previews: Always" and, in the **Live** tab under "Radio watch", "alert me when a SIM drops to 2G or 3G" ticked: lock the phone where it falls back to 2G or 3G | "Unidentified" and "Urgent: open the app to see what changed." in the app's language | The words, language of the app |
| P6 | Tick "show details in notifications" in the **Live** tab and repeat | The full text | The words |
| P7 | **Capture** tab: press **I've started it**, lock the phone and wait 10 minutes for the reminder | "Reminder: open the app.", nothing about a sysdiagnose | The words |
| P8 | Start the app and open the **Capture** tab. Install the Baseband profile, or install it again if you have it already, and press **I installed it just now** straight away: the app counts the 7 days from that moment | At the top of the tab first "Baseband profile: not known yet" (the app does not look into the system, it knows only what you or a capture tell it), then "Baseband profile active, expires …" with a date in 7 days | What it says |
| P9 | **Live** tab, "Device track": tick "record significant location changes in the background" and allow location "Always". Close the app with a swipe, move at least 1 km, open the app | The number after "Track points loaded" there has gone up | Whether there is one, distance, iOS version |
| P10 | As P9, but restart the phone first and unlock it only after the walk | Not known: points from before the first unlock may be missing | What is there |
| P11 | Open the **Reference DB** tab. Best on a phone where an earlier test version had looked up cells at Apple | A download and an import, nothing about a lookup at Apple; no set called "Apple Location Services" in the table | What is there instead (no cell ids) |
| P12 | **Settings** > "Your data" > "Privacy: what is kept and what is sent", then **About**, with "Licence texts and the projects used here" open | The same privacy text in both places, readable to the end; the word "Android" nowhere | Which place, language of the app |

| P13 | **Reference DB** tab: choose your country, paste your OpenCelliD token, press **Download & store** (on Wi-Fi). Close the app, open it, look at the tab again | "Downloading…", then "<n> cells stored"; after the restart the same number of cells is loaded. OpenCelliD allows each file only twice a day | The message, without the token; the country; roughly how long it took |

**Two questions that decide about code.** Both need Xcode and a second build.

1. *Is the background mode "location" needed?* Take `UIBackgroundModes` out of `ios/App/App/Info.plist` and both lines with
   `allowsBackgroundLocationUpdates` out of `ios/App/App/LocationTrackPlugin.swift`, then repeat P9 at least twice. If the point
   is recorded each time, both can go; if not, they stay. Do not take them out without this test.
2. *Can the two recordings be protected on a locked phone?* Today the files can be read from the first unlock after a restart on
   (comment in `ios/App/App/PrivateFiles.swift`). Try one new file per batch with the class "complete unless open" and repeat P9
   and P5 with the phone locked the whole time. Only when no entry is missing is the stricter class safe.


## What to send when something fails

1. The step number and what you saw, in your own words.
2. iPhone: the output of

   ```
   python3 scripts/iphone-bridge.py doctor --share
   ```

   It names the tools, their versions, the phone's model and iOS version, and counts. It leaves out the phone's name, your
   account name, ids and long numbers. Read it before you send it.
3. iPhone model and iOS version, or Android model and version; and the name of the mobile operator only if you want to.

If the tool said something the bridge did not understand, the line starts with `the tool reported:`. Copy that line, but
look at it first: it is the tool's own text and could hold a device id.
