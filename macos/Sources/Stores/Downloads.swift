import Foundation

extension Store {
    // Persist transitions, not every progress tick. Restore unfinished jobs paused
    // so launching the app never starts a network transfer without a click.
    func restore() {
        guard let directory else { return }
        func read<T: Decodable>(_ file: String) -> T? {
            let url = directory.appendingPathComponent(file)
            guard let data = try? Data(contentsOf: url) else { return nil }
            return try? JSONDecoder().decode(T.self, from: data)
        }
        batchActions = read("batch-actions.json") ?? [:]
        guard let saved: [Download] = read("downloads.json") else { return }
        downloads = saved.compactMap { row in
            var item = row
            switch item.stage {
            case .removing: clean(item.id); return nil
            case .running, .pausing, .queued:
                item.stage = .paused
                item.message = "Paused"
            default: break
            }
            return item
        }
        persist()
    }

    private func persist(_ batchOnly: Bool = false) {
        guard let directory else { return }
        do {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                     attributes: [.posixPermissions: 0o700])
            let encoder = JSONEncoder()
            let data = try batchOnly ? encoder.encode(batchActions) : encoder.encode(downloads)
            let file = batchOnly ? "batch-actions.json" : "downloads.json"
            try data.write(to: directory.appendingPathComponent(file), options: .atomic)
        } catch { failure = "Could not save the download queue. " + error.localizedDescription }
    }

    private func clean(_ id: UUID) {
        guard let root = directory?.appendingPathComponent("Transfers"),
              (try? root.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink) == false else { return }
        // The app owns only this job's HTTP checkpoints. Never delete a library path.
        try? FileManager.default.removeItem(at: root.appendingPathComponent(id.uuidString))
    }

    func existing(_ book: Edition) -> Download? {
        downloads.first { $0.edition.title == book.title && $0.edition.author == book.author && $0.stage != .completed }
    }

    func enqueue(_ edition: Edition, ticket: String, force: Bool = false) {
        tab = .downloads
        info = nil
        guard existing(edition) == nil else { return }
        downloads.append(Download(edition: edition, ticket: ticket, force: force))
        persist()
        pump()
    }

    func pump() {
        guard !quitting, !transferring, current == nil,
              let i = downloads.firstIndex(where: { $0.stage == .queued }) else { return }
        downloads[i].stage = .running
        downloads[i].message = "Starting…"
        downloads[i].fraction = nil
        let item = downloads[i]
        current = item.id
        persist()
        run("get", item.message, ["job": item.id.uuidString, "force": item.force],
            edition: item.edition, ticket: item.ticket)
    }

    func pause(_ id: UUID) { interrupt(id, removing: false) }
    func remove(_ id: UUID) { interrupt(id, removing: true) }

    private func interrupt(_ id: UUID, removing: Bool) {
        guard let i = downloads.firstIndex(where: { $0.id == id }), downloads[i].stage != .completed else { return }
        if current == id {
            downloads[i].stage = removing ? .removing : .pausing
            downloads[i].message = removing ? "Removing…" : "Pausing…"
            stop(.transfer)
        } else if removing {
            if confirm?.job == id { confirm = nil }
            downloads.remove(at: i)
            clean(id)
        } else if downloads[i].stage == .queued {
            downloads[i].stage = .paused
            downloads[i].message = "Paused"
        }
        persist()
    }

    func resume(_ id: UUID) {
        guard let i = downloads.firstIndex(where: { $0.id == id }),
              [.paused, .failed, .waiting].contains(downloads[i].stage) else { return }
        if downloads[i].stage == .waiting { downloads[i].force = true }
        downloads[i].stage = .queued
        downloads[i].message = "Queued"
        persist()
        pump()
    }

    func finish(_ id: UUID, _ event: Event) {
        guard current == id, let i = downloads.firstIndex(where: { $0.id == id }) else { return }
        current = nil
        var item = downloads[i]
        defer { persist() }
        if item.stage == .removing {
            downloads.remove(at: i)
            clean(id)
            return
        } else if let path = event.path {
            item.stage = .completed
            let summary = event.message?.replacingOccurrences(of: " · " + item.edition.title, with: "")
            item.message = [summary, event.detail].compactMap { $0 }.joined(separator: " · ")
            if results?.ticket == item.ticket, let row = results?.books?.firstIndex(where: { $0.id == item.edition.id }) {
                results?.books?[row].route = "Saved"
            }
            item.path = path
            item.warnings = event.warnings
            item.fraction = 1
            clean(id)
        } else if item.stage == .pausing || quitting {
            item.stage = .paused
            item.message = "Paused"
        } else if let prompt = event.prompt {
            item.stage = .waiting
            item.message = prompt
            if tab == .downloads && confirm == nil {
                confirm = Confirmation(edition: item.edition, ticket: item.ticket, message: prompt, job: id)
            }
        } else {
            item.stage = .failed
            item.message = event.error ?? "The download did not finish."
        }
        downloads[i] = item
    }

    var batchItems: [Batch.Item] {
        (batch?.items ?? []).filter { batchActions[$0.id ?? ""] != "remove" }
    }

    func controlBatch(_ id: String, _ action: String) {
        batchActions[id] = action
        persist(true)
    }

    func clearCompleted() {
        downloads.removeAll { $0.stage == .completed }
        for item in batchItems where item.stage == "completed" {
            if let id = item.id { controlBatch(id, "remove") }
        }
        persist()
    }
}
