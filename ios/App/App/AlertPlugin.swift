import Foundation
import UIKit
import AudioToolbox
import UserNotifications
import Capacitor

/// Capacitor plugin exposed to the web layer as `LocalAlert`: local notification + vibration for flagged cells,
/// and reminders scheduled for later ("your sysdiagnose should be ready", "the Baseband profile expires tomorrow").
/// The web view has no Notification API, so alerts raised after an import (or by any future live path) go through here.
/// Nothing leaves the device. The page decides what a notification says: only that it is urgent to open the app, unless the
/// user allows details (`Alerts.hidden()`), because iOS has no way to hide a text on the lock screen alone.
@objc(AlertPlugin)
public class AlertPlugin: CAPPlugin, CAPBridgedPlugin, NotificationHandlerProtocol {
    public let identifier = "AlertPlugin"
    public let jsName = "LocalAlert"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "notify", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "vibrate", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "schedule", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "cancel", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "pending", returnType: CAPPluginReturnPromise)
    ]

    override public func load() {
        // Capacitor's NotificationRouter is the UNUserNotificationCenter delegate; without a local handler it
        // presents nothing while the app is in the foreground — which is exactly when an import finishes.
        bridge?.notificationRouter.localNotificationHandler = self
    }

    public func willPresent(notification: UNNotification) -> UNNotificationPresentationOptions {
        return [.banner, .list, .sound]
    }

    public func didReceive(response: UNNotificationResponse) {}

    @objc func notify(_ call: CAPPluginCall) {
        let title = call.getString("title") ?? "Unidentified"
        let body = call.getString("body") ?? ""
        let tag = call.getString("tag") ?? "unidentified.alert"
        let center = UNUserNotificationCenter.current()
        // Asks once; afterwards this returns the stored decision immediately.
        center.requestAuthorization(options: [.alert, .sound]) { granted, _ in
            guard granted else { call.resolve(["shown": false, "reason": "denied"]); return }
            let content = UNMutableNotificationContent()
            content.title = title
            content.body = body
            content.sound = .default
            center.add(UNNotificationRequest(identifier: tag, content: content, trigger: nil)) { error in
                call.resolve(["shown": error == nil])
            }
        }
    }

    @objc func vibrate(_ call: CAPPluginCall) {
        DispatchQueue.main.async {
            AudioServicesPlaySystemSound(kSystemSoundID_Vibrate)
            call.resolve()
        }
    }

    /// schedule({tag, title, body, inSeconds}) → {scheduled, reason?}. One pending reminder per `tag`: the system
    /// replaces a pending request that has the same identifier. iOS delivers it whether or not the app is running.
    @objc func schedule(_ call: CAPPluginCall) {
        let given = call.getString("tag") ?? ""
        let tag = given.isEmpty ? "unidentified.reminder" : given
        let title = call.getString("title") ?? "Unidentified"
        let body = call.getString("body") ?? ""
        let asked = call.getDouble("inSeconds") ?? 1
        // At least one second (a time-interval trigger must be positive; NaN also lands here), at most one year.
        let seconds: Double = asked >= 1 ? min(asked, 31_536_000) : 1
        let center = UNUserNotificationCenter.current()
        // Asks once; afterwards this returns the stored decision immediately.
        center.requestAuthorization(options: [.alert, .sound]) { granted, _ in
            guard granted else { call.resolve(["scheduled": false, "reason": "denied"]); return }
            let content = UNMutableNotificationContent()
            content.title = title
            content.body = body
            content.sound = .default
            let trigger = UNTimeIntervalNotificationTrigger(timeInterval: seconds, repeats: false)
            center.add(UNNotificationRequest(identifier: tag, content: content, trigger: trigger)) { error in
                if error == nil {
                    call.resolve(["scheduled": true])
                } else {
                    call.resolve(["scheduled": false, "reason": "error"])
                }
            }
        }
    }

    /// cancel({tag}) → {}. Removes the pending reminder with that tag and a delivered notification with the same tag.
    @objc func cancel(_ call: CAPPluginCall) {
        let tag = call.getString("tag") ?? ""
        if !tag.isEmpty {
            let center = UNUserNotificationCenter.current()
            center.removePendingNotificationRequests(withIdentifiers: [tag])
            center.removeDeliveredNotifications(withIdentifiers: [tag])
        }
        call.resolve([:])
    }

    /// pending() → {tags}. Identifiers of the reminders that are scheduled and have not fired yet.
    @objc func pending(_ call: CAPPluginCall) {
        UNUserNotificationCenter.current().getPendingNotificationRequests { requests in
            var tags: [String] = []
            for request in requests {
                tags.append(request.identifier)
            }
            tags.sort()
            call.resolve(["tags": tags])
        }
    }
}
