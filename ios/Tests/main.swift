// Compile with Quota.swift and pipe in the Python fixture from test_live_quota.
import Foundation

let snapshot = try JSONDecoder().decode(Snapshot.self, from: FileHandle.standardInput.readDataToEndOfFile())
precondition(snapshot.items.count == 5)
precondition(snapshot.ordered.first?.id == "codex" && snapshot.ordered.first?.week == 0)
precondition(snapshot.items.first { $0.id == "grok" }?.week == nil)
precondition(snapshot.items.first { $0.id == "web" }?.current == 93)
precondition(snapshot.items.first { $0.id == "claude" }?.fiveHour == 76)
precondition(Reading.clock(snapshot.ordered.first!.resetAt!, format: "MM/dd HH:mm") == "12/25 00:30")
let empty = try JSONDecoder().decode(Snapshot.self, from: Data(#"{"collectedAt":null,"items":[]}"#.utf8))
precondition(empty.items.isEmpty && empty.collectedAt == nil)
precondition(QuotaAPI.endpoint(host: "203.0.113.8")?.absoluteString == "https://203.0.113.8/v1/quota")
for host in ["203.0.113.8:2587", "localhost", "127.0.0.1", "0.0.0.0", "999.0.0.1", "100.64.1.0@host"] {
    precondition(QuotaAPI.endpoint(host: host) == nil)
}
print("Swift quota contract OK")

let stamp = Date(timeIntervalSince1970: snapshot.collectedAt!)
let expected = "上次更新 " + Reading.clock(snapshot.collectedAt!, format: "MM/dd HH:mm")
let normal = Reading(snapshot: snapshot, fetched: stamp.addingTimeInterval(300), error: nil)
precondition(normal.status == expected && normal.nextQueryDelay == 1800)
let offline = Reading(snapshot: snapshot, fetched: stamp.addingTimeInterval(3600), error: "连接失败")
precondition(offline.status == "离线缓存 · " + expected && offline.nextQueryDelay == 900)
let stale = Reading(snapshot: snapshot, fetched: stamp.addingTimeInterval(3600), error: nil)
precondition(stale.status == "数据较旧 · " + expected)
let noReport = Reading(snapshot: empty, fetched: .now, error: nil)
precondition(noReport.status == "等待 Mac 上报" && noReport.nextQueryDelay == 900)
print("Update time and automatic polling OK")

let grantJSON = #"{"collectedAt":1,"items":[],"grant":{"remainingCents":3250,"totalCents":5000,"received":"2026-04-01","expires":"2026-05-01"}}"#
let grant = try JSONDecoder().decode(Snapshot.self, from: Data(grantJSON.utf8)).grant!
precondition(grant.fraction == 0.65 && grant.left == "$32.50" && grant.total == "$50")
precondition(grant.expiry == "05/01 到期" && snapshot.grant == nil)
print("Optional grant and legacy snapshots OK")

let first = snapshot.ordered.first!
let reset = Date(timeIntervalSince1970: first.resetAt!)
precondition(first.countdown(at: reset.addingTimeInterval(-76 * 3600 - 120)) == "3d 4h")
precondition(first.countdown(at: reset.addingTimeInterval(-86400)) == "1d")
precondition(first.countdown(at: reset.addingTimeInterval(-3600)) == "1h")
precondition(first.countdown(at: reset.addingTimeInterval(-3599)) == "<1h")
precondition(first.countdown(at: reset) == "待刷新")
precondition(QuotaItem(id: "web", week: 1, resetAt: nil, fiveHour: nil, current: nil).countdown(at: reset) == "—")
print("Weekly reset countdown OK")
