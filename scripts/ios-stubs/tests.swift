// Runs the logic of ios/App/App on Linux against the stand-in frameworks (scripts/check-ios.sh). This shows that our own
// code does what it should given Apple's answers; it shows nothing about what iOS really answers.
import Foundation
import UIKit
import CoreLocation
import CoreTelephony
import UserNotifications
import WebKit
import Capacitor

nonisolated(unsafe) var failures = 0
func expect(_ ok: Bool, _ what: String) {
    if !ok { failures += 1 }
    print((ok ? "  ok    " : "  FAIL  ") + what)
}
/// Lets the main queue work until `done` or for at most two seconds.
@discardableResult
func wait(_ done: () -> Bool) -> Bool {
    let end = Date().addingTimeInterval(2)
    while !done() && Date() < end { RunLoop.main.run(until: Date().addingTimeInterval(0.01)) }
    return done()
}
func settle() { RunLoop.main.run(until: Date().addingTimeInterval(0.05)) }

let fm = FileManager.default
let tmp = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
func file(_ path: String, _ text: String = "x") -> URL {
    let url = tmp.appendingPathComponent(path)
    try! fm.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
    try! Data(text.utf8).write(to: url)
    return url
}

@main
enum Tests {
    static func main() {
        files()
        track()
        radio()
        inbox()
        script()
        MainActor.assumeIsolated { scene() }
        plugins()
        try? fm.removeItem(at: tmp)
        print(failures == 0 ? "logic: ok" : "logic: FAIL, \(failures) of the checks above")
        exit(failures == 0 ? 0 : 1)
    }

    static func files() {
        let log = tmp.appendingPathComponent("log.jsonl")
        try! fm.createDirectory(at: tmp, withIntermediateDirectories: true)
        expect(PrivateFiles.append(PrivateFiles.line(["t": 1.0])!, to: log) == 8 && PrivateFiles.append(PrivateFiles.line(["t": 2])!, to: log) == 16, "appending creates the file, then adds to it")
        expect(PrivateFiles.entries(of: log, since: 1).count == 1 && PrivateFiles.entries(of: log, since: 0).count == 2, "only entries later than `since`")
        PrivateFiles.append(Data([0x7b, 0xff, 0xfe, 0x0a]), to: log)
        PrivateFiles.append(PrivateFiles.line(["t": 3.5])!, to: log)
        expect(PrivateFiles.entries(of: log, since: 0).count == 3, "a damaged line hides nothing but itself")
        expect(PrivateFiles.line(["lat": Double.nan]) == nil, "a value JSON cannot express is left out, not a crash")
        expect(PrivateFiles.append(Data("x\n".utf8), to: URL(fileURLWithPath: "/dev/full")) == nil, "a full disk is an answer, not a crash")
        let folder = tmp.appendingPathComponent("folder.jsonl")
        try! fm.createDirectory(at: folder, withIntermediateDirectories: true)
        expect(PrivateFiles.lines(of: folder) == nil && PrivateFiles.lines(of: tmp.appendingPathComponent("none")) == [], "unreadable is not the same as empty")
    }

