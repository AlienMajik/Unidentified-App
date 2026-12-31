import Foundation
import CoreTelephony
import UserNotifications
import Capacitor

/// Watches the radio access technology (LTE, NR, Edge …) of each SIM through CoreTelephony's public API.
///
/// iOS gives apps no cell identity, but it does report the technology each SIM is registered on and posts a
/// notification when that changes. A fall from LTE/5G to 2G is the classic IMSI-catcher downgrade, and on carriers
/// that have shut 2G down it should not happen at all. That makes this the only live cellular signal the phone
/// itself offers an app.
///
/// What this is not: a guaranteed background monitor. iOS delivers the change notification only while the app's
/// process is running — in the foreground, or during the short moments the optional location track wakes it in the
/// background. To cover the gaps, the technologies last seen are stored, and the next time the app looks (at launch,
/// on a location update, on a `status()` call) the current ones are compared with them. A fall found at launch is
/// real, but the app only knows that it happened since it last looked: such a log entry carries `after` (when the
/// state was last stored) next to `t` (when the app noticed), and the change lies between the two. For every other
/// entry `t` is the moment the app noticed, which after a pause in the background can be later than the change
/// itself. A drop that came and went while the app was not running is never seen.
///
/// While the watch is off (the default) nothing is written and no alert is posted; the technologies are only kept
/// in memory so the web layer can show them.
///
/// Not run on a device from this repository's development machine (no Mac): `scripts/check-ios.sh` type-checks it and runs
/// its logic on Linux against stand-ins for CoreTelephony and UserNotifications only.
final class RadioWatcher: NSObject {
    static let shared = RadioWatcher()

    /// ONE long-lived instance, created on the main thread (the singleton is first touched in AppDelegate).
    private let info = CTTelephonyNetworkInfo()
    private let enabledKey = "unidentified.radio.enabled"
    private let savedKey = "unidentified.radio.last"
    private let hiddenKey = "unidentified.radio.hidden"
    private let alertIdentifier = "unidentified.radio"
    private let maxLines = 2000

    /// Last technology seen per service identifier. An entry stays while its SIM has no service, so
    /// LTE → no service → Edge still counts as a fall from LTE.
    private var last: [String: String] = [:]
    /// What CoreTelephony reported at the previous look (to notice a SIM gaining or losing service).
    private var shown: [String: String] = [:]
    /// Services whose `last` entry comes from a previous run of the app → when that state was stored (ms).
    private var restored: [String: Double] = [:]
    private var savedAt: Double = 0
    /// Whether what the previous run stored has been read (or is out of date because the watch was started since).
    private var resumed = false
    private var observer: NSObjectProtocol?

    /// Set by the plugin while the web view is alive. Called on the main thread after every change.
    var onChange: (() -> Void)?

    private override init() {
        super.init()
        shown = current()
        last = shown
        // CoreTelephony posts this on a queue of its own. Do nothing there except hop to the main thread: every
        // other member of this class is used on the main thread only.
        observer = NotificationCenter.default.addObserver(
            forName: NSNotification.Name.CTServiceRadioAccessTechnologyDidChange,
            object: nil,
            queue: nil
        ) { _ in
            DispatchQueue.main.async {
                RadioWatcher.shared.refresh()
            }
        }
    }

    var enabled: Bool { UserDefaults.standard.bool(forKey: enabledKey) }

    /// What an alert says instead of its own text, which anybody could read on a locked phone. The page sends it in the
    /// user's language, or empty when the user wants the details there.
    private var hidden: String {
        return UserDefaults.standard.string(forKey: hiddenKey) ?? "Urgent: open the app to see what changed."
    }

    var fileURL: URL { return PrivateFiles.url("radio.jsonl") }

    // MARK: - Names

    static func nowMs() -> Double {
        return (Date().timeIntervalSince1970 * 1000).rounded()
    }

    /// "CTRadioAccessTechnologyLTE" → "LTE". The system's constants are strings that carry this prefix.
    static func shortName(_ technology: String) -> String {
        let prefix = "CTRadioAccessTechnology"
        if technology.hasPrefix(prefix) {
            return String(technology.dropFirst(prefix.count))
        }
        return technology
    }

