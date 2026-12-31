// Stand-in for the part of UIKit the app uses. `//@ <page>` names the page on developer.apple.com/documentation the
// next declaration was copied from; apple-docs.json holds what that page said and verify-stubs.py compares the two.
// Delegate methods are plain requirements here (Apple marks them optional), so a wrong signature in the app is an error.
@_exported import Foundation

//@ uikit/uiresponder
@MainActor open class UIResponder: NSObject {
    nonisolated public override init() { super.init() }   // stub: NSObject's, which is not bound to the main actor
}

//@ uikit/uiapplication
@MainActor open class UIApplication: UIResponder {
    //@ uikit/uiapplication/launchoptionskey
    public struct LaunchOptionsKey: Hashable, RawRepresentable, Sendable {
        public var rawValue: String
        public init(rawValue: String) { self.rawValue = rawValue }
    }
    //@ uikit/uiapplication/userdidtakescreenshotnotification
    nonisolated public static let userDidTakeScreenshotNotification: NSNotification.Name = NSNotification.Name("UIApplicationUserDidTakeScreenshotNotification")
}

//@ uikit/uiapplicationdelegate
@MainActor public protocol UIApplicationDelegate: NSObjectProtocol {
    //@ uikit/uiapplicationdelegate/window
    var window: UIWindow? { get set }
    //@ uikit/uiapplicationdelegate/application(_:didfinishlaunchingwithoptions:)
    func application(_ application: UIApplication, didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?) -> Bool
    //@ uikit/uiapplicationdelegate/applicationprotecteddatadidbecomeavailable(_:)
    func applicationProtectedDataDidBecomeAvailable(_ application: UIApplication)
    //@ uikit/uiapplicationdelegate/application(_:configurationforconnecting:options:)
    func application(_ application: UIApplication, configurationForConnecting connectingSceneSession: UISceneSession, options: UIScene.ConnectionOptions) -> UISceneConfiguration
}

//@ uikit/uicolor
open class UIColor: NSObject, @unchecked Sendable {
    nonisolated(unsafe) static let one = UIColor()
    //@ uikit/uicolor/black
    open class var black: UIColor { return one }
}

//@ uikit/uiview
@MainActor open class UIView: UIResponder {
    public var stubSubviews: [UIView] = []
    weak var stubParent: UIView?
    //@ uikit/uiview/init(frame:)
    public init(frame: CGRect) { bounds = frame; super.init() }
    //@ uikit/uiview/bounds
    open var bounds: CGRect
    //@ uikit/uiview/backgroundcolor
    open var backgroundColor: UIColor?
    //@ uikit/uiview/autoresizingmask-swift.property
    open var autoresizingMask: UIView.AutoresizingMask { set { stubMask = newValue } get { return stubMask } }
    var stubMask: UIView.AutoresizingMask = []
    //@ uikit/uiview/addsubview(_:)
    open func addSubview(_ view: UIView) { stubSubviews.append(view); view.stubParent = self }
    //@ uikit/uiview/removefromsuperview()
    open func removeFromSuperview() { stubParent?.stubSubviews.removeAll { $0 === self }; stubParent = nil }
    //@ uikit/uiview/autoresizingmask-swift.struct
    public struct AutoresizingMask: OptionSet, Sendable {
        public let rawValue: UInt
        public init(rawValue: UInt) { self.rawValue = rawValue }
        //@ uikit/uiview/autoresizingmask-swift.struct/flexiblewidth
        public static var flexibleWidth: UIView.AutoresizingMask { return UIView.AutoresizingMask(rawValue: 1 << 1) }
        //@ uikit/uiview/autoresizingmask-swift.struct/flexibleheight
        public static var flexibleHeight: UIView.AutoresizingMask { return UIView.AutoresizingMask(rawValue: 1 << 4) }
    }
}

//@ uikit/uiviewcontroller
@MainActor open class UIViewController: UIResponder {}

//@ uikit/uiwindow
@MainActor open class UIWindow: UIView {
    //@ uikit/uiwindow/init(windowscene:)
    public init(windowScene: UIWindowScene) { super.init(frame: CGRect(x: 0, y: 0, width: 390, height: 844)) }
    //@ uikit/uiwindow/rootviewcontroller
    open var rootViewController: UIViewController?
    //@ uikit/uiwindow/makekeyandvisible()
    open func makeKeyAndVisible() {}
}

//@ uikit/uiopenurlcontext
@MainActor open class UIOpenURLContext: NSObject {
    //@ uikit/uiopenurlcontext/url
    open var url: URL { fatalError("stub") }
}

//@ uikit/uiscenesession
@MainActor open class UISceneSession: NSObject {
    //@ uikit/uiscenesession/role-swift.struct
    public struct Role: Hashable, RawRepresentable, Sendable {
        public var rawValue: String
        public init(rawValue: String) { self.rawValue = rawValue }
    }
    //@ uikit/uiscenesession/role-swift.property
    open var role: UISceneSession.Role { fatalError("stub") }
}

//@ uikit/uisceneconfiguration
@MainActor open class UISceneConfiguration: NSObject {
    //@ uikit/uisceneconfiguration/init(name:sessionrole:)
    public init(name: String?, sessionRole: UISceneSession.Role) {}
    //@ uikit/uisceneconfiguration/delegateclass
    open var delegateClass: AnyClass?
}

//@ uikit/uiscene
@MainActor open class UIScene: UIResponder {
    //@ uikit/uiscene/connectionoptions
    @MainActor open class ConnectionOptions: NSObject {
        //@ uikit/uiscene/connectionoptions/urlcontexts
        open var urlContexts: Set<UIOpenURLContext> { fatalError("stub") }
    }
}

//@ uikit/uiwindowscene
@MainActor open class UIWindowScene: UIScene {}

//@ uikit/uiscenedelegate
@MainActor public protocol UISceneDelegate: NSObjectProtocol {
    //@ uikit/uiscenedelegate/scene(_:willconnectto:options:)
    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options connectionOptions: UIScene.ConnectionOptions)
    //@ uikit/uiscenedelegate/scene(_:openurlcontexts:)
    func scene(_ scene: UIScene, openURLContexts URLContexts: Set<UIOpenURLContext>)
    //@ uikit/uiscenedelegate/scene(_:continue:)
    func scene(_ scene: UIScene, continue userActivity: NSUserActivity)
    //@ uikit/uiscenedelegate/scenedidenterbackground(_:)
    func sceneDidEnterBackground(_ scene: UIScene)
    //@ uikit/uiscenedelegate/scenewillenterforeground(_:)
    func sceneWillEnterForeground(_ scene: UIScene)
}

//@ uikit/uiwindowscenedelegate
@MainActor public protocol UIWindowSceneDelegate: UISceneDelegate {
    //@ uikit/uiwindowscenedelegate/window
    var window: UIWindow? { get set }
}

// Belongs to Foundation, but the open-source Foundation for Linux does not have it.

//@ foundation/nsuseractivity
open class NSUserActivity: NSObject {}
