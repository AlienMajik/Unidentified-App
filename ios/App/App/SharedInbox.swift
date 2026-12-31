import Foundation

/// Files opened with or shared to the app (a sysdiagnose .tar.gz, a CellGuard export, a CSV …): each is brought into
/// Caches/UnidentifiedInbox, handed to the web page by its path, and deleted when the page is done with it.
///
/// - The copy has a name of our own. The original one goes to the page as text only: Capacitor builds an address from the
///   path without encoding it, so a `#`, `?` or `%` in the name would make the file unreadable.
/// - Files that iOS had to copy for us (into Documents/Inbox) are moved, not copied again. iOS never empties that folder.
/// - A capture says where somebody was, so none outlives its use: what a crash or an older version left behind is deleted
///   at the next start.
/// - The same goes for the temporary folder: WebKit and the file chooser put a full copy of every picked file there, and
///   neither they nor iOS delete it for as long as there is room.
final class SharedInbox {
    static let shared = SharedInbox()

    struct File {
        let id: String
        let name: String
        let path: String
        let size: Int64
    }

    struct Refusal: LocalizedError {
        let errorDescription: String?
    }

    /// One file after the other: two big ones at once would only slow each other down. Also guards `handed`.
    private let queue = DispatchQueue(label: "unidentified.inbox", qos: .userInitiated)
    private let folder: URL
    private let systemInbox: URL
    private let temporary: URL
    /// Copies the page has not given back yet → when it got them.
    private var handed: [String: Date] = [:]
    /// A page that crashed never gives a file back; after this long nobody is reading it any more.
    private let abandoned: TimeInterval = 3600

    init(caches: URL = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0],
         documents: URL = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0],
         temporary: URL = FileManager.default.temporaryDirectory) {
        folder = caches.appendingPathComponent("UnidentifiedInbox", isDirectory: true)
        systemInbox = documents.appendingPathComponent("Inbox", isDirectory: true)
        self.temporary = temporary
    }

    /// Called before the window and its web view are created, so nothing is being read yet, and before any `take`.
    /// `arriving` are the files this start is about.
    func clean(arriving: [URL]) {
        // Listed now and not in the queue, so a file iOS delivers in the meantime is not taken for a leftover.
        let keep = arriving.map { $0.resolvingSymlinksInPath().path + "/" }
        let leftovers = (items(systemInbox) + items(temporary)).filter { item in
            let path = item.resolvingSymlinksInPath().path + "/"
            return !keep.contains { $0.hasPrefix(path) }
        }
        remove(leftovers)
    }

    /// Everything, also what the page has not given back yet: for the erase. Calls `then` on a background queue.
    func empty(then: @escaping @Sendable () -> Void) {
        // WebKit itself works in tmp/WebKit while the web view is there
        remove(items(systemInbox) + items(temporary).filter { $0.lastPathComponent != "WebKit" })
        queue.async(execute: then)
    }

    /// The page has read every file it got from the file chooser. Only those copies: a file shared from another app may be waiting.
    func releasePicked() {
        let folders = ["WKFileUploadPanel", "WKWebFileUpload", "WKVideoUpload"]
        let copies = items(temporary).filter { item in
            let name = item.lastPathComponent
            return name.hasSuffix("-Inbox") || folders.contains { name.hasPrefix($0) }
        }
        queue.async { copies.forEach { try? FileManager.default.removeItem(at: $0) } }
    }

    private func items(_ folder: URL) -> [URL] {
        return (try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? []
    }

    private func remove(_ leftovers: [URL]) {
        queue.async {
            self.handed.removeAll()
            for item in leftovers + [self.folder] {
                try? FileManager.default.removeItem(at: item)
            }
        }
    }

    /// Calls `then` on a background queue.
    func take(_ url: URL, then: @escaping @Sendable (Result<File, Error>) -> Void) {
        queue.async {
            then(Result { try self.store(url) })
        }
    }

    /// A download of this app: moved, not copied, and at once, because URLSession deletes its file when the completion handler returns.
    func adopt(_ url: URL, name: String) throws -> File {
        return try queue.sync {
            let id = UUID().uuidString
            let copy = copyURL(id)
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            try FileManager.default.moveItem(at: url, to: copy)
            handed[id] = Date()
            let size = try copy.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0
            return File(id: id, name: name, path: copy.path, size: Int64(size))
        }
    }

    /// The page has read the file (or gave up on it). Ids it does not have are ignored; a path is never accepted.
    func release(_ id: String) {
        queue.async { self.drop(id) }
    }

    private func copyURL(_ id: String) -> URL {
        return folder.appendingPathComponent(id + ".bin")
    }

    private func drop(_ id: String) {
        guard handed.removeValue(forKey: id) != nil else { return }
        try? FileManager.default.removeItem(at: copyURL(id))
    }

    private func store(_ url: URL) throws -> File {
        let secured = url.startAccessingSecurityScopedResource()
        defer { if secured { url.stopAccessingSecurityScopedResource() } }
        for (id, since) in handed where Date().timeIntervalSince(since) > abandoned {
            drop(id)
        }
        let id = UUID().uuidString
        let copy = copyURL(id)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        do {
            try bring(url, to: copy)
        } catch {
            try? FileManager.default.removeItem(at: copy)   // half a copy when the disk ran full
            throw error
        }
        handed[id] = Date()
        let size = try copy.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0
        return File(id: id, name: url.lastPathComponent, path: copy.path, size: Int64(size))
    }

    /// Reads through a file coordinator, which is what makes iCloud download a file that is not on the phone yet. When
    /// the coordinator refuses, the file is still tried directly.
    private func bring(_ url: URL, to copy: URL) throws {
        var result: Result<Void, Error>?
        let transfer = { (source: URL) in
            result = Result { try self.transfer(source, to: copy) }
        }
        var refused: NSError?
        NSFileCoordinator(filePresenter: nil).coordinate(readingItemAt: url, options: [], error: &refused, byAccessor: transfer)
        if result == nil { transfer(url) }
        try result?.get()
    }

    private func transfer(_ source: URL, to copy: URL) throws {
        let files = FileManager.default
        guard try source.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile == true else {
            throw Refusal(errorDescription: "this is a folder, not a file. Compress it first, then share the .zip")
        }
        // Only what lies in our own inbox is ours to move or delete; anything else belongs to another app or the user.
        let inbox = systemInbox.resolvingSymlinksInPath().path + "/"
        let ours = source.resolvingSymlinksInPath().path.hasPrefix(inbox)
        if ours && (try? files.moveItem(at: source, to: copy)) != nil { return }
        try files.copyItem(at: source, to: copy)
        if ours { try? files.removeItem(at: source) }
    }
}
