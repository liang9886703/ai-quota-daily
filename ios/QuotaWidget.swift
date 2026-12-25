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
            // Update countdowns locally between network queries.
            var entries = stride(from: 0.0, to: reading.nextQueryDelay, by: 300.0).map {
                Entry(date: now.addingTimeInterval($0), reading: reading)
            }
            // Hide an old month's spend locally even if the next fetch is delayed.
            if let end = APICosts.utc.dateInterval(of: .month, for: now)?.end,
               end <= now.addingTimeInterval(reading.nextQueryDelay),
               !entries.contains(where: { $0.date == end }) {
                entries.append(Entry(date: end, reading: reading))
                entries.sort { $0.date < $1.date }
            }
            completion(Timeline(entries: entries,
                                policy: .after(now.addingTimeInterval(reading.nextQueryDelay))))
        }
    }
}

@main
struct QuotaWidget: Widget {
    static let kind = "LiveQuotaWidget"

    var body: some WidgetConfiguration {
        StaticConfiguration(kind: Self.kind, provider: Provider()) { entry in
            Dashboard(reading: entry.reading, date: entry.date)
                .padding(.horizontal, 13).padding(.vertical, 10)
                .containerBackground(.background, for: .widget)
        }
        .contentMarginsDisabled()
        .configurationDisplayName("订阅额度")
        .description("自动查询剩余额度，显示上次更新时间和各项周额度重置时间。")
        .supportedFamilies([.systemMedium])
    }
}
