import SwiftUI
import WidgetKit

struct Entry: TimelineEntry {
    let date: Date
    let reading: Reading
}

struct Provider: TimelineProvider {
    func placeholder(in context: Context) -> Entry {
        Entry(date: .now, reading: Reading(snapshot: .empty, fetched: .now, error: nil))
    }

    func getSnapshot(in context: Context, completion: @escaping (Entry) -> Void) {
        completion(Entry(date: .now, reading: QuotaAPI.cached() ?? placeholder(in: context).reading))
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<Entry>) -> Void) {
        Task {
            let reading = await QuotaAPI.query()
            let now = Date()
            completion(Timeline(entries: [Entry(date: now, reading: reading)],
                                policy: .after(now.addingTimeInterval(reading.nextQueryDelay))))
        }
    }
}

@main
struct QuotaWidget: Widget {
    static let kind = "LiveQuotaWidget"

    var body: some WidgetConfiguration {
        StaticConfiguration(kind: Self.kind, provider: Provider()) { entry in
            Dashboard(reading: entry.reading)
                .padding(.horizontal, 13).padding(.vertical, 10)
                .containerBackground(.background, for: .widget)
        }
        .contentMarginsDisabled()
        .configurationDisplayName("订阅额度")
        .description("自动查询剩余额度，显示上次更新时间和各项周额度重置时间。")
        .supportedFamilies([.systemMedium])
    }
}