    /// 2 = GPRS/Edge, 3 = WCDMA/HSPA/CDMA/eHRPD, 4 = LTE, 5 = NR (alone or with an LTE anchor), 0 = not known.
    static func generation(_ name: String) -> Int {
        switch name {
        case "GPRS", "Edge":
            return 2
        case "WCDMA", "HSDPA", "HSUPA", "CDMA1x", "CDMAEVDORev0", "CDMAEVDORevA", "CDMAEVDORevB", "eHRPD":
            return 3
        case "LTE":
            return 4
        case "NR", "NRNSA":
            return 5
        default:
            return 0
        }
    }

    /// The word used for a technology in the alert text.
    static func label(_ name: String) -> String {
        switch generation(name) {
        case 5:
            return "5G"
        case 4:
            return "LTE"
        case 3:
            return "3G"
        case 2:
            return "2G"
        default:
            return name
        }
    }

    // MARK: - Control

    func start(hidden: String? = nil) {
        if let text = hidden { UserDefaults.standard.set(text, forKey: hiddenKey) }
        // Take in anything that changed while the watch was off before switching it on, so it is not logged.
        refresh()
        UserDefaults.standard.set(true, forKey: enabledKey)
        resumed = true
        save(RadioWatcher.nowMs())
    }

    func stop() {
        UserDefaults.standard.set(false, forKey: enabledKey)
        UserDefaults.standard.removeObject(forKey: savedKey)
        restored.removeAll()
        savedAt = 0
    }

    /// Called at launch. Compares the technologies stored by the previous run with the current ones, so a fall
    /// that happened while the app was not running is logged and alerted now (with `after`). Once per run: later calls
    /// would take this run's own state for the previous one's.
    func resumeIfEnabled() {
        guard enabled, !resumed else { return }
        resumed = true
        if let record = UserDefaults.standard.dictionary(forKey: savedKey),
           let names = record["rats"] as? [String: String] {
            let storedAt = (record["t"] as? Double) ?? 0
            for (service, name) in names {
                last[service] = name
                if storedAt > 0 {
                    restored[service] = storedAt
                }
            }
        }
        // Look once the launch has gone through: when the app is coming to the foreground, the object that lets a
        // notification show over the open app (AlertPlugin, through Capacitor) exists only after the view loaded.
        DispatchQueue.main.async {
            RadioWatcher.shared.refresh()
        }
    }

    // MARK: - State

    /// Technology per service identifier right now, prefix removed. Empty without a SIM or in Airplane Mode.
    private func current() -> [String: String] {
        var out: [String: String] = [:]
        guard let map = info.serviceCurrentRadioAccessTechnology else { return out }
        for (service, technology) in map {
            let name = RadioWatcher.shortName(technology)
            if !name.isEmpty {
                out[service] = name
            }
        }
        return out
    }

    func status() -> [String: Any] {
        let now = current()
        var sims: [[String: Any]] = []
        for service in now.keys.sorted() {
            sims.append(["service": service, "rat": now[service] ?? ""])
        }
        var out: [String: Any] = ["enabled": enabled, "t": RadioWatcher.nowMs(), "sims": sims]
        if let data = info.dataServiceIdentifier {
            out["data"] = data
        }
        return out
    }

    /// Looks at the current technologies, and — when the watch is on — logs every change and alerts on a fall.
    /// Main thread only.
    func refresh() {
        let now = current()
        let t = RadioWatcher.nowMs()
        let on = enabled
        var entries: [[String: Any]] = []
        var learned = false
        var fallTo = 0
        var fallFrom = ""
        for service in now.keys.sorted() {
            guard let to = now[service] else { continue }
            let storedAt = restored.removeValue(forKey: service)
            let from = last[service]
            if from == to { continue }
            last[service] = to
            learned = true
            // The first time a SIM shows a technology there is nothing to compare it with.
            guard let old = from else { continue }
            var entry: [String: Any] = ["t": t, "service": service, "from": old, "to": to]
            if let stored = storedAt {
                entry["after"] = stored
            }
            entries.append(entry)
            let oldGeneration = RadioWatcher.generation(old)
            let newGeneration = RadioWatcher.generation(to)
            // A fall: now on 2G or 3G, and before that on something better (LTE/5G, or 3G when it is now 2G).
            let fell = (newGeneration == 2 || newGeneration == 3) && oldGeneration > newGeneration
            if fell && (fallTo == 0 || newGeneration < fallTo) {
                fallTo = newGeneration
                fallFrom = old
            }
        }
        if on {
            if !entries.isEmpty {
                appendLog(entries)
            }
            if learned || t - savedAt > 60_000 {
                save(t)
            }
            if fallTo > 0 {
                postAlert(generation: fallTo, from: fallFrom)
            }
        }
        let moved = now != shown
        shown = now
        if moved || !entries.isEmpty {
            onChange?()
        }
    }