    static func track() {
        let recorder = TrackRecorder.shared, manager = CLLocationManager.stubLast!
        recorder.clear()
        expect(manager.delegate === recorder && !manager.allowsBackgroundLocationUpdates, "nothing runs in the background before the user asks")
        recorder.locationManagerDidChangeAuthorization(manager)
        expect(CLLocationManager.stubCalls.isEmpty, "switched off: the authorisation callback at launch asks for nothing")
        recorder.start()
        expect(CLLocationManager.stubCalls == ["whenInUse"] && !recorder.running, "first ask for when-in-use")
        CLLocationManager.stubStatus = .authorizedWhenInUse
        recorder.locationManagerDidChangeAuthorization(manager)
        expect(CLLocationManager.stubCalls == ["whenInUse", "always", "start"] && recorder.running && manager.allowsBackgroundLocationUpdates, "then for always, and start")
        CLLocationManager.stubStatus = .authorizedAlways
        recorder.locationManagerDidChangeAuthorization(manager)
        recorder.resumeIfEnabled()
        expect(CLLocationManager.stubCalls.count == 3, "started once")
        let now = Date()
        recorder.locationManager(manager, didUpdateLocations: [CLLocation(stub: 50, 8, accuracy: 10, at: now), CLLocation(stub: 0, 0, accuracy: -1, at: now)])
        expect(recorder.count() == 1 && recorder.points(since: 0).first?["lat"] as? Double == 50, "a valid position is stored, an invalid one is not")
        CLLocationManager.stubStatus = .denied
        recorder.locationManagerDidChangeAuthorization(manager)
        expect(!recorder.running && CLLocationManager.stubCalls.last == "stop" && recorder.enabled, "permission taken away: stopped, still wanted")
        CLLocationManager.stubStatus = .authorizedAlways
        recorder.locationManagerDidChangeAuthorization(manager)
        expect(recorder.running && CLLocationManager.stubCalls.last == "start", "permission back: starts again")
        var big = Data()
        for i in 0..<70_000 { big.append(Data("{\"t\":\(i),\"lat\":50.123456,\"lon\":8.123456,\"acc\":100,\"pad\":\"................................\"}\n".utf8)) }
        PrivateFiles.replace(recorder.fileURL, with: big)
        recorder.locationManager(manager, didUpdateLocations: [CLLocation(stub: 51, 8, accuracy: 10, at: now)])
        let left = recorder.points(since: -1)
        expect(left.count == 35_000 && left.first?["t"] as? Double == 35_001 && left.last?["lat"] as? Double == 51, "a track that got too long loses its oldest half")
        recorder.stop()
        recorder.locationManager(manager, didUpdateLocations: [CLLocation(stub: 52, 8, accuracy: 10, at: now)])
        expect(recorder.count() == 35_000 && !manager.allowsBackgroundLocationUpdates, "switched off: a late update is not stored")
        recorder.clear()
        expect(recorder.count() == 0, "cleared")
    }

