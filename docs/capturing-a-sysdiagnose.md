# Capturing a sysdiagnose on an iPhone for Unidentified

A *sysdiagnose* is the diagnostic archive an iPhone produces on request. It is the only way the app on the phone can
get at the phone's cellular log. This is the short how-to; the Capture tab of the app walks through the same steps. The
facts were checked against the numbered sources on 2026-12-24 and 2026-12-25, those marked [1], [3] and [7] again on 2026-12-30. "Measured" means
measured on one iPhone (iOS 27) and its captures.

**The one rule: capture within about half an hour of what you want checked.** With Apple's logging profile active,
the phone keeps only about the last 30 minutes of baseband packets (measured). Apple's
instructions give the same advice: "Trigger the sysdiagnose as soon as possible after the problem occurs" [2].

## 1. Once a week: install Apple's Baseband logging profile

Without the profile a capture still shows which cells the phone used (identity, PCI, channel, bandwidth, neighbours).
Registration rejects and silent SMS need the profile, because only then does the phone write the modem's packets into the
log in readable form (measured). Whether a connection was encrypted cannot be told reliably from an iPhone's log, not even
with the profile: that the app reports nothing about it proves nothing.

1. On the iPhone, open https://developer.apple.com/bug-reporting/profiles-and-logs/?name=baseband [8], sign in with
   your Apple Account and download the profile listed as "Baseband for iOS/iPadOS".
2. Open Settings, tap **Profile Downloaded**, then **Install** [3]. Do it straight away: "If a profile is not
   installed within 8 minutes of downloading it, it is automatically deleted" [3].
3. Once installed, the profile's name is "Baseband and Telephony Logging" (measured).
4. In the app, open the **Capture** tab and press **I installed it just now**. The app cannot see the profile by itself; this
   way it can show when the profile expires and remind you the day before.

The profile removes itself after **7 days** (measured: the phone logged its removal as "Expired Profile Removal"
seven days after the installation). Reinstall it every week, or on the day you expect to capture. Guides that say
21 days are out of date.

## 2. Trigger

**With the buttons.** Press both volume buttons and the side button together for about a second, then let go. You
feel a short vibration [1]. The phone also takes a screenshot, which you can delete [2]. Do not keep holding: held
for several seconds, the same buttons bring up the power-off and Emergency SOS sliders [4]. (Apple's current guide
says "1 to 1.5 seconds" [1], its 2023 instructions say 250 milliseconds [2]; a short press and release satisfies
both.) A message that begins "Diagnostics are in flight" may appear [1].

