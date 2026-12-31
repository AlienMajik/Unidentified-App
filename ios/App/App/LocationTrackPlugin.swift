import Foundation
import CoreLocation
import Capacitor

/// Records significant location changes to a local JSON-lines file so that cell observations imported later
/// (sysdiagnose, SDR) can be joined to where the phone was. Nothing leaves the device; the web layer reads the
/// file through the LocationTrack plugin and joins by timestamp.
final class TrackRecorder: NSObject, CLLocationManagerDelegate {
    static let shared = TrackRecorder()

    private let manager = CLLocationManager()
    private let enabledKey = "unidentified.track.enabled"
    private(set) var running = false
    /// About 60,000 points, years of ordinary use. Past that the oldest half goes: the page has long taken those over,
    /// and a file that is read whole must not grow for ever.
    private let maxBytes: UInt64 = 6_000_000

    private override init() {
        super.init()
        manager.delegate = self
        manager.pausesLocationUpdatesAutomatically = false
    }

    var enabled: Bool { UserDefaults.standard.bool(forKey: enabledKey) }
    var authorization: CLAuthorizationStatus { manager.authorizationStatus }

    var fileURL: URL { return PrivateFiles.url("track.jsonl") }

    func start() {
        UserDefaults.standard.set(true, forKey: enabledKey)
        switch manager.authorizationStatus {
        case .notDetermined:
            manager.requestWhenInUseAuthorization()   // continues in locationManagerDidChangeAuthorization
        case .authorizedWhenInUse:
            manager.requestAlwaysAuthorization()
            begin()
        case .authorizedAlways:
            begin()
        default:
            break
        }
    }

    func stop() {
        UserDefaults.standard.set(false, forKey: enabledKey)
        end()
    }

    /// Called at launch. iOS relaunches a terminated app for significant-change events; resume so they are recorded.
    func resumeIfEnabled() {
        guard enabled else { return }
        let st = manager.authorizationStatus
        if st == .authorizedAlways || st == .authorizedWhenInUse { begin() }
    }

    private func begin() {
        guard !running else { return }
        running = true
        // Requires UIBackgroundModes = location in Info.plist; otherwise Core Location ends the app. Only while recording.
        manager.allowsBackgroundLocationUpdates = true
        manager.startMonitoringSignificantLocationChanges()
    }

    private func end() {
        running = false
        manager.stopMonitoringSignificantLocationChanges()
        manager.allowsBackgroundLocationUpdates = false
    }

    func points(since: Double) -> [[String: Any]] {
        return PrivateFiles.entries(of: fileURL, since: since)
    }

    func count() -> Int {
        guard let data = try? Data(contentsOf: fileURL) else { return 0 }
        return data.reduce(0) { $0 + ($1 == 0x0a ? 1 : 0) }
    }

    func clear() {
        PrivateFiles.remove(fileURL)
    }

    // MARK: - CLLocationManagerDelegate

    func locationManagerDidChangeAuthorization(_ m: CLLocationManager) {
        guard enabled else { return }
        switch m.authorizationStatus {
        case .authorizedWhenInUse:
            m.requestAlwaysAuthorization()
            begin()
        case .authorizedAlways:
            begin()
        default:
            end()   // permission taken away: status() must not go on saying "running", and it starts again if it comes back
        }
    }

    func locationManager(_ m: CLLocationManager, didUpdateLocations locs: [CLLocation]) {
        // A location update is one of the few moments iOS runs the app in the background: let the radio watch
        // look at the SIMs' radio technology as well (it does nothing more than that unless the user enabled it).
        RadioWatcher.shared.refresh()
        guard enabled else { return }   // an update that was already on its way when the user switched the track off
        var lines = Data()
        for l in locs where l.horizontalAccuracy >= 0 {
            let o: [String: Any] = [
                "t": l.timestamp.timeIntervalSince1970 * 1000,
                "lat": l.coordinate.latitude,
                "lon": l.coordinate.longitude,
                "acc": l.horizontalAccuracy
            ]
            if let line = PrivateFiles.line(o) { lines.append(line) }
        }
        guard !lines.isEmpty, let size = PrivateFiles.append(lines, to: fileURL), size > maxBytes else { return }
        dropOldestHalf()
    }

    private func dropOldestHalf() {
        guard let all = PrivateFiles.lines(of: fileURL) else { return }
        let kept = all.suffix(all.count / 2).joined(separator: "\n") + "\n"
        PrivateFiles.replace(fileURL, with: Data(kept.utf8))
    }

    func locationManager(_ m: CLLocationManager, didFailWithError error: Error) {}
}

/// Capacitor plugin exposed to the web layer as `LocationTrack`.
@objc(LocationTrackPlugin)
public class LocationTrackPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "LocationTrackPlugin"
    public let jsName = "LocationTrack"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "start", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "stop", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "status", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "getTrack", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "clear", returnType: CAPPluginReturnPromise)
    ]

    private static func authName(_ s: CLAuthorizationStatus) -> String {
        switch s {
        case .authorizedAlways: return "always"
        case .authorizedWhenInUse: return "whenInUse"
        case .denied: return "denied"
        case .restricted: return "restricted"
        default: return "notDetermined"
        }
    }

    private func statusDict() -> [String: Any] {
        let r = TrackRecorder.shared
        return ["running": r.running, "enabled": r.enabled, "authorization": Self.authName(r.authorization), "points": r.count()]
    }

    @objc func start(_ call: CAPPluginCall) {
        DispatchQueue.main.async {
            TrackRecorder.shared.start()
            call.resolve(self.statusDict())
        }
    }

    @objc func stop(_ call: CAPPluginCall) {
        DispatchQueue.main.async {
            TrackRecorder.shared.stop()
            call.resolve(self.statusDict())
        }
    }

    @objc func status(_ call: CAPPluginCall) {
        DispatchQueue.main.async { call.resolve(self.statusDict()) }
    }

    @objc func getTrack(_ call: CAPPluginCall) {
        let since = call.getDouble("since") ?? 0
        call.resolve(["points": TrackRecorder.shared.points(since: since)])
    }

    @objc func clear(_ call: CAPPluginCall) {
        TrackRecorder.shared.clear()
        DispatchQueue.main.async { call.resolve(self.statusDict()) }
    }
}