    static func radio() {
        // As after a restart of the app: the previous run saw LTE on SIM 1, and now it is on Edge.
        UserDefaults.standard.set(true, forKey: "unidentified.radio.enabled")
        UserDefaults.standard.set(["t": 1000.0, "rats": ["0001": "LTE", "0002": "NR"]] as [String: Any], forKey: "unidentified.radio.last")
        CTTelephonyNetworkInfo.stubTechnologies = ["0001": "CTRadioAccessTechnologyEdge", "0002": "CTRadioAccessTechnologyNR"]
        let watcher = RadioWatcher.shared
        PrivateFiles.remove(watcher.fileURL)
        UserDefaults.standard.set("", forKey: "unidentified.radio.hidden")     // the user wants the details in notifications
        watcher.resumeIfEnabled()
        wait { !watcher.entries(since: 0).isEmpty }
        let first = watcher.entries(since: 0)
        expect(first.count == 1 && first[0]["from"] as? String == "LTE" && first[0]["to"] as? String == "Edge" && first[0]["after"] as? Double == 1000, "a fall while the app was not running is logged once, with when it was last fine")
        expect(UNUserNotificationCenter.stubRequests.count == 1 && (UNUserNotificationCenter.stubRequests[0].stubContent as? UNMutableNotificationContent)?.title == "Dropped to 2G", "and alerted")
        CTTelephonyNetworkInfo.stubTechnologies?["0001"] = "CTRadioAccessTechnologyLTE"
        NotificationCenter.default.post(name: .CTServiceRadioAccessTechnologyDidChange, object: "0001")
        wait { watcher.entries(since: 0).count == 2 }
        watcher.resumeIfEnabled()      // an unlock: must not take this run's state for the previous run's
        settle()
        let second = watcher.entries(since: 0)
        expect(second.count == 2 && second[1]["after"] == nil && UNUserNotificationCenter.stubRequests.count == 1, "back to LTE is logged without an alert; a later unlock adds nothing")
        CTTelephonyNetworkInfo.stubTechnologies = [:]
        watcher.refresh()
        CTTelephonyNetworkInfo.stubTechnologies = ["0001": "CTRadioAccessTechnologyWCDMA"]
        watcher.refresh()
        expect(watcher.entries(since: 0).last?["to"] as? String == "WCDMA" && UNUserNotificationCenter.stubRequests.count == 2, "LTE, no service, 3G is still a fall")
        // What a locked phone shows to everybody. First as after an update: the page has not said anything yet.
        UserDefaults.standard.removeObject(forKey: "unidentified.radio.hidden")
        let shown = { () -> String in
            guard let content = UNUserNotificationCenter.stubRequests.last?.stubContent as? UNMutableNotificationContent else { return "" }
            return content.title + ": " + content.body
        }
        let fall = { () -> String in
            for name in ["LTE", "Edge"] { CTTelephonyNetworkInfo.stubTechnologies = ["0001": "CTRadioAccessTechnology" + name]; watcher.refresh() }
            return shown()
        }
        let first2G = fall()
        expect(first2G.hasPrefix("Unidentified: Urgent") && !first2G.contains("2G"), "an alert says that it is urgent and nothing else: \(first2G)")
        let german = CAPPluginCall(stub: ["hidden": "Dringend"]), open = CAPPluginCall(stub: ["hidden": ""])
        RadioWatchPlugin().start(german); wait { german.stubResult != nil }
        expect(fall() == "Unidentified: Dringend", "in the words of the page: \(shown())")
        RadioWatchPlugin().start(open); wait { open.stubResult != nil }
        expect(fall().hasPrefix("Dropped to 2G: "), "the details when the user wants them")
        PrivateFiles.replace(watcher.fileURL, with: Data("{\"t\":1}\n{\"t\":2}\n{\"t\":3}\n".utf8))
        UNUserNotificationCenter.stubRequests.removeLast(UNUserNotificationCenter.stubRequests.count - 2)
        watcher.stop()
        CTTelephonyNetworkInfo.stubTechnologies = ["0001": "CTRadioAccessTechnologyGPRS"]
        watcher.refresh()
        expect(watcher.entries(since: 0).count == 3 && UNUserNotificationCenter.stubRequests.count == 2, "switched off: nothing logged, nothing shown")
        PrivateFiles.replace(watcher.fileURL, with: Data(String(repeating: "{\"t\":5}\n", count: 2000).utf8))
        watcher.start()
        CTTelephonyNetworkInfo.stubTechnologies = ["0001": "CTRadioAccessTechnologyLTE"]
        watcher.refresh()
        expect(watcher.entries(since: 0).count == 1000 && watcher.entries(since: 5).count == 1, "the log keeps its newest half when it gets too long")
        watcher.stop()
        watcher.clearLog()
    }

    static func take(_ inbox: SharedInbox, _ url: URL) -> Result<SharedInbox.File, Error> {
        nonisolated(unsafe) var got: Result<SharedInbox.File, Error>?
        inbox.take(url) { result in DispatchQueue.main.async { got = result } }
        wait { got != nil }
        return got ?? .failure(SharedInbox.Refusal(errorDescription: "no answer"))
    }

