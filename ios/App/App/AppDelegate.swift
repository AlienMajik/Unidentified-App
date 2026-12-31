import UIKit
import Capacitor

@UIApplicationMain
class AppDelegate: UIResponder, UIApplicationDelegate {

    var window: UIWindow?

    func application(_ application: UIApplication, didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        // Create the recorder on the main thread and resume background tracking if the user enabled it
        // (iOS relaunches the app for significant location changes after termination).
        TrackRecorder.shared.resumeIfEnabled()
        // Create the radio watch on the main thread too (it owns the app's one CTTelephonyNetworkInfo). If the user
        // enabled it, this also compares the radio technologies stored by the previous run with the current ones.
        RadioWatcher.shared.resumeIfEnabled()
        PrivateFiles.excludeAllFromBackup()
        return true
    }

    /// After a restart of the phone, iOS can start the app for a location event before the first unlock. The settings are
    /// still encrypted then and read as "off", so nothing was resumed at launch: look again once they can be read.
    /// (This also arrives on later unlocks; resuming twice does nothing.)
    func applicationProtectedDataDidBecomeAvailable(_ application: UIApplication) {
        TrackRecorder.shared.resumeIfEnabled()
        RadioWatcher.shared.resumeIfEnabled()
    }

    func application(_ application: UIApplication,
                     configurationForConnecting connectingSceneSession: UISceneSession,
                     options: UIScene.ConnectionOptions) -> UISceneConfiguration {
        let config = UISceneConfiguration(name: "Default Configuration",
                                          sessionRole: connectingSceneSession.role)
        config.delegateClass = SceneDelegate.self
        return config
    }
}
