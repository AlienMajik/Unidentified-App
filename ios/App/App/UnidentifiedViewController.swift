import UIKit
import Capacitor

/// Registers the app's own Capacitor plugins. Used as the root view controller (SceneDelegate and Main.storyboard).
class UnidentifiedViewController: CAPBridgeViewController {
    override func capacitorDidLoad() {
        bridge?.registerPluginInstance(LocationTrackPlugin())
        bridge?.registerPluginInstance(AlertPlugin())
        bridge?.registerPluginInstance(CaptureAssistPlugin())
        bridge?.registerPluginInstance(RadioWatchPlugin())
    }
}
