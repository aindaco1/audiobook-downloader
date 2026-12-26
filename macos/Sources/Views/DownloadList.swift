import SwiftUI

struct DownloadList: View {
    @ObservedObject var store: Store
    @State private var removing: Download?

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
                let retry = job.stage == .failed && job.networkStall == true && store.networkRetryEnabled
                TransferRow(title: job.edition.title, source: job.sourceLabel,
                            message: job.message + (retry ? "\nWill retry when the network changes." : ""), fraction: job.fraction,
                            active: job.stage == .running, failed: job.stage == .failed) {
                    switch job.stage {
                    case .queued, .running:
                        if job.retryAt != nil || store.stalled(job) {
                            Button("Retry Now") { store.retry(job.id) }
                        }
                        Button("Pause") { store.pause(job.id) }
                    case .waiting: Button("Try anyway") { store.resume(job.id) }
                    case .paused, .failed:
                        if retry { Button("Pause") { store.pause(job.id) } }
                        if job.recovery != nil {
                            Button("Verify Again") { store.resume(job.id, recovery: .verify) }
                                .help("Check the retained audio and save it if it passes. No download.")
                            Button("Repair & Verify") { store.resume(job.id, recovery: .repair) }
                                .help("Try to restore the index, verify the audio and run normal book repairs.")
                        } else {
                            Button(job.stage == .paused ? "Resume" : "Retry") { store.resume(job.id) }
                        }
                    default: EmptyView()
                    }
                    Button("Remove") {
                        if job.recovery != nil { removing = job } else { store.remove(job.id) }
                    }.disabled(changing)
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
                    TransferRow(title: item.title, source: item.sourceLabel, message: status, fraction: item.fraction,
                                active: report.live && !paused, failed: false) {
                        if let id = item.id {
                            if report.live {
                                if store.canRetryBatch(item) {
                                    Button("Retry Now") { store.retryBatch(id) }
                                        .disabled(store.foregroundBusy)
                                        .help("Continue this edition in the app using its saved partial.")
                                }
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
        .alert("Remove the retained file?", isPresented: Binding(get: { removing != nil },
               set: { if !$0 { removing = nil } }), presenting: removing) { job in
            Button("Remove", role: .destructive) { store.remove(job.id) }
            Button("Cancel", role: .cancel) {}
        } message: { job in
            Text("This deletes the local copy of \(job.edition.title) that failed verification. Saved books are kept.")
        }
        if !finished.isEmpty || !saved.isEmpty {
            SectionCard(title: "Completed", systemImage: "checkmark.circle") {
                HStack {
                    Text("Clearing this list keeps your files in the library.").foregroundStyle(.secondary)
                    Spacer()
                    Button("Clear Completed") { store.clearCompleted() }
                }
                ForEach(finished.reversed()) { job in
                    completed(job.completedTitle, job.sourceLabel, job.message, job.path, job.warnings ?? [], job.facts,
                              repairID: job.pendingRepairSHA256 == nil ? nil : job.id)
                }
                ForEach(saved, id: \.title) { item in
                    completed(item.title, item.sourceLabel, item.status, item.path, [])
                }
            }
        }
    }

    @ViewBuilder private func completed(_ title: String, _ source: String, _ message: String, _ path: String?,
                                        _ warnings: [String], _ facts: [String: String]? = nil, repairID: UUID? = nil) -> some View {
        Divider()
        HStack {
            VStack(alignment: .leading, spacing: 5) {
                TransferTitle(title: title, source: source)
                BookFacts(facts: facts, fallback: message)
                Notices(values: warnings)
            }
            Spacer()
            if let path {
                if !warnings.isEmpty || repairID != nil {
                    Button("Retry Repair") {
                        var args = ["path": path]
                        args["repairID"] = repairID?.uuidString
                        store.run("repair", "Repairing…", args)
                    }.disabled(store.foregroundBusy || store.transferring)
                }
                Button("Inspect") { store.run("check", "Inspecting…", ["path": path]) }.disabled(store.foregroundBusy)
                Button("Reveal in Finder") { NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)]) }
            }
        }
    }
}

private struct TransferTitle: View {
    let title, source: String

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 10) {
                Text(title).font(.headline).fixedSize()
                label.fixedSize()
            }
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(.headline).lineLimit(2)
                label
            }
        }
    }

    private var label: some View {
        Text(source).font(.system(.caption, design: .monospaced)).foregroundStyle(Color.highlight)
    }
}

private struct TransferRow<Controls: View>: View {
    let title: String
    let source: String
    let message: String
    let fraction: Double?
    let active: Bool
    let failed: Bool
    @ViewBuilder let controls: Controls
    @State private var showDetails = false

    var body: some View {
        Divider()
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                TransferTitle(title: title, source: source)
                Spacer()
                controls
            }
            let status = TransferStatus(message, fraction: fraction, failed: failed)
            HStack(spacing: 12) {
                if status.waiting && fraction == 1 {
                    Text("Unverified").foregroundStyle(.orange)
                } else if let fraction, !message.contains("% of ") {
                    Text(fraction, format: .percent.precision(.fractionLength(1)))
                        .fontWeight(.medium).foregroundStyle(.primary)
                }
                if status.waiting {
                    Label(status.headline, systemImage: "person.2.slash").foregroundStyle(.orange)
                } else {
                    Text(status.headline).foregroundStyle(failed ? Color.orange : .secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer(minLength: 2)
                if let retry = status.retry {
                    Label("Retry in \(retry)", systemImage: "clock.arrow.circlepath")
                        .foregroundStyle(.secondary).fixedSize()
                }
                if !status.details.isEmpty {
                    Button { showDetails.toggle() } label: { Image(systemName: "info.circle").font(.body) }
                        .buttonStyle(.plain).foregroundStyle(Color.highlight)
                        .accessibilityLabel("Source checks for \(title)").help("Show alternate source checks")
                        .popover(isPresented: $showDetails) {
                            VStack(alignment: .leading, spacing: 10) {
                                Text("Alternate sources").font(.headline)
                                Divider()
                                ForEach(status.details.indices, id: \.self) { i in Text(status.details[i]) }
                            }.padding(16).frame(width: 280)
                        }
                }
            }.monospacedDigit().font(.callout)
            if active || fraction != nil {
                ProgressView(value: fraction).progressViewStyle(.linear)
                    .accessibilityLabel("Progress for \(title)")
            }
        }.accessibilityElement(children: .contain).accessibilityLabel(title)
    }
}
