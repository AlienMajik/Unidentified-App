import Foundation

/// The files the native side keeps for itself in Application Support, one JSON object per line: `track.jsonl` (where the
/// phone was) and `radio.jsonl` (changes of the radio technology).
///
/// They say where somebody was and when, so two rules hold for them:
/// - Marked to be left out of backups: an iCloud or Finder backup would be a copy outside the phone. Apple calls the mark
///   guidance for the system, not a guarantee.
/// - Encrypted until the first unlock after a restart. That is iOS's default and also holds for the web view's storage, where
///   the page keeps the same places and the cells. So a tool that copies files off a phone gets them although the phone is
///   locked, if it was unlocked once since it started; only a phone that was switched off and not unlocked since keeps them.
///   A stricter class is possible here: "complete unless open" does not allow appending to a file on a locked phone, but
///   creating one, so each batch would be a file of its own, merged at the next unlock. It is not done yet because it needs
///   tests on a phone. "Complete" for the whole app would hide the recorder's own switch from a start in the background.
enum PrivateFiles {
    private static let protection = Data.WritingOptions.completeFileProtectionUntilFirstUserAuthentication

    static func url(_ name: String) -> URL {
        let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent(name)
    }

    static func excludeFromBackup(_ item: URL) {
        guard FileManager.default.fileExists(atPath: item.path) else { return }
        var item = item
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? item.setResourceValues(values)
    }

    /// Files written by earlier versions, and the web view's storage: the page keeps the same positions and cell history
    /// in IndexedDB, which WebKit puts under Library/WebKit and lets into backups once it is a day old. The folder's
    /// flag covers everything below it, whatever WebKit sets on the folders inside.
    static func excludeAllFromBackup() {
        excludeFromBackup(url("track.jsonl"))
        excludeFromBackup(url("radio.jsonl"))
        if let library = FileManager.default.urls(for: .libraryDirectory, in: .userDomainMask).first {
            excludeFromBackup(library.appendingPathComponent("WebKit", isDirectory: true))
        }
    }

    /// Appends complete lines and returns the new size of the file; nil when nothing was written.
    ///
    /// Only throwing calls here: FileHandle's older `write(_:)` raises an Objective-C exception when the disk is full,
    /// which Swift cannot catch, so the app would be killed in the background, again and again.
    @discardableResult
    static func append(_ lines: Data, to file: URL) -> UInt64? {
        guard FileManager.default.fileExists(atPath: file.path) else {
            return replace(file, with: lines) ? UInt64(lines.count) : nil
        }
        guard let handle = try? FileHandle(forWritingTo: file) else { return nil }
        defer { try? handle.close() }
        guard let end = try? handle.seekToEnd() else { return nil }
        do {
            try handle.write(contentsOf: lines)
        } catch {
            try? handle.truncate(atOffset: end)   // half a line would also spoil the next one
            return nil
        }
        return end + UInt64(lines.count)
    }

    /// Writes the whole file. A replaced file is a new one, so it needs its flag again.
    @discardableResult
    static func replace(_ file: URL, with lines: Data) -> Bool {
        do {
            try lines.write(to: file, options: [.atomic, protection])
        } catch {
            return false
        }
        excludeFromBackup(file)
        return true
    }

    /// The file's lines; empty when there is no file, nil when there is one that cannot be read right now.
    /// Damaged bytes become replacement characters: one of them must not hide the rest of the file.
    static func lines(of file: URL) -> [Substring]? {
        guard FileManager.default.fileExists(atPath: file.path) else { return [] }
        guard let data = try? Data(contentsOf: file) else { return nil }
        return String(decoding: data, as: UTF8.self).split(separator: "\n")
    }

    /// The JSON objects whose time `t` (ms) is later than `since`; lines that are not such objects are left out.
    static func entries(of file: URL, since: Double) -> [[String: Any]] {
        var out: [[String: Any]] = []
        for line in lines(of: file) ?? [] {
            guard let object = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any],
                  let t = object["t"] as? Double, t > since else { continue }
            out.append(object)
        }
        return out
    }

    /// One JSON object as a line, nil when it holds something JSON cannot express (such as a NaN coordinate).
    static func line(_ object: [String: Any]) -> Data? {
        guard JSONSerialization.isValidJSONObject(object),
              var data = try? JSONSerialization.data(withJSONObject: object) else { return nil }
        data.append(0x0a)
        return data
    }

    static func remove(_ file: URL) {
        try? FileManager.default.removeItem(at: file)
    }
}
