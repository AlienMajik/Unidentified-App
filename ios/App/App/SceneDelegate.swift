import UIKit
import WebKit
import Capacitor

class SceneDelegate: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?
    /// Lies over the page while the app is in the background. iOS takes a picture of the screen for the app switcher then and
    /// keeps it as a file; the page may be showing a map of where the phone was.
    private var cover: UIView?

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options connectionOptions: UIScene.ConnectionOptions) {
        guard let windowScene = scene as? UIWindowScene else { return }

        // Cold launch via "Open in Unidentified" from Files / the share sheet
        let files = connectionOptions.urlContexts.map { $0.url }.filter { $0.isFileURL }
        SharedInbox.shared.clean(arriving: files)

        window = UIWindow(windowScene: windowScene)
        window?.rootViewController = UnidentifiedViewController()
        window?.makeKeyAndVisible()

        SceneDelegateProxy.shared.scene(scene, willConnectTo: session, options: connectionOptions)
        files.forEach(handOver)
    }

    func scene(_ scene: UIScene, openURLContexts URLContexts: Set<UIOpenURLContext>) {
        SceneDelegateProxy.shared.scene(scene, openURLContexts: URLContexts)
        URLContexts.map { $0.url }.filter { $0.isFileURL }.forEach(handOver)
    }

    func scene(_ scene: UIScene, continue userActivity: NSUserActivity) {
        SceneDelegateProxy.shared.scene(scene, continue: userActivity)
    }

    func sceneDidEnterBackground(_ scene: UIScene) {
        // WebKit creates its storage folder after the first start; backups run while the app is not in front.
        PrivateFiles.excludeAllFromBackup()
        guard cover == nil, let window = window else { return }
        let view = UIView(frame: window.bounds)
        view.backgroundColor = .black
        view.autoresizingMask = [.flexibleWidth, .flexibleHeight]   // a picture may also be taken in the other orientation
        window.addSubview(view)
        cover = view
    }

    func sceneWillEnterForeground(_ scene: UIScene) {
        cover?.removeFromSuperview()
        cover = nil
    }

    // MARK: - Opened and shared files

    /// Brings the file into the app and tells the page as a CustomEvent `unidentified:file` {id, name, path, size}, or
    /// {name, error} when that failed. The page reads it piece by piece through Capacitor's file URL and gives it back
    /// with `CaptureAssist.releaseFile({id})`.
    private func handOver(_ url: URL) {
        SharedInbox.shared.take(url) { [weak self] result in
            var detail: [String: Any] = ["name": url.lastPathComponent]
            switch result {
            case .success(let file):
                detail["id"] = file.id
                detail["path"] = file.path
                detail["size"] = file.size
            case .failure(let error):
                detail["error"] = error.localizedDescription
            }
            guard let script = SceneDelegate.script(detail) else { return }
            DispatchQueue.main.async { [weak self] in self?.deliver(script) }
        }
    }

    /// JSON is JavaScript, so a quote or backslash in a file name cannot break out of the script. It answers true once
    /// the page has loaded: after a cold start the file is often here before the page is, and the event would be lost.
    nonisolated static func script(_ detail: [String: Any]) -> String? {
        guard let data = try? JSONSerialization.data(withJSONObject: detail) else { return nil }
        let json = String(decoding: data, as: UTF8.self)
        return "(function(){if(document.readyState!=='complete'||location.protocol==='about:')return false;"
            + "window.dispatchEvent(new CustomEvent('unidentified:file',{detail:\(json)}));return true;})()"
    }

    /// Asks every 0.4 s, for at most a minute. A file nobody took is deleted at the next start.
    private func deliver(_ script: String, triesLeft: Int = 150) {
        guard triesLeft > 0 else { return }
        let again: @MainActor @Sendable () -> Void = { [weak self] in
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { self?.deliver(script, triesLeft: triesLeft - 1) }
        }
        guard let page = (window?.rootViewController as? CAPBridgeViewController)?.bridge?.webView else { return again() }
        page.evaluateJavaScript(script) { taken, _ in
            if (taken as? Bool) != true { again() }
        }
    }
}