    static func inbox() {
        let caches = tmp.appendingPathComponent("caches", isDirectory: true), documents = tmp.appendingPathComponent("documents", isDirectory: true)
        let inbox = SharedInbox(caches: caches, documents: documents), copies = caches.appendingPathComponent("UnidentifiedInbox")
        let there = { (f: SharedInbox.File) in fm.fileExists(atPath: f.path) }
        let left = { () -> Int in (try? fm.contentsOfDirectory(atPath: copies.path).count) ?? 0 }

        let odd = file("theirs/a#b?c%41 cordova.js.tar.gz", "hello")
        guard case .success(let a) = take(inbox, odd), case .success(let b) = take(inbox, file("theirs/second.csv")) else { return expect(false, "files are taken") }
        expect(a.name == "a#b?c%41 cordova.js.tar.gz" && a.size == 5 && a.path == copies.path + "/" + a.id + ".bin", "a hostile name is text, not part of the path")
        expect(there(a) && there(b) && fm.fileExists(atPath: odd.path), "a second file leaves the first alone; other apps' files stay where they are")
        inbox.release("../../documents"); inbox.release(a.id); inbox.release(a.id)
        expect(wait { !there(a) } && there(b), "given back: deleted, and only that one")

        let handedOver = file("documents/Inbox/sysdiagnose.tar.gz")
        guard case .success(let c) = take(inbox, handedOver) else { return expect(false, "a file from our own inbox is taken") }
        expect(there(c) && !fm.fileExists(atPath: handedOver.path), "iOS's copy is moved, not doubled")

        let folder = tmp.appendingPathComponent("theirs/system_logs.logarchive", isDirectory: true)
        try! fm.createDirectory(at: folder, withIntermediateDirectories: true)
        let before = left()
        if case .failure(let e) = take(inbox, folder) { expect(e.localizedDescription.contains("folder") && left() == before, "a folder is refused with a reason: \(e.localizedDescription)") } else { expect(false, "a folder is refused") }
        let link = tmp.appendingPathComponent("theirs/link.csv")
        try! fm.createSymbolicLink(at: link, withDestinationURL: file("theirs/secret"))
        if case .failure = take(inbox, link) { expect(left() == before, "a link is refused") } else { expect(false, "a link is refused") }
        if case .failure = take(inbox, tmp.appendingPathComponent("theirs/gone.csv")) { expect(left() == before, "a file that is gone fails without leftovers") } else { expect(false, "a missing file fails") }
        NSFileCoordinator.stubRefuses = true
        if case .success(let d) = take(inbox, odd) { expect(there(d), "when the file coordinator refuses, the file is read directly") } else { expect(false, "coordinator refusal") }
        NSFileCoordinator.stubRefuses = false

        let list = file("theirs/CFNetworkDownload_1.tmp", "towers")
        if let own = try? inbox.adopt(list, name: "310.csv.gz") {
            expect(own.name == "310.csv.gz" && own.size == 6 && there(own) && own.path == copies.path + "/" + own.id + ".bin" && !fm.fileExists(atPath: list.path), "a download is moved in, not copied")
            inbox.release(own.id)
            expect(wait { !there(own) }, "and deleted when the page has read it")
        } else { expect(false, "a download is taken") }
        expect((try? inbox.adopt(list, name: "x")) == nil, "a download that is not there is an error")

        let temporary = tmp.appendingPathComponent("temporary", isDirectory: true), second = SharedInbox(caches: caches, documents: documents, temporary: temporary)
        let fill = { () -> [URL] in ["WKFileUploadPanel-1/a.tar.gz", "WKWebFileUpload-1/b", "com.example.app-Inbox/c.csv", "WebKit/d", "other/e"].map { file("temporary/" + $0) } }
        var picked = fill()
        let shared = file("documents/Inbox/shared.csv")
        second.releasePicked()
        expect(wait { !picked[..<3].contains { fm.fileExists(atPath: $0.path) } } && (picked[3...] + [shared]).allSatisfy { fm.fileExists(atPath: $0.path) }, "an import ends: the chooser's copies go, a shared file and WebKit's own folder stay")
        picked = fill()
        nonisolated(unsafe) var emptied = false
        guard case .success(let f) = take(second, file("theirs/f.csv")) else { return expect(false, "a file is taken") }
        second.empty { DispatchQueue.main.async { emptied = true } }
        expect(wait { emptied } && !(picked[..<3] + [picked[4], shared]).contains { fm.fileExists(atPath: $0.path) } && !there(f) && fm.fileExists(atPath: picked[3].path), "an erase: every copy is gone when it says so")
        picked = fill()
        second.clean(arriving: [picked[2]])
        expect(wait { !(picked[..<2] + picked[3...]).contains { fm.fileExists(atPath: $0.path) } } && fm.fileExists(atPath: picked[2].path), "a start empties the temporary folder, but not of the file it was started with")

        let old = file("documents/Inbox/old.tar.gz"), arriving = file("documents/Inbox/new.tar.gz"), users = file("documents/mine.csv")
        inbox.clean(arriving: [arriving])
        let late = file("documents/Inbox/late.csv")
        expect(wait { left() == 0 && !fm.fileExists(atPath: old.path) } && !there(b), "a start deletes what the last run left behind")
        expect([arriving, late, users].allSatisfy { fm.fileExists(atPath: $0.path) }, "but not the file it was started with, a later one, or the user's own")
    }