**With one tap.** AssistiveTouch has an action named **Analytics** that starts a sysdiagnose [1]. In Settings >
Accessibility > Touch > AssistiveTouch, turn AssistiveTouch on. Then either add the action to its menu (Customize Top
Level Menu > the + button > tap the new placeholder > System > Analytics) [1], or assign Analytics under Custom
Actions to Single-Tap, Double-Tap or Long Press [5]. Using it shows "AssistiveTouch Gathering analytics" [1], and
another message when the sysdiagnose has finished (we have not confirmed that message's exact wording). The button
method tells you nothing when it finishes.

There is no other way to start one on the phone itself. An Apple engineer states: "There isn't an API for collecting
the sysdiagnose" [6], and we know of no Shortcuts action that does it.

## 3. Wait

Usually 3 to 10 minutes; Apple says "Wait 10 minutes" [2]. The finished archive measured had about 400 MB
(measured).

## 4. Find it

- iOS 27: Settings > Privacy & Security > Analytics & Improvements > **View Analytics Logs** [1].
- iOS 26 and earlier: the same path, but the last item is called **Analytics Data** [2].

Tap the search bar and type `sys` [1]. The entry is named
`sysdiagnose_YYYY.MM.DD_HH-MM-SS±ZZZZ_iPhone-OS_iPhone_<build>.tar.gz`, with the local date, time and UTC offset of
the capture. While the phone is still writing it, the name starts with `IN_PROGRESS_`; wait until that is gone.

## 5. Share it to Unidentified

Open the entry, tap the share icon (the box with an arrow, top right) [2] and choose **Unidentified**. The app decodes
the archive on the phone and uploads nothing. Expect one to three minutes. That figure is an estimate: importing a
full-size archive on a physical iPhone has not been measured yet (in desktop Chromium it takes about 20 seconds).

A sysdiagnose is a full diagnostic dump and contains identifiers such as your IMSI, IMEI and phone number. Do not
pass the file itself to anyone you would not hand your phone to. Unidentified reads only the telephony log entries.

## With a computer

A computer with a USB cable can take over steps 3 to 5, or replace the sysdiagnose altogether. From the repository:
`python3 scripts/iphone-bridge.py sysdiagnose --wait` waits for the capture you trigger and copies it,
`python3 scripts/iphone-bridge.py pull` fetches the last 45 minutes of logs without a sysdiagnose, and
`python3 scripts/iphone-bridge.py` streams the cellular log live. Fetched files land in
`~/Unidentified-live`; drop one on the page that the last command opens (leave it running meanwhile). Which of this has run with a real iPhone, and the limits, are in
[ios-live-capture.md](ios-live-capture.md).

## Troubleshooting

- **The import shows cells but no packet data, or says the Baseband profile was probably not active.** The profile
  was missing or had expired when the capture was made. Install it again (step 1) and capture again. The packets of
  the old capture cannot be recovered: the phone never wrote them in readable form.
- **The capture does not cover the event.** More than about half an hour passed before the trigger. Capture sooner.
- **"Profile Downloaded" is not in Settings.** More than 8 minutes passed since the download [3]. Download it again.
- **The profile will not install.** In Lockdown Mode "Configuration profiles can't be installed" [7]: turn Lockdown
  Mode off, install the profile, turn it on again. (Lockdown Mode itself turns off 2G and 3G [7].) With Stolen Device
  Protection on, and unless you are in a familiar location, it "must first be disabled on iOS before installing a
  configuration profile, and then re-enabled once installation is complete" [3].
- **The app says that the modem log was not read because WebAssembly is switched off.** Lockdown Mode does that, and the
  log reader needs it. The capture itself is fine: open the file with the app on a computer or another phone.
- **The power-off or Emergency SOS sliders appeared.** The buttons were held too long [4]. Cancel and press again,
  shorter.
- **No sysdiagnose entry in the list.** If the name still starts with `IN_PROGRESS_`, wait. If there was no
  vibration, the press did not register: trigger again.
- **The import fails on the phone.** Not expected, but not measured either. Copy the archive to a computer
  (`python3 scripts/iphone-bridge.py sysdiagnose`) and drop it on the web app there.

## Sources

1. Apple Platform Support guide, page on using diagnostics (published 2026-10-21):
   https://support.apple.com/guide/platform-support/use-diagnostics-to-research-device-issues-supd3f43814e/web
2. Apple, "Sysdiagnose (iOS)" logging instructions (PDF, © 2023):
   https://podcasters.apple.com/assets/iOS-sysdiagnose-logging-instructions.pdf
3. Apple Support article 102400 (installing a configuration profile): https://support.apple.com/en-us/102400
4. Apple iPhone User Guide, "Use SOS to contact emergency services":
   https://support.apple.com/guide/iphone/contact-emergency-services-iph3c99374c/ios
5. Apple Support article 111794 (AssistiveTouch custom actions): https://support.apple.com/en-us/111794
6. Apple Developer Forums, thread 775543 (answer by an Apple DTS engineer):
   https://developer.apple.com/forums/thread/775543
7. Apple Support article 105120 (Lockdown Mode): https://support.apple.com/en-us/105120
8. Apple Developer, Profiles and Logs: https://developer.apple.com/bug-reporting/profiles-and-logs/?name=baseband
