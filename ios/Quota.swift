import Foundation
import Security

struct QuotaItem: Codable, Identifiable {
    let id: String
    let week: Double?
    let resetAt: TimeInterval?
    let fiveHour: Double?
    let current: Double?
    var name: String? = nil
    var color: String? = nil

    func countdown(at date: Date) -> String {
        guard let resetAt else { return "—" }
        let seconds = resetAt - date.timeIntervalSince1970
        guard seconds > 0 else { return "待刷新" }
        let hours = Int(seconds / 3600)
        if hours == 0 { return "<1h" }
        if hours < 24 { return "\(hours)h" }
        let days = "\(hours / 24)d"
        return hours % 24 == 0 ? days : days + " \(hours % 24)h"
    }

    var title: String {
        if let name { return name }
        switch id {
        case "codex": return "Codex"
        case "claude": return "Claude/GPT"
        case "grok": return "Grok"
        case "antigravity": return "Antigravity"
        case "web": return "Gemini Web"
        default: return id
        }
    }
}

struct APICosts: Codable {
    let month: String
    let asOf: TimeInterval
    let spentUSD: String
    let budgetUSD: Int

    static var utc: Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(secondsFromGMT: 0)!
        return calendar
    }

    func current(at date: Date) -> APICosts? {
        let stamp = Date(timeIntervalSince1970: asOf)
        let calendar = Self.utc
        guard (1...999999).contains(budgetUSD), stamp <= date,
              calendar.isDate(stamp, equalTo: date, toGranularity: .month),
              month == String(format: "%04d-%02d", calendar.component(.year, from: stamp),
                              calendar.component(.month, from: stamp)),
              spentUSD.range(of: #"^-?[0-9]{1,12}(?:[.][0-9]{1,18})?$"#, options: .regularExpression) != nil,
              amount != nil else { return nil }
        return self
    }

    private var amount: Decimal? { Decimal(string: spentUSD, locale: Locale(identifier: "en_US_POSIX")) }
    private func usd(_ value: Decimal) -> String {
        if value != 0 && abs(value) < Decimal(1) / 100 {
            return value < 0 ? "-<$0.01" : "<$0.01"
        }
        let f = NumberFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.numberStyle = .decimal
        f.minimumFractionDigits = 2
        f.maximumFractionDigits = 2
        f.roundingMode = .halfEven
        return "$" + (f.string(from: NSDecimalNumber(decimal: value)) ?? "—")
    }

    var spent: String { amount.map(usd) ?? "暂无" }
    var over: Bool { amount.map { $0 > Decimal(budgetUSD) } ?? false }
    var difference: String {
        guard let amount else { return "暂无" }
        return (over ? "超预算 " : "预算剩余 ") + usd(abs(Decimal(budgetUSD) - amount))
    }
}

struct Snapshot: Codable {
    let collectedAt: TimeInterval?
    let items: [QuotaItem]
    var costs: APICosts? = nil
    var budgetUSD: Int? = nil

    // Earlier relays only accept the old fixed budget in costs. Prefer the
    // local build setting on that protocol, until a top-level budget arrives.
    private var effectiveBudget: Int? {
        budgetUSD ?? Int(QuotaAPI.setting("QuotaBudgetUSD")) ?? costs?.budgetUSD
    }

    func currentCosts(at date: Date) -> APICosts? {
        guard let c = costs, let dollars = effectiveBudget else { return nil }
        return APICosts(month: c.month, asOf: c.asOf, spentUSD: c.spentUSD,
                        budgetUSD: dollars).current(at: date)
    }

    var monthlyBudget: String {
        guard let dollars = effectiveBudget,
              (1...999999).contains(dollars) else { return "—" }
        return "$\(dollars).00"
    }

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
    static func endpoint(host: String) -> URL? {
        let parts = host.split(separator: ".", omittingEmptySubsequences: false).compactMap { UInt8($0) }
        guard parts.count == 4, parts.map({ String($0) }).joined(separator: ".") == host,
              ![0, 127].contains(parts[0]), parts[0] < 224 else { return nil }
        return URL(string: "https://\(host)/v1/quota")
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
        endpoint(host: setting("QuotaIP"))
    }

    private static var cache: URL? {
        guard let host = url?.host else { return nil }
        let directory = FileManager.default.containerURL(
            forSecurityApplicationGroupIdentifier: setting("QuotaGroup"))
        return directory?.appendingPathComponent("quota-\(host)-443.json")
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
