// What Apple's Foundation has and the open-source Foundation for Linux has not. Compiled together with the app's files, which
// only import Foundation and could not see it in another module.
import Foundation

//@ foundation/nserrorpointer ~ Apple's is AutoreleasingUnsafeMutablePointer, which only exists with Objective-C
public typealias NSErrorPointer = UnsafeMutablePointer<NSError?>?

//@ foundation/nsfilecoordinator
open class NSFileCoordinator: NSObject {
    //@ foundation/nsfilecoordinator/readingoptions
    public struct ReadingOptions: OptionSet, Sendable {
        public let rawValue: UInt
        public init(rawValue: UInt) { self.rawValue = rawValue }
    }
    /// Test switch: refuse, as the real one does for a file that cannot be downloaded.
    nonisolated(unsafe) public static var stubRefuses = false
    //@ foundation/nsfilecoordinator/init(filepresenter:)
    public init(filePresenter filePresenterOrNil: (any NSFilePresenter)?) {}
    //@ foundation/nsfilecoordinator/coordinate(readingitemat:options:error:byaccessor:)
    open func coordinate(readingItemAt url: URL, options: NSFileCoordinator.ReadingOptions = [], error outError: NSErrorPointer, byAccessor reader: (URL) -> Void) {
        if NSFileCoordinator.stubRefuses { outError?.pointee = NSError(domain: NSCocoaErrorDomain, code: 256) } else { reader(url) }
    }
}
//@ foundation/nsfilepresenter
public protocol NSFilePresenter: NSObjectProtocol {}

//@ foundation/urlcache
open class URLCache: NSObject {
    nonisolated(unsafe) public static var stubEmptied = 0
    nonisolated(unsafe) static let one = URLCache()
    //@ foundation/urlcache/shared
    open class var shared: URLCache { get { return one } set {} }
    //@ foundation/urlcache/removeallcachedresponses()
    open func removeAllCachedResponses() { URLCache.stubEmptied += 1 }
}

extension URL {
    //@ foundation/url/startaccessingsecurityscopedresource()
    public func startAccessingSecurityScopedResource() -> Bool { return false }
    //@ foundation/url/stopaccessingsecurityscopedresource()
    public func stopAccessingSecurityScopedResource() {}
}

// Linux has these too, but in a module of their own, which the app's files do not import.
//@ foundation/urlrequest
public struct URLRequest: Sendable {
    public var stubURL: URL
    public var stubHeaders: [String: String] = [:]
    //@ foundation/urlrequest/init(url:cachepolicy:timeoutinterval:)
    public init(url: URL, cachePolicy: URLRequest.CachePolicy = .useProtocolCachePolicy, timeoutInterval: TimeInterval = 60.0) { stubURL = url }
    //@ foundation/urlrequest/setvalue(_:forhttpheaderfield:)
    public mutating func setValue(_ value: String?, forHTTPHeaderField field: String) { stubHeaders[field] = value }
    //@ foundation/urlrequest/cachepolicy-swift.typealias
    public typealias CachePolicy = NSURLRequest.CachePolicy
}
//@ foundation/nsurlrequest
open class NSURLRequest: NSObject {
    //@ foundation/nsurlrequest/cachepolicy-swift.enum
    public enum CachePolicy: UInt, Sendable {
        //@ foundation/nsurlrequest/cachepolicy-swift.enum/useprotocolcachepolicy
        case useProtocolCachePolicy
    }
}
//@ foundation/urlresponse
open class URLResponse: NSObject, @unchecked Sendable {}
//@ foundation/httpurlresponse
open class HTTPURLResponse: URLResponse, @unchecked Sendable {
    public var stubStatus = 200
    //@ foundation/httpurlresponse/statuscode
    open var statusCode: Int { get { return stubStatus } }
}
//@ foundation/urlsessionconfiguration
open class URLSessionConfiguration: NSObject, @unchecked Sendable {
    //@ foundation/urlsessionconfiguration/ephemeral
    open class var ephemeral: URLSessionConfiguration { get { return URLSessionConfiguration() } }
    //@ foundation/urlsessionconfiguration/timeoutintervalforrequest
    open var timeoutIntervalForRequest: TimeInterval = 60
    //@ foundation/urlsessionconfiguration/timeoutintervalforresource
    open var timeoutIntervalForResource: TimeInterval = 604800
}
//@ foundation/urlsessiontask
open class URLSessionTask: NSObject, @unchecked Sendable {
    var stubStart: (() -> Void)?
    //@ foundation/urlsessiontask/resume()
    open func resume() { stubStart?() }
}
//@ foundation/urlsessiondownloadtask
open class URLSessionDownloadTask: URLSessionTask, @unchecked Sendable {}
//@ foundation/urlsession
open class URLSession: NSObject, @unchecked Sendable {
    /// What was asked, and what the pretend server answers: a file, a status, an error.
    nonisolated(unsafe) public static var stubAsked: [URLRequest] = []
    nonisolated(unsafe) public static var stubAnswer: (URL?, Int, (any Error)?) = (nil, 200, nil)
    nonisolated(unsafe) public static var stubEnded = 0
    //@ foundation/urlsession/init(configuration:)
    public init(configuration: URLSessionConfiguration) {}
    //@ foundation/urlsession/downloadtask(with:completionhandler:)-4a84s
    open func downloadTask(with request: URLRequest, completionHandler: @escaping @Sendable (URL?, URLResponse?, (any Error)?) -> Void) -> URLSessionDownloadTask {
        let task = URLSessionDownloadTask()
        task.stubStart = {
            URLSession.stubAsked.append(request)
            let (file, status, error) = URLSession.stubAnswer
            let response = HTTPURLResponse()
            response.stubStatus = status
            completionHandler(file, error == nil ? response : nil, error)
            // the real one deletes its file as soon as the handler returns
            if let file = file { try? FileManager.default.removeItem(at: file) }
        }
        return task
    }
    //@ foundation/urlsession/finishtasksandinvalidate()
    open func finishTasksAndInvalidate() { URLSession.stubEnded += 1 }
}