    static func script() {
        let name = "a'b\"c\\d</script>\u{2028}\n${x}.csv"
        let js = SceneDelegate.script(["name": name, "size": Int64(5_000_000_000)]) ?? ""
        let json = js.components(separatedBy: "{detail:").last?.components(separatedBy: "}));return true").first ?? ""
        let back = (try? JSONSerialization.jsonObject(with: Data(json.utf8))) as? [String: Any]
        expect(back?["name"] as? String == name && back?["size"] as? Double == 5e9, "a file name cannot leave its string in the script")
    }

    // What iOS hands over at a start and later. There is no page here, so this sees the copies, not the events.
    final class Opened: UIOpenURLContext {
        let file: URL
        init(_ file: URL) { self.file = file; super.init() }
        override var url: URL { file }
    }
    final class Launch: UIScene.ConnectionOptions {
        let files: [URL]
        init(_ files: [URL]) { self.files = files; super.init() }
        override var urlContexts: Set<UIOpenURLContext> { Set(files.map(Opened.init)) }
    }

    @MainActor static func scene() {
        let copies = fm.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent("UnidentifiedInbox")
        let taken = { () -> [String] in
            ((try? fm.contentsOfDirectory(at: copies, includingPropertiesForKeys: nil)) ?? []).filter { $0.pathExtension == "bin" }.compactMap { try? String(contentsOf: $0, encoding: .utf8) }.sorted()
        }
        let delegate = SceneDelegate()
        delegate.scene(UIWindowScene(), willConnectTo: UISceneSession(), options: Launch([file("theirs/1.csv", "1"), file("theirs/2.csv", "2")]))
        expect(wait { taken() == ["1", "2"] }, "every file the app is started with is taken: \(taken())")
        delegate.scene(UIWindowScene(), openURLContexts: [Opened(file("theirs/3.csv", "3")), Opened(file("theirs/4.csv", "4")), Opened(URL(string: "https://example.org/5.csv")!)])
        expect(wait { taken() == ["1", "2", "3", "4"] }, "and every file opened later, but no web address: \(taken())")
        let scene = UIWindowScene()
        delegate.sceneDidEnterBackground(scene); delegate.sceneDidEnterBackground(scene)
        let cover = delegate.window?.stubSubviews ?? []
        expect(cover.count == 1 && cover[0].bounds == delegate.window?.bounds && cover[0].backgroundColor != nil, "the picture for the app switcher shows a cover, not the map")
        delegate.sceneWillEnterForeground(scene)
        expect(delegate.window?.stubSubviews.isEmpty == true, "and the page is back when the app is")
    }

