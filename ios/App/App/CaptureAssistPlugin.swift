import Foundation
import UIKit
import UserNotifications
import WebKit
import Capacitor

/// Capacitor plugin exposed to the web layer as `CaptureAssist`: small helpers for capturing and importing a
/// sysdiagnose. None reads user data. Only `downloadTowers` uses the network, when the user presses Download.
///
/// - Event `screenshot` {t}: the sysdiagnose key chord (both volume buttons + side button) also takes a screenshot,
///   so while the app is open the assistant can start its timer by itself. Any other screenshot fires it too; the
///   web layer decides what to do with it.
/// - `releaseFile({id})`: the page is done with a file SceneDelegate handed over; the copy (SharedInbox) is deleted.
/// - `releasePicked()`: the same for the copies the file chooser made.
/// - `downloadTowers({mcc, token})`: a country's list of towers from OpenCelliD, which lets no web page read its files.
/// - `forget({all})`: the native part of "Delete my history" and "Erase everything".
@objc(CaptureAssistPlugin)
public class CaptureAssistPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "CaptureAssistPlugin"
    public let jsName = "CaptureAssist"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "releaseFile", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "releasePicked", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "downloadTowers", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "forget", returnType: CAPPluginReturnPromise)
    ]

    private var screenshotObserver: NSObjectProtocol?

    override public func load() {
        let taken = UIApplication.userDidTakeScreenshotNotification
        screenshotObserver = NotificationCenter.default.addObserver(forName: taken, object: nil, queue: .main) { [weak self] _ in
            self?.tellScreenshot()
        }
    }

    private func tellScreenshot() {
        notifyListeners("screenshot", data: ["t": (Date().timeIntervalSince1970 * 1000).rounded()])
    }

    deinit {
        if let observer = screenshotObserver {
            NotificationCenter.default.removeObserver(observer)
        }
    }

    /// releaseFile({id}) → {}. An unknown id is ignored.
    @objc func releaseFile(_ call: CAPPluginCall) {
        SharedInbox.shared.release(call.getString("id") ?? "")
        call.resolve([:])
    }

    /// releasePicked() → {}
    @objc func releasePicked(_ call: CAPPluginCall) {
        SharedInbox.shared.releasePicked()
        call.resolve([:])
    }

    /// downloadTowers({mcc, token}) → {id, name, path, size}, to be given back with releaseFile. The server and the form of the
    /// address are fixed here; OpenCelliD learns the token, the country and the internet address. What it answers instead of a
    /// file (a wrong token) is a file too: the page reads it.
    @objc func downloadTowers(_ call: CAPPluginCall) {
        let mcc = call.getString("mcc") ?? ""
        let token = call.getString("token") ?? ""
        guard mcc.range(of: "\\A[0-9]{3}\\z", options: .regularExpression) != nil,
              token.range(of: "\\A[A-Za-z0-9._-]{1,200}\\z", options: .regularExpression) != nil,
              let url = URL(string: "https://opencellid.org/ocid/downloads?token=\(token)&type=mcc&file=\(mcc).csv.gz") else {
            call.reject("this is not an OpenCelliD token")
            return
        }
        var request = URLRequest(url: url)
        request.setValue("Unidentified", forHTTPHeaderField: "User-Agent")      // the default one names the version of iOS
        let settings = URLSessionConfiguration.ephemeral                        // no cache: the address holds the token
        settings.timeoutIntervalForRequest = 60
        settings.timeoutIntervalForResource = 3600
        let session = URLSession(configuration: settings)
        session.downloadTask(with: request) { file, response, error in
            if let error = error {
                call.reject(error.localizedDescription)
                return
            }
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            guard status == 200, let file = file else {
                call.reject("HTTP \(status)")
                return
            }
            do {
                let list = try SharedInbox.shared.adopt(file, name: mcc + ".csv.gz")
                call.resolve(["id": list.id, "name": list.name, "path": list.path, "size": list.size])
            } catch {
                call.reject(error.localizedDescription)
            }
        }.resume()
        session.finishTasksAndInvalidate()
    }

    /// forget({all}) → {}. Copies of files, notifications (they name cells) and the web view's cache (map tiles show which
    /// places were looked at). With `all` the app is as after its installation: also the recorders with their files, the
    /// preferences, and everything the web view has stored. The page loads itself again afterwards.
    @objc func forget(_ call: CAPPluginCall) {
        let all = call.getBool("all") ?? false
        SharedInbox.shared.empty {
            DispatchQueue.main.async {
                let center = UNUserNotificationCenter.current()
                center.removeAllPendingNotificationRequests()
                center.removeAllDeliveredNotifications()
                URLCache.shared.removeAllCachedResponses()
                if all {
                    TrackRecorder.shared.stop()
                    TrackRecorder.shared.clear()
                    RadioWatcher.shared.stop()
                    RadioWatcher.shared.clearLog()
                    if let own = Bundle.main.bundleIdentifier {
                        UserDefaults.standard.removePersistentDomain(forName: own)
                    }
                }
                let types: Set<String> = all ? WKWebsiteDataStore.allWebsiteDataTypes() : [WKWebsiteDataTypeDiskCache, WKWebsiteDataTypeMemoryCache]
                WKWebsiteDataStore.default().removeData(ofTypes: types, modifiedSince: .distantPast) {
                    call.resolve([:])
                }
            }
        }
    }
}
