import SwiftUI
import WidgetKit

@main
struct QuotaApp: App {
    var body: some Scene {
        WindowGroup { Home() }
    }
}

private struct Home: View {
    @State private var reading = QuotaAPI.cached() ?? Reading(snapshot: .empty, fetched: .now, error: nil)
    @State private var key = ""
    @State private var saveFailed = false
    @State private var setupID = 0
    @Environment(\.scenePhase) private var phase

    var body: some View {
        NavigationStack {
            List {
                Section {
                    TimelineView(.periodic(from: .now, by: 60)) { context in
                        Dashboard(reading: reading, date: context.date, compact: false)
                    }.frame(height: 145)
                } footer: {
                    VStack(alignment: .leading) {
                        Text("周额度重置时间以北京时间显示。API 预算按 UTC 自然月统计，每月 1 日北京时间 08:00 切换。")
                        if reading.error == nil, let cost = reading.snapshot.costs?.current(at: .now) {
                            Text("API 已消费 $" + cost.spentUSD + " · 查询截至 " +
                                 Reading.clock(cost.asOf, format: "MM/dd HH:mm") + " 北京时间")
                        }
                    }
                }
                Section("只读服务") {
                    Text(QuotaAPI.url?.absoluteString ?? "尚未配置服务地址").font(.caption.monospaced())
                    Text("版本 \(QuotaAPI.setting("CFBundleShortVersionString")) · 构建 \(QuotaAPI.setting("CFBundleVersion"))")
                        .font(.caption).foregroundStyle(.secondary)
                }
                DisclosureGroup(QuotaAPI.readKey() == nil ? "设置只读密钥" : "更换只读密钥") {
                    SecureField("粘贴 64 位密钥", text: $key)
                    Button("保存密钥") {
                        saveFailed = !QuotaAPI.saveKey(key)
                        if !saveFailed {
                            key = ""
                            setupID += 1
                        }
                    }.disabled(key.isEmpty)
                    if saveFailed {
                        Text("请检查密钥、服务地址和 App Group 签名。").foregroundStyle(.red)
                    }
                }
                Text("长按主屏幕添加「订阅额度」中号小组件。小组件自动查询，上次更新为 Mac 采集时间。")
                    .font(.footnote).foregroundStyle(.secondary)
            }
            .navigationTitle("订阅额度")
            .task(id: "\(phase)-\(setupID)") {
                guard phase == .active else { return }
                var afterSetup = setupID > 0
                while !Task.isCancelled {
                    let latest = await QuotaAPI.query(afterSetup: afterSetup)
                    guard !Task.isCancelled else { return }
                    reading = latest
                    if afterSetup {
                        WidgetCenter.shared.reloadTimelines(ofKind: "LiveQuotaWidget")
                        afterSetup = false
                    }
                    try? await Task.sleep(for: .seconds(reading.nextQueryDelay))
                }
            }
        }
    }
}
