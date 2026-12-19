import Foundation
import Security

struct QuotaItem: Codable, Identifiable {
    let id: String
    let week: Double?
    let resetAt: TimeInterval?
    let fiveHour: Double?
    let current: Double?

    var title: String {
        switch id {
        case "codex": return "Codex"
        case "claude": return "Claude/GPT"
        case "grok": return "Grok"
        case "antigravity": return "Antigravity"
        default: return "Gemini Web"
        }
    }
}

struct Snapshot: Codable {
    let collectedAt: TimeInterval?
    let items: [QuotaItem]

    static let empty = Snapshot(collectedAt: nil, items: [])

    var ordered: [QuotaItem] {
        items.sorted { ($0.resetAt ?? .infinity) < ($1.resetAt ?? .infinity) }
    }
}

struct Reading: Codable {
    let snapshot: Snapshot
    let fetched: Date
    let error: String?

    static func clock(_ time: TimeInterval, format: String) -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = TimeZone(identifier: "Asia/Shanghai")
        f.dateFormat = format
        return f.string(from: Date(timeIntervalSince1970: time))
    }

    var nextQueryDelay: TimeInterval {
        snapshot.items.isEmpty || error != nil ? 900 : 1800
    }

    var status: String {
        guard let stamp = snapshot.collectedAt else { return error ?? "等待 Mac 上报" }
        let updated = "上次更新 " + Self.clock(stamp, format: "MM/dd HH:mm")
        if error != nil { return "离线缓存 · " + updated }
        if fetched.timeIntervalSince1970 - stamp > 900 { return "数据较旧 · " + updated }
        return updated
    }
}

enum QuotaAPI {
    static func endpoint(host: String, port: String) -> URL? {
        let parts = host.split(separator: ".", omittingEmptySubsequences: false).compactMap { UInt8($0) }
        guard parts.count == 4, parts.map({ String($0) }).joined(separator: ".") == host,
              ![0, 127].contains(parts[0]), parts[0] < 224, port == "8443" else { return nil }
        return URL(string: "https://\(host):8443/v1/quota")
    }

    // The app and extension share a Keychain item, never a key in the bundle.
    private static var keyQuery: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrAccessGroup as String: setting("QuotaGroup"),
         kSecAttrService as String: "QuotaCheck.read",
         kSecAttrAccount as String: url?.absoluteString ?? ""]
    }

    static func readKey() -> String? {
        var query = keyQuery
        query[kSecReturnData as String] = true
        var value: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &value) == errSecSuccess,
              let bytes = value as? Data else { return nil }
        return String(data: bytes, encoding: .utf8)
    }

    static func saveKey(_ input: String) -> Bool {
        let value = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard url != nil, value.utf8.count == 64, value.allSatisfy({ $0.isHexDigit }) else { return false }
        let attributes: [String: Any] = [
            kSecValueData as String: Data(value.lowercased().utf8),
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        ]
        let query = keyQuery
        let status = SecItemUpdate(query as CFDictionary, attributes as CFDictionary)
        if status == errSecItemNotFound {
            return SecItemAdd(query.merging(attributes) { _, new in new } as CFDictionary, nil) == errSecSuccess
        }
        return status == errSecSuccess
    }

    static func setting(_ key: String) -> String {
        Bundle.main.object(forInfoDictionaryKey: key) as? String ?? ""
    }

    static var url: URL? {
        endpoint(host: setting("QuotaIP"), port: setting("QuotaPort"))
    }

    private static var cache: URL? {
        guard let host = url?.host, let port = url?.port else { return nil }
        let directory = FileManager.default.containerURL(
            forSecurityApplicationGroupIdentifier: setting("QuotaGroup"))
        return directory?.appendingPathComponent("quota-\(host)-\(port).json")
    }

    static func cached() -> Reading? {
        guard let cache, let bytes = try? Data(contentsOf: cache) else { return nil }
        return try? JSONDecoder().decode(Reading.self, from: bytes)
    }

    static func query(afterSetup: Bool = false) async -> Reading {
        let previous = cached()
        if !afterSetup, let previous, abs(previous.fetched.timeIntervalSinceNow) < 10 {
            return previous
        }
        guard let url else {
            return Reading(snapshot: .empty, fetched: Date(), error: "未设置服务地址")
        }
        guard let key = readKey() else {
            return Reading(snapshot: .empty, fetched: Date(), error: "请在 App 中设置只读密钥")
        }
        let result: Reading
        do {
            let config = URLSessionConfiguration.ephemeral
            config.connectionProxyDictionary = [:]
            config.timeoutIntervalForResource = 7
            let session = URLSession(configuration: config, delegate: NoRedirect(), delegateQueue: nil)
            defer { session.finishTasksAndInvalidate() }
            var request = URLRequest(url: url)
            request.httpMethod = "GET"
            request.setValue("Bearer " + key, forHTTPHeaderField: "Authorization")
            let (bytes, response) = try await session.data(for: request)
            let status = (response as? HTTPURLResponse)?.statusCode
            if status == 401 || status == 403 { throw URLError(.noPermissionsToReadFile) }
            guard status == 200, bytes.count <= 8192 else { throw URLError(.badServerResponse) }
            let snapshot = try JSONDecoder().decode(Snapshot.self, from: bytes)
            result = Reading(snapshot: snapshot, fetched: Date(), error: nil)
        } catch {
            let denied = (error as? URLError)?.code == .noPermissionsToReadFile
            result = Reading(snapshot: denied ? .empty : previous?.snapshot ?? .empty,
                             fetched: Date(), error: denied ? "无读取权限" : "连接失败")
        }
        if !Task.isCancelled, let cache {
            try? JSONEncoder().encode(result).write(to: cache, options: .atomic)
        }
        return result
    }
}

private final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}
