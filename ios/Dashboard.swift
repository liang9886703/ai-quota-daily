import SwiftUI

private struct Dial: View {
    let item: QuotaItem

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
                Text(item.week.map { $0.formatted(.number.precision(.fractionLength(0...1))) + "%" } ?? "—")
                    .font(.system(size: 13, weight: .semibold, design: .rounded))
                    .monospacedDigit().minimumScaleFactor(0.56).padding(.horizontal, item.fiveHour == nil ? 7 : 10)
            }
            .aspectRatio(1, contentMode: .fit).padding(3)
            Text(item.title).font(.system(size: 11, weight: .semibold))
                .minimumScaleFactor(0.68).frame(height: 13)
            Text(item.resetAt.map { Reading.clock($0, format: "MM/dd HH:mm") } ?? "—")
                .font(.system(size: 10, design: .rounded)).monospacedDigit()
                .minimumScaleFactor(0.68).foregroundStyle(.secondary)
                .padding(.horizontal, 1.5).frame(height: 12)
        }
        .lineLimit(1).frame(maxWidth: .infinity)
    }
}

struct Dashboard: View {
    let reading: Reading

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
                    ForEach(reading.snapshot.ordered) { Dial(item: $0) }
                }
                HStack {
                    Text("外圈 周额度  ·  内圈 5h")
                    Spacer()
                    if let left = reading.snapshot.items.first(where: { $0.id == "web" })?.current {
                        Text("Web 当前 \(left, specifier: "%.0f")%")
                    }
                }
                .font(.system(size: 10)).foregroundStyle(.secondary)
            }
        }
        .lineLimit(1).minimumScaleFactor(0.8)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}
