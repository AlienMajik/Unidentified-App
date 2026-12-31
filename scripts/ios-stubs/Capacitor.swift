// Stand-in for the part of Capacitor's iOS runtime the app uses. `//= <file> | <text>` quotes the line of
// node_modules/@capacitor/ios/Capacitor/Capacitor/<file> the next declaration stands for; verify-stubs.py checks that the
// line is still there. The Objective-C headers carry no nullability for CAPPluginMethod, so Swift sees `!` there.
import Foundation
import UIKit
import WebKit
import UserNotifications

// JSTypes.swift
public protocol JSValue {}
extension String: JSValue {}
extension Bool: JSValue {}
extension Int: JSValue {}
extension Double: JSValue {}
//= JSTypes.swift | public typealias JSObject = [String: JSValue]
public typealias JSObject = [String: JSValue]
//= PluginCallResult.swift | public typealias PluginCallResultData = [String: Any]
public typealias PluginCallResultData = [String: Any]

//= CAPPluginCall.h | @interface CAPPluginCall : NSObject
open class CAPPluginCall: NSObject {
    //= CAPPluginCall.h | @property (nonatomic, strong) NSDictionary *options;
    open var options: [AnyHashable: Any]! = [:]
    public var stubResult: PluginCallResultData?
    public var stubRejected: String?
    public init(stub options: [AnyHashable: Any]) { super.init(); self.options = options }
}

extension CAPPluginCall {
    //= JSTypes.swift | public func getString(_ key: String) -> String? {
    public func getString(_ key: String) -> String? { return options[key] as? String }
    //= JSTypes.swift | public func getString(_ key: String, _ defaultValue: String) -> String {
    public func getString(_ key: String, _ defaultValue: String) -> String { return getString(key) ?? defaultValue }
    //= JSTypes.swift | public func getDouble(_ key: String) -> Double? {
    public func getDouble(_ key: String) -> Double? { return options[key] as? Double }
    //= JSTypes.swift | public func getDouble(_ key: String, _ defaultValue: Double) -> Double {
    public func getDouble(_ key: String, _ defaultValue: Double) -> Double { return getDouble(key) ?? defaultValue }
    //= JSTypes.swift | public func getBool(_ key: String) -> Bool? {
    public func getBool(_ key: String) -> Bool? { return options[key] as? Bool }
    //= CAPPluginCall.swift | func resolve() {
    public func resolve() { stubResult = [:] }
    //= CAPPluginCall.swift | func resolve(_ data: PluginCallResultData = [:]) {
    public func resolve(_ data: PluginCallResultData = [:]) { stubResult = data }
    //= CAPPluginCall.swift | func reject(_ message: String, _ code: String? = nil, _ error: Error? = nil, _ data: PluginCallResultData? = nil) {
    public func reject(_ message: String, _ code: String? = nil, _ error: Error? = nil, _ data: PluginCallResultData? = nil) { stubRejected = message }
}

//= CAPBridgedPlugin.h | #define CAPPluginReturnPromise @"promise"
public let CAPPluginReturnPromise: String = "promise"

//= CAPPluginMethod.h | @interface CAPPluginMethod : NSObject
open class CAPPluginMethod: NSObject {
    public let stubName: String
    //= CAPPluginMethod.h | - (instancetype)initWithName:(NSString *)name returnType:(CAPPluginReturnType *)returnType;
    public init!(name: String!, returnType: String!) { stubName = name }
}

//= CAPBridgedPlugin.h | @protocol CAPBridgedPlugin <NSObject>
public protocol CAPBridgedPlugin: NSObjectProtocol {
    //= CAPBridgedPlugin.h | @property (nonnull, readonly) NSString *identifier;
    var identifier: String { get }
    //= CAPBridgedPlugin.h | @property (nonnull, readonly) NSString *jsName;
    var jsName: String { get }
    //= CAPBridgedPlugin.h | @property (nonnull, readonly) NSArray<CAPPluginMethod *> *pluginMethods;
    var pluginMethods: [CAPPluginMethod] { get }
}

