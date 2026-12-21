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
        default: return .blue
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
                if let hours = item.fiveHour {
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

private struct GrantRow: View {
    let grant: APIGrant?
    @Environment(\.colorScheme) private var scheme

    var body: some View {
        let accent = scheme == .dark ? Color(red: 0.31, green: 0.84, blue: 0.71)
                                    : Color(red: 0.05, green: 0.58, blue: 0.49)
        HStack(spacing: 7) {
            HStack(spacing: 4) {
                Image(systemName: "chevron.left.forwardslash.chevron.right")
                    .font(.system(size: 9)).foregroundStyle(accent.opacity(0.78))
                Text("API 赠额")
            }
            Text(grant.map { $0.left + " / " + $0.total } ?? "未读取")
            GeometryReader { geo in
                ZStack(alignment: .leading) {
                    Capsule().fill(.secondary.opacity(0.17))
                    Capsule().fill(accent.opacity(0.68)).frame(width: geo.size.width * CGFloat(grant?.fraction ?? 0))
                }
            }
            .frame(minWidth: 16, maxWidth: .infinity, minHeight: 2.5, maxHeight: 2.5)
            Text(grant?.expiry ?? "—")
        }
        .font(.system(size: 9.5)).foregroundStyle(.secondary).monospacedDigit().frame(height: 16)
        .accessibilityElement(children: .combine)
    }
}

struct Dashboard: View {
    let reading: Reading
    let date: Date

    var body: some View {
        VStack(spacing: 5) {
            HStack(spacing: 5) {
                Text("剩余额度").font(.system(size: 14, weight: .bold))
                Spacer(minLength: 2)
                Text(reading.status).font(.system(size: 11)).monospacedDigit().foregroundStyle(.secondary)
            }
            if reading.snapshot.items.isEmpty {
                Text(reading.error == nil ? "等待第一份额度快照" : "请检查网络和读取权限")
                    .font(.caption).foregroundStyle(.secondary).frame(maxHeight: .infinity)
            } else {
                HStack(spacing: 4) {
                    ForEach(reading.snapshot.ordered) { Dial(item: $0, date: date) }
                }
                Divider()
                GrantRow(grant: reading.snapshot.grant)
            }
        }
        .lineLimit(1).minimumScaleFactor(0.8)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}
