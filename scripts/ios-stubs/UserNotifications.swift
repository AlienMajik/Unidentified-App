// Stand-in for the part of User Notifications the app uses (see UIKit.swift for the `//@` marks). Requests are kept, so
// the tests can look at what would have been shown.
import Foundation

//@ usernotifications/unnotificationsound
open class UNNotificationSound: NSObject {
    nonisolated(unsafe) static let one = UNNotificationSound()
    //@ usernotifications/unnotificationsound/default
    open class var `default`: UNNotificationSound { return one }
}

//@ usernotifications/unnotificationcontent
open class UNNotificationContent: NSObject {}

//@ usernotifications/unmutablenotificationcontent
open class UNMutableNotificationContent: UNNotificationContent {
    //@ usernotifications/unmutablenotificationcontent/title
    open var title: String = ""
    //@ usernotifications/unmutablenotificationcontent/body
    open var body: String = ""
    //@ usernotifications/unmutablenotificationcontent/sound
    open var sound: UNNotificationSound?
}

//@ usernotifications/unnotificationtrigger
open class UNNotificationTrigger: NSObject {}

//@ usernotifications/untimeintervalnotificationtrigger
open class UNTimeIntervalNotificationTrigger: UNNotificationTrigger {
    //@ usernotifications/untimeintervalnotificationtrigger/init(timeinterval:repeats:)
    public init(timeInterval: TimeInterval, repeats: Bool) {}
}

//@ usernotifications/unnotificationrequest
open class UNNotificationRequest: NSObject {
    let id: String
    public let stubContent: UNNotificationContent
    //@ usernotifications/unnotificationrequest/init(identifier:content:trigger:)
    public init(identifier: String, content: UNNotificationContent, trigger: UNNotificationTrigger?) { id = identifier; stubContent = content }
    //@ usernotifications/unnotificationrequest/identifier
    open var identifier: String { return id }
}

//@ usernotifications/unnotification
open class UNNotification: NSObject {}
//@ usernotifications/unnotificationresponse
open class UNNotificationResponse: NSObject {}

//@ usernotifications/unauthorizationoptions
public struct UNAuthorizationOptions: OptionSet, Sendable {
    public let rawValue: UInt
    public init(rawValue: UInt) { self.rawValue = rawValue }
    //@ usernotifications/unauthorizationoptions/sound
    public static var sound: UNAuthorizationOptions { return UNAuthorizationOptions(rawValue: 1 << 1) }
    //@ usernotifications/unauthorizationoptions/alert
    public static var alert: UNAuthorizationOptions { return UNAuthorizationOptions(rawValue: 1 << 2) }
}

//@ usernotifications/unnotificationpresentationoptions
public struct UNNotificationPresentationOptions: OptionSet, Sendable {
    public let rawValue: UInt
    public init(rawValue: UInt) { self.rawValue = rawValue }
    //@ usernotifications/unnotificationpresentationoptions/sound
    public static var sound: UNNotificationPresentationOptions { return UNNotificationPresentationOptions(rawValue: 1 << 1) }
    //@ usernotifications/unnotificationpresentationoptions/list
    public static var list: UNNotificationPresentationOptions { return UNNotificationPresentationOptions(rawValue: 1 << 3) }
    //@ usernotifications/unnotificationpresentationoptions/banner
    public static var banner: UNNotificationPresentationOptions { return UNNotificationPresentationOptions(rawValue: 1 << 4) }
}

//@ usernotifications/unusernotificationcenter
open class UNUserNotificationCenter: NSObject {
    nonisolated(unsafe) static let one = UNUserNotificationCenter()
    nonisolated(unsafe) public static var stubRequests: [UNNotificationRequest] = []
    //@ usernotifications/unusernotificationcenter/current()
    open class func current() -> UNUserNotificationCenter { return one }
    //@ usernotifications/unusernotificationcenter/requestauthorization(options:completionhandler:)
    open func requestAuthorization(options: UNAuthorizationOptions = [], completionHandler: @escaping @Sendable (Bool, (any Error)?) -> Void) { completionHandler(true, nil) }
    //@ usernotifications/unusernotificationcenter/add(_:withcompletionhandler:)
    open func add(_ request: UNNotificationRequest, withCompletionHandler completionHandler: (@Sendable ((any Error)?) -> Void)? = nil) { UNUserNotificationCenter.stubRequests.append(request); completionHandler?(nil) }
    //@ usernotifications/unusernotificationcenter/getpendingnotificationrequests(completionhandler:)
    open func getPendingNotificationRequests(completionHandler: @escaping @Sendable ([UNNotificationRequest]) -> Void) { completionHandler([]) }
    //@ usernotifications/unusernotificationcenter/removependingnotificationrequests(withidentifiers:)
    open func removePendingNotificationRequests(withIdentifiers identifiers: [String]) {}
    //@ usernotifications/unusernotificationcenter/removedeliverednotifications(withidentifiers:)
    open func removeDeliveredNotifications(withIdentifiers identifiers: [String]) {}
    /// Which of the next two were called, for the tests.
    nonisolated(unsafe) public static var stubEmptied: [String] = []
    //@ usernotifications/unusernotificationcenter/removeallpendingnotificationrequests()
    open func removeAllPendingNotificationRequests() { UNUserNotificationCenter.stubEmptied.append("pending") }
    //@ usernotifications/unusernotificationcenter/removealldeliverednotifications()
    open func removeAllDeliveredNotifications() { UNUserNotificationCenter.stubEmptied.append("delivered") }
}