//= CAPPlugin.h | @interface CAPPlugin : NSObject
open class CAPPlugin: NSObject {
    public var stubEvents: [(String, [String: Any]?)] = []
    //= CAPPlugin.h | @property (nonatomic, weak, nullable) id<CAPBridgeProtocol> bridge;
    open weak var bridge: CAPBridgeProtocol?
    //= CAPPlugin.h | -(void)load;
    open func load() {}
    //= CAPPlugin.h | - (void)notifyListeners:(NSString* _Nonnull)eventName data:(NSDictionary<NSString *, id>* _Nullable)data;
    open func notifyListeners(_ eventName: String, data: [String: Any]?) { stubEvents.append((eventName, data)) }
    //= CAPPlugin.h | - (void)notifyListeners:(NSString* _Nonnull)eventName data:(NSDictionary<NSString *, id>* _Nullable)data retainUntilConsumed:(BOOL)retain;
    open func notifyListeners(_ eventName: String, data: [String: Any]?, retainUntilConsumed retain: Bool) { stubEvents.append((eventName, data)) }
}

//= NotificationHandlerProtocol.swift | @objc(CAPNotificationHandlerProtocol) public protocol NotificationHandlerProtocol {
public protocol NotificationHandlerProtocol: AnyObject {
    //= NotificationHandlerProtocol.swift | func willPresent(notification: UNNotification) -> UNNotificationPresentationOptions
    func willPresent(notification: UNNotification) -> UNNotificationPresentationOptions
    //= NotificationHandlerProtocol.swift | func didReceive(response: UNNotificationResponse)
    func didReceive(response: UNNotificationResponse)
}

//= NotificationRouter.swift | @objc(CAPNotificationRouter) public class NotificationRouter: NSObject, UNUserNotificationCenterDelegate {
public class NotificationRouter: NSObject {
    //= NotificationRouter.swift | public weak var localNotificationHandler: NotificationHandlerProtocol? {
    public weak var localNotificationHandler: NotificationHandlerProtocol?
}

//= CAPBridgeProtocol.swift | @objc public protocol CAPBridgeProtocol: NSObjectProtocol {
public protocol CAPBridgeProtocol: NSObjectProtocol {
    //= CAPBridgeProtocol.swift | var webView: WKWebView? { get }
    var webView: WKWebView? { get }
    //= CAPBridgeProtocol.swift | var notificationRouter: NotificationRouter { get }
    var notificationRouter: NotificationRouter { get }
    //= CAPBridgeProtocol.swift | func registerPluginInstance(_ pluginInstance: CAPPlugin)
    func registerPluginInstance(_ pluginInstance: CAPPlugin)
}

//= CAPBridgeViewController.swift | @objc open class CAPBridgeViewController: UIViewController {
@MainActor open class CAPBridgeViewController: UIViewController {
    //= CAPBridgeViewController.swift | public final var bridge: CAPBridgeProtocol? {
    public final var bridge: CAPBridgeProtocol? { return nil }
    //= CAPBridgeViewController.swift | open func capacitorDidLoad() {
    open func capacitorDidLoad() {}
}

//= CAPSceneDelegateProxy.swift | public class SceneDelegateProxy: NSObject, UISceneDelegate {
@MainActor public class SceneDelegateProxy: NSObject, UISceneDelegate {
    //= CAPSceneDelegateProxy.swift | public static let shared = SceneDelegateProxy()
    public static let shared = SceneDelegateProxy()
    //= CAPSceneDelegateProxy.swift | public func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options connectionOptions: UIScene.ConnectionOptions) {
    public func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options connectionOptions: UIScene.ConnectionOptions) {}
    //= CAPSceneDelegateProxy.swift | public func scene(_ scene: UIScene, openURLContexts URLContexts: Set<UIOpenURLContext>) {
    public func scene(_ scene: UIScene, openURLContexts URLContexts: Set<UIOpenURLContext>) {}
    //= CAPSceneDelegateProxy.swift | public func scene(_ scene: UIScene, continue userActivity: NSUserActivity) {
    public func scene(_ scene: UIScene, continue userActivity: NSUserActivity) {}
    public func sceneDidEnterBackground(_ scene: UIScene) {}   // stub: optional in the real protocol, so absent from the real class
    public func sceneWillEnterForeground(_ scene: UIScene) {}   // stub: as above
}
