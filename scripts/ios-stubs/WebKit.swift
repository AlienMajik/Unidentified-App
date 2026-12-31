// Stand-in for the part of WebKit the app uses (see UIKit.swift for the `//@` marks).
import UIKit

//@ webkit/wkwebview
@MainActor open class WKWebView: UIView {
    //@ webkit/wkwebview/evaluatejavascript(_:completionhandler:)
    open func evaluateJavaScript(_ javaScriptString: String, completionHandler: (@MainActor @Sendable (Any?, (any Error)?) -> Void)? = nil) {}
}

//@ webkit/wkwebsitedatatypediskcache
public let WKWebsiteDataTypeDiskCache: String = "WKWebsiteDataTypeDiskCache"
//@ webkit/wkwebsitedatatypememorycache
public let WKWebsiteDataTypeMemoryCache: String = "WKWebsiteDataTypeMemoryCache"
//@ webkit/wkwebsitedatastore
@MainActor open class WKWebsiteDataStore: NSObject {
    static let one = WKWebsiteDataStore()
    /// What was asked to be removed, for the tests.
    public static var stubRemoved: [Set<String>] = []
    //@ webkit/wkwebsitedatastore/default()
    open class func `default`() -> WKWebsiteDataStore { return one }
    //@ webkit/wkwebsitedatastore/allwebsitedatatypes()
    open class func allWebsiteDataTypes() -> Set<String> { return [WKWebsiteDataTypeDiskCache, WKWebsiteDataTypeMemoryCache, "stub: databases"] }
    //@ webkit/wkwebsitedatastore/removedata(oftypes:modifiedsince:completionhandler:)
    open func removeData(ofTypes dataTypes: Set<String>, modifiedSince date: Date, completionHandler: @escaping @MainActor @Sendable () -> Void) { WKWebsiteDataStore.stubRemoved.append(dataTypes); completionHandler() }
}
