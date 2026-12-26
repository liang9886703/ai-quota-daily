import SwiftUI

private struct Dial: View {
    let item: QuotaItem
    let date: Date

    var ink: Color {
        switch item.id {
        case "codex": return .indigo
        case "claude": return Color(red: 0.83, green: 0.42, blue: 0.25)
        case "grok": return .primary
        case "antigravity": return .teal
        default:
            guard let hex = item.color, let rgb = Int(hex.dropFirst(), radix: 16) else { return .blue }
            return Color(red: Double(rgb >> 16) / 255, green: Double(rgb >> 8 & 255) / 255,
                         blue: Double(rgb & 255) / 255)
        }
    }

    var palette: [Color] {
        switch item.id {
        case "antigravity": return [.red, .orange, .green, .blue, .indigo, .red]
        case "web": return [.blue, .cyan, .purple, .pink, .blue]
        case "codex": return [.blue, .indigo, .purple, .blue]
        default: return [ink, ink]
        }
    }

    var body: some View {
        VStack(spacing: 4) {
            ZStack {
                Circle().stroke(.secondary.opacity(0.16), lineWidth: 4)
                Circle().trim(from: 0, to: CGFloat((item.week ?? 0) / 100))
                    .stroke(AngularGradient(colors: palette, center: .center),
                            style: StrokeStyle(lineWidth: 4, lineCap: .round))
                    .rotationEffect(.degrees(-90))
                if let hours = item.fiveHour ?? item.current {
                    Circle().inset(by: 5).trim(from: 0, to: CGFloat(hours / 100))
                        .stroke(ink.opacity(0.46), lineWidth: 2.5)
                        .rotationEffect(.degrees(-90))
                }
            }
            .aspectRatio(1, contentMode: .fit)
            .overlay {
                Text(item.countdown(at: date))
                    .font(.system(size: 12, weight: .semibold, design: .rounded))
                    .monospacedDigit().minimumScaleFactor(0.7)
                    .padding(.horizontal, 9)
            }
            .padding(3)
            Text(item.title).font(.system(size: 11, weight: .semibold))
                .minimumScaleFactor(0.68).frame(height: 13)
            Text(item.resetAt.map { Reading.clock($0, format: "MM/dd HH:mm") } ?? "—")
                .font(.system(size: 10, design: .rounded)).monospacedDigit()
                .minimumScaleFactor(0.68).foregroundStyle(.secondary)
                .padding(.horizontal, 1.5).frame(height: 12)
        }
        .lineLimit(1).frame(maxWidth: .infinity)
        .accessibilityElement(children: .combine)
        .accessibilityValue(item.week.map { "周额度剩余 " + $0.formatted() + "%" } ?? "周额度未知")
    }
}

private struct BudgetRow: View {
    let costs: APICosts?
    let budget: String

    var body: some View {
        HStack(spacing: 4) {
            Text("API · UTC 月").foregroundStyle(.secondary)
            Text((costs.map { "已消费 " + $0.spent } ?? "消费暂无") + " / 月预算 " + budget)
            Spacer(minLength: 1)
            Text(costs?.difference ?? "—")
                .foregroundStyle(costs?.over == true ? Color.orange : Color.secondary)
        }
        .font(.system(size: 10)).monospacedDigit().minimumScaleFactor(0.7).frame(height: 16)
        .accessibilityElement(children: .combine)
    }
}

struct Dashboard: View {
    let reading: Reading
    let date: Date

    var compact = true

    var body: some View {
        VStack(spacing: 5) {
            HStack(spacing: 5) {
                Text("剩余额度").font(.system(size: 14, weight: .bold))
                Spacer(minLength: 2)
                Text(reading.status).font(.system(size: 11)).monospacedDigit().foregroundStyle(.secondary)
            }
            if reading.snapshot.items.isEmpty && reading.snapshot.costs == nil {
                Text(reading.error == nil ? "等待第一份额度快照" : "请检查网络和读取权限")
                    .font(.caption).foregroundStyle(.secondary).frame(maxHeight: .infinity)
            } else {
                let items = reading.snapshot.ordered
                if compact && items.count > 5 {
                    HStack(spacing: 4) {
                        ForEach(items.prefix(4)) { Dial(item: $0, date: date) }
                        Text("+\(items.count - 4)").font(.caption).frame(maxWidth: .infinity)
                    }
                } else if items.count > 5 {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(spacing: 4) {
                            ForEach(items) { Dial(item: $0, date: date).frame(width: 64) }
                        }
                    }
                } else {
                    HStack(spacing: 4) {
                        ForEach(items) { Dial(item: $0, date: date) }
                    }
                }
                Divider()
                BudgetRow(costs: reading.error == nil ? reading.snapshot.currentCosts(at: date) : nil,
                          budget: reading.snapshot.monthlyBudget)
            }
        }
        .lineLimit(1).minimumScaleFactor(0.8)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}