    private func save(_ t: Double) {
        let record: [String: Any] = ["t": t, "rats": last]
        UserDefaults.standard.set(record, forKey: savedKey)
        savedAt = t
    }

    // MARK: - Alert

    private func postAlert(generation: Int, from: String) {
        let was = RadioWatcher.label(from)
        let content = UNMutableNotificationContent()
        if !hidden.isEmpty {
            content.title = "Unidentified"
            content.body = hidden
        } else if generation == 2 {
            let advice = "If you did not expect that here, switch on Airplane Mode and capture a sysdiagnose within half an hour."
            content.title = "Dropped to 2G"
            content.body = "This iPhone fell back from \(was) to 2G, which cannot verify the network. \(advice)"
        } else {
            content.title = "Dropped to 3G"
            content.body = "This iPhone fell back from \(was) to 3G. Open Unidentified to see when."
        }
        content.sound = .default
        // Nothing happens if the user has not allowed notifications; the change is in the log either way.
        let request = UNNotificationRequest(identifier: alertIdentifier, content: content, trigger: nil)
        UNUserNotificationCenter.current().add(request, withCompletionHandler: nil)
    }

    // MARK: - Log (Application Support/radio.jsonl, one JSON object per line)

    func entries(since: Double) -> [[String: Any]] {
        return PrivateFiles.entries(of: fileURL, since: since)
    }

    /// Changes are rare, so the file is only cut back (to the newest half) when it passes `maxLines`.
    private func appendLog(_ entries: [[String: Any]]) {
        var added = Data()
        for entry in entries {
            if let line = PrivateFiles.line(entry) { added.append(line) }
        }
        guard PrivateFiles.append(added, to: fileURL) != nil,
              let lines = PrivateFiles.lines(of: fileURL), lines.count > maxLines else { return }
        let kept = lines.suffix(maxLines / 2).joined(separator: "\n") + "\n"
        PrivateFiles.replace(fileURL, with: Data(kept.utf8))
    }

    func clearLog() {
        PrivateFiles.remove(fileURL)
    }
}

/// Capacitor plugin exposed to the web layer as `RadioWatch`.
@objc(RadioWatchPlugin)
public class RadioWatchPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "RadioWatchPlugin"
    public let jsName = "RadioWatch"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "start", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "stop", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "status", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "getLog", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "clearLog", returnType: CAPPluginReturnPromise)
    ]

    override public func load() {
        // Runs on the main thread (the view controller registers the plugins while it loads its view).
        RadioWatcher.shared.onChange = { [weak self] in
            guard let self = self else { return }
            self.notifyListeners("change", data: RadioWatcher.shared.status())
        }
    }

    /// start({hidden}) → status plus `alerts` (whether notifications are allowed). The watch is switched on either way:
    /// without the permission the log still fills, only the native alert cannot show. While it runs, this changes `hidden`.
    @objc func start(_ call: CAPPluginCall) {
        let hidden = call.getString("hidden")
        DispatchQueue.main.async {
            RadioWatcher.shared.start(hidden: hidden)
            // Asks once; afterwards this returns the stored decision immediately.
            UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { granted, _ in
                DispatchQueue.main.async {
                    var result = RadioWatcher.shared.status()
                    result["alerts"] = granted
                    call.resolve(result)
                }
            }
        }
    }

    @objc func stop(_ call: CAPPluginCall) {
        DispatchQueue.main.async {
            RadioWatcher.shared.stop()
            call.resolve(RadioWatcher.shared.status())
        }
    }

    @objc func status(_ call: CAPPluginCall) {
        DispatchQueue.main.async {
            RadioWatcher.shared.refresh()
            call.resolve(RadioWatcher.shared.status())
        }
    }

    @objc func getLog(_ call: CAPPluginCall) {
        let since = call.getDouble("since") ?? 0
        DispatchQueue.main.async {
            call.resolve(["entries": RadioWatcher.shared.entries(since: since)])
        }
    }

    @objc func clearLog(_ call: CAPPluginCall) {
        DispatchQueue.main.async {
            RadioWatcher.shared.clearLog()
            call.resolve(RadioWatcher.shared.status())
        }
    }
}