    static func plugins() {
        let assist = CaptureAssistPlugin()
        assist.load()
        let none1 = CAPPluginCall(stub: [:])
        NotificationCenter.default.post(name: UIApplication.userDidTakeScreenshotNotification, object: nil)
        expect(wait { assist.stubEvents.count == 1 }, "a screenshot reaches the page")
        let status = CAPPluginCall(stub: [:])
        LocationTrackPlugin().status(status)
        expect(wait { status.stubResult != nil } && status.stubResult?["authorization"] as? String == "always", "track status")
        let watch = CAPPluginCall(stub: [:])
        RadioWatchPlugin().start(watch)
        expect(wait { watch.stubResult != nil } && watch.stubResult?["alerts"] as? Bool == true && watch.stubResult?["enabled"] as? Bool == true, "radio watch start")
        RadioWatcher.shared.stop()
        // the native part of the two erase buttons
        for all in [false, true] {
            UNUserNotificationCenter.stubEmptied = []; URLCache.stubEmptied = 0
            MainActor.assumeIsolated { WKWebsiteDataStore.stubRemoved = [] }
            PrivateFiles.replace(TrackRecorder.shared.fileURL, with: PrivateFiles.line(["t": 1.0, "lat": 50.1, "lon": 8.6])!)
            TrackRecorder.shared.start(); RadioWatcher.shared.start()
            let call = CAPPluginCall(stub: ["all": all])
            assist.forget(call)
            expect(wait { call.stubResult != nil } && UNUserNotificationCenter.stubEmptied == ["pending", "delivered"] && URLCache.stubEmptied == 1, "forget: notifications and cached answers go")
            let removed = MainActor.assumeIsolated { WKWebsiteDataStore.stubRemoved }
            expect(removed.count == 1 && removed[0].count == (all ? 3 : 2), "forget: \(all ? "everything the web view stored" : "only the web view's cache")")
            expect(TrackRecorder.shared.enabled == !all && RadioWatcher.shared.enabled == !all && (TrackRecorder.shared.count() == 0) == all, all ? "everything: the recorders stop and their files go" : "history: the recorders are the page's business, it has stopped them before")
        }
        assist.releasePicked(none1)
        // a list of towers from OpenCelliD
        let towers = { (mcc: String, token: String) -> CAPPluginCall in
            let call = CAPPluginCall(stub: ["mcc": mcc, "token": token])
            assist.downloadTowers(call)
            return call
        }
        for (mcc, token) in [("", "pk.1"), ("31", "pk.1"), ("3100", "pk.1"), ("310\n", "pk.1"), ("310", ""), ("310", "a&file=x"), ("310", "a b"), ("310", "a/../b"), ("310", "pk.1\n")] {
            expect(towers(mcc, token).stubRejected == "this is not an OpenCelliD token", "refused: \(mcc) \(token)")
        }
        expect(URLSession.stubAsked.isEmpty, "and nothing is sent for them")
        URLSession.stubAnswer = (file("CFNetworkDownload_2.tmp", "list"), 200, nil)
        let first = towers("310", "pk.a1-_"), got = first.stubResult, path = got?["path"] as? String ?? ""
        expect(first.stubRejected == nil, "a list is fetched: \(first.stubRejected ?? "") \(got ?? [:])")
        expect(URLSession.stubAsked.map { $0.stubURL.absoluteString } == ["https://opencellid.org/ocid/downloads?token=pk.a1-_&type=mcc&file=310.csv.gz"] && URLSession.stubAsked[0].stubHeaders == ["User-Agent": "Unidentified"], "the address asked")
        expect((try? String(contentsOfFile: path, encoding: .utf8)) == "list" && got?["name"] as? String == "310.csv.gz" && got?["size"] as? Int64 == 4, "the list outlives the session's own file")
        assist.releaseFile(CAPPluginCall(stub: ["id": got?["id"] as? String ?? ""]))
        expect(wait { !fm.fileExists(atPath: path) }, "and goes when the page has read it")
        URLSession.stubAnswer = (file("CFNetworkDownload_3.tmp", "busy"), 503, nil)
        expect(towers("310", "pk.1").stubRejected == "HTTP 503", "a refusal of the server")
        URLSession.stubAnswer = (nil, 0, NSError(domain: "x", code: 1, userInfo: [NSLocalizedDescriptionKey: "offline"]))
        expect(towers("310", "pk.1").stubRejected == "offline" && URLSession.stubEnded == 3, "no connection; every session ends")
        let alert = AlertPlugin(), later = CAPPluginCall(stub: ["tag": "x", "inSeconds": Double.nan]), none = CAPPluginCall(stub: [:])
        alert.schedule(later); alert.pending(none)
        expect(later.stubResult?["scheduled"] as? Bool == true && none.stubResult?["tags"] as? [String] == [], "reminders")
    }
}
