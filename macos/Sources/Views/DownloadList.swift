import SwiftUI

struct DownloadList: View {
    @ObservedObject var store: Store

    var body: some View {
        let jobs = store.downloads.filter { $0.stage != .completed }
        let batch = store.batchItems.filter { $0.stage != "completed" }
        let finished = store.downloads.filter { $0.stage == .completed }
        let saved = store.batchItems.filter { $0.stage == "completed" }
        SectionCard(title: "Downloads", systemImage: "arrow.down.circle") {
            if !jobs.isEmpty {
                Text("\(store.running.count) running · Limit \(store.limit) · \(jobs.filter { $0.stage == .queued }.count) queued")
                    .font(.callout).monospacedDigit().foregroundStyle(.secondary)
            }
            if jobs.isEmpty && batch.isEmpty {
                Text("No active downloads. Choose a book in Search to get started.").foregroundStyle(.secondary)
            }
            ForEach(jobs) { job in
                let changing = [.yielding, .pausing, .removing].contains(job.stage)
                TransferRow(title: job.edition.title, message: job.message, fraction: job.fraction,
                            active: job.stage == .running, failed: job.stage == .failed) {
                    switch job.stage {
                    case .queued, .running: Button("Pause") { store.pause(job.id) }
                    case .paused: Button("Resume") { store.resume(job.id) }
                    case .waiting: Button("Try anyway") { store.resume(job.id) }
                    case .failed: Button("Retry") { store.resume(job.id) }
                    default: EmptyView()
                    }
                    Button("Remove") { store.remove(job.id) }.disabled(changing)
                        .help("Stop this download and remove it from the queue. Saved books are kept.")
                }
            }
            if let report = store.batch, !batch.isEmpty {
                if !report.live {
                    Text("Last report · \(Date(timeIntervalSince1970: report.updated).formatted())")
                        .foregroundStyle(.secondary)
                }
                ForEach(batch, id: \.title) { item in
                    let action = store.batchActions[item.id ?? ""]
                    let paused = action == "pause" || (action == nil && item.stage == "paused")
                    let status = paused ? "Paused" : item.stage == "paused" && report.live ? "Resuming…" : item.status
                    TransferRow(title: item.title, message: status, fraction: item.fraction,
                                active: report.live && !paused, failed: false) {
                        if let id = item.id {
                            if report.live {
                                Button(paused ? "Resume" : "Pause") {
                                    store.controlBatch(id, paused ? "resume" : "pause")
                                }
                            }
                            Button("Remove") { store.controlBatch(id, "remove") }
                        }
                    }
                }
            }
        }
        if !finished.isEmpty || !saved.isEmpty {
            SectionCard(title: "Completed", systemImage: "checkmark.circle") {
                HStack {
                    Text("Clearing this list keeps your files in the library.").foregroundStyle(.secondary)
                    Spacer()
                    Button("Clear Completed") { store.clearCompleted() }
                }
                ForEach(finished.reversed()) { job in
                    completed(job.edition.title, job.message, job.path, job.warnings ?? [])
                }
                ForEach(saved, id: \.title) { item in
                    completed(item.title, item.status, item.path, [])
                }
            }
        }
    }

    @ViewBuilder private func completed(_ title: String, _ message: String, _ path: String?, _ warnings: [String]) -> some View {
        Divider()
        HStack {
            VStack(alignment: .leading, spacing: 5) {
                Text(title).font(.headline)
                Text(message).font(.callout).foregroundStyle(.secondary)
                ForEach(warnings, id: \.self) { Text($0).font(.callout).foregroundStyle(.orange) }
            }
            Spacer()
            if let path {
                Button("Inspect") { store.run("check", "Inspecting…", ["path": path]) }.disabled(store.foregroundBusy)
                Button("Reveal in Finder") { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)]) }
            }
        }
    }
}

private struct TransferRow<Controls: View>: View {
    let title: String
    let message: String
    let fraction: Double?
    let active: Bool
    let failed: Bool
    @ViewBuilder let controls: Controls

    var body: some View {
        Divider()
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text(title).font(.headline).lineLimit(2)
                Spacer()
                controls
            }
            Text(message).monospacedDigit().foregroundStyle(failed ? Color.orange : .secondary)
                .font(.callout).fixedSize(horizontal: false, vertical: true)
            if active || fraction != nil {
                ProgressView(value: fraction).progressViewStyle(.linear)
                    .accessibilityLabel("Progress for \(title)")
            }
        }.accessibilityElement(children: .contain).accessibilityLabel(title)
    }
}
