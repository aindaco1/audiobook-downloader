import Foundation

extension Store {
    // Persist transitions and restore unfinished jobs paused. A scheduled Wishlist
    // check skips these jobs until the user resumes or removes them.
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
            case .running, .yielding, .pausing, .queued:
                item.stage = .paused
                item.retryAt = nil
                item.message = "Paused"
            default: break
            }
            return item
        }
        persist()
    }

    func refreshCompleted(_ event: Event, repairID: String? = nil) {
        guard let path = event.path, let facts = event.facts else { return }
        let rows = downloads.indices.filter {
            downloads[$0].stage == .completed && downloads[$0].path == (event.previousPath ?? path)
        }
        guard !rows.isEmpty else { return }
        for i in rows {
            if downloads[i].id.uuidString == repairID, downloads[i].pendingRepairSHA256 != nil,
               let bytes = event.verifiedBytes, bytes > 0 {
                downloads[i].verifiedBytes = bytes
                downloads[i].pendingRepairSHA256 = nil
                removeFulfilledWishes(event)
            }
            downloads[i].path = path
            downloads[i].facts = facts
            downloads[i].warnings = event.warnings
            downloads[i].message = event.detail ?? "Verified"
        }
        persist()
    }

    private func removeFulfilledWishes(_ event: Event) {
        if let removed = event.removedWishIDs, !removed.isEmpty {
            wishes.removeAll { removed.contains($0.id) }
        }
    }

    @discardableResult private func persist(_ batchOnly: Bool = false) -> Bool {
        guard let directory else { return true }
        do {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                     attributes: [.posixPermissions: 0o700])
            let encoder = JSONEncoder()
            let data = try batchOnly ? encoder.encode(batchActions) : encoder.encode(downloads)
            let file = batchOnly ? "batch-actions.json" : "downloads.json"
            try data.write(to: directory.appendingPathComponent(file), options: .atomic)
            return true
        } catch {
            failure = "Could not save the download queue. " + error.localizedDescription
            return false
        }
    }

    private func clean(_ id: UUID) {
        guard let root = directory?.appendingPathComponent("Transfers"),
              (try? root.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink) == false else { return }
        // The app owns only this job's checkpoints. Never delete a library path.
        try? FileManager.default.removeItem(at: root.appendingPathComponent(id.uuidString))
    }

    func existing(_ book: Edition) -> Download? {
        existing(title: book.title, author: book.author, workID: book.workID)
    }

    func existing(title: String, author: String, workID: String?) -> Download? {
        downloads.first {
            $0.stage != .completed && ((workID != nil && (workID == $0.edition.workID || workID == $0.wishID)) ||
                ($0.edition.title == title && (author.isEmpty || $0.edition.author == author)))
        }
    }

    @discardableResult
    func enqueue(_ edition: Edition, ticket: String, force: Bool = false, replacingBatch id: String? = nil,
                 wishID: String? = nil) -> Bool {
        if wishID == nil {
            tab = .downloads
            info = nil
        }
        guard existing(edition) == nil, id != nil || !inBatch(edition.title) else { return false }
        downloads.append(Download(edition: edition, ticket: ticket, force: force, wishID: wishID))
        // Keep the old worker in charge until the replacement is safely queued.
        guard persist() else {
            downloads.removeLast()
            return false
        }
        if let id, !controlBatch(id, "remove") {
            downloads.removeLast()
            persist()
            return false
        }
        pump()
        return true
    }

    func inBatch(_ title: String) -> Bool {
        batch?.live == true && batchItems.contains { $0.title == title && $0.stage != "completed" }
    }

    var networkRetryEnabled: Bool { enabled && options?.networkRetry != false }

    func networkChanged(_ change: NetworkChanges.Change = .changed) {
        guard !quitting, change != .initial || offline else { return }
        offline = change == .offline
        guard !offline else { return }
        if !endpoints.isEmpty || checkingNetwork { checkNetwork() }
        guard change == .changed else { return }
        wakeSoulseek()
        guard networkRetryEnabled else { return }
        networkGeneration += 1
        for i in downloads.indices where downloads[i].edition.source == "Soulseek" {
            let item = downloads[i]
            if item.retryAt != nil || (item.stage == .failed && item.networkStall == true) {
                downloads[i].stage = .queued
                downloads[i].retryAt = nil
                downloads[i].message = "Network changed · queued to retry"
                downloads[i].networkStall = nil
            } else if (item.provider ?? item.edition.source) == "Soulseek", stalled(item) {
                yieldTransfer(i, "Network changed · reconnecting…")
            }
        }
        persist()
        pump()
    }

    func pump() {
        guard !quitting, !pumping, maintenance == nil else { return }
        pumping = true
        defer { pumping = false }

        for i in downloads.indices {
            guard let date = downloads[i].retryAt else { continue }
            if !networkRetryEnabled {
                pause(downloads[i].id)
            } else if !offline && now() >= date {
                downloads[i].retryAt = nil
                downloads[i].message = "Queued"
            }
        }
        // Give every new book a turn before retrying stalled peers. If all jobs
        // are waiting, let them reach the engine's fallback instead of rotating.
        while running.count < limit {
            let queued = downloads.indices.filter { downloads[$0].ready }
            guard let i = queued.first(where: { !deferred.contains(downloads[$0].id) }) ?? queued.first else { return }
            downloads[i].stage = .running
            downloads[i].provider = nil
            downloads[i].message = "Starting…"
            downloads[i].fraction = nil
            let item = downloads[i]
            deferred.remove(item.id)
            persist()
            var args: [String: Any] = ["job": item.id.uuidString, "force": item.force]
            args["wishID"] = item.wishID
            args["mode"] = item.recovery?.rawValue
            run(item.recovery == nil ? "get" : "recover", item.message, args, edition: item.edition, ticket: item.ticket)
        }
        let fresh = downloads.filter { $0.ready && !deferred.contains($0.id) }.count
        let ending = downloads.filter { [.yielding, .pausing, .removing].contains($0.stage) }.count
        let occupied = running.count - ending
        guard fresh > 0, occupied >= limit else { return }
        let waiting = downloads.indices.filter { stalled(downloads[$0]) }
        for i in waiting.prefix(fresh + occupied - limit) {
            yieldTransfer(i, "Waiting for peers · giving the next book a turn…")
        }
    }

    func stalled(_ item: Download) -> Bool {
        item.stage == .running && activities[.transfer(item.id)]?.stalled == true
    }

    private func yieldTransfer(_ i: Int, _ message: String) {
        downloads[i].stage = .yielding
        downloads[i].message = message
        stop(.transfer(downloads[i].id))
    }

    func retry(_ id: UUID) {
        guard let i = downloads.firstIndex(where: { $0.id == id }) else { return }
        if downloads[i].retryAt != nil { return resume(id) }
        guard stalled(downloads[i]) else { return }
        // finish() requeues only after the old worker releases the partial.
        yieldTransfer(i, "Retrying…")
    }

    func pause(_ id: UUID) { interrupt(id, removing: false) }
    func remove(_ id: UUID) { interrupt(id, removing: true) }

    private func interrupt(_ id: UUID, removing: Bool) {
        guard let i = downloads.firstIndex(where: { $0.id == id }), downloads[i].stage != .completed else { return }
        deferred.remove(id)
        if activities[.transfer(id)] != nil {
            downloads[i].stage = removing ? .removing : .pausing
            downloads[i].message = removing ? "Removing…" : "Pausing…"
            stop(.transfer(id))
        } else if removing {
            if confirm?.job == id { confirm = nil }
            downloads.remove(at: i)
            clean(id)
        } else if downloads[i].stage == .queued || downloads[i].networkStall == true {
            downloads[i].stage = .paused
            downloads[i].retryAt = nil
            downloads[i].networkStall = nil
            downloads[i].message = "Paused"
        }
        persist()
    }

    func resume(_ id: UUID, recovery: Download.Recovery? = nil) {
        guard let i = downloads.firstIndex(where: { $0.id == id }),
              downloads[i].retryAt != nil || [.paused, .failed, .waiting].contains(downloads[i].stage) else { return }
        if let recovery, downloads[i].recovery != nil { downloads[i].recovery = recovery }
        if downloads[i].stage == .waiting { downloads[i].force = true }
        downloads[i].stage = .queued
        downloads[i].retryAt = nil
        downloads[i].networkStall = nil
        downloads[i].message = "Queued"
        persist()
        pump()
    }

    func finish(_ id: UUID, _ event: Event, changedNetwork: Bool = false) {
        guard let i = downloads.firstIndex(where: { $0.id == id }) else { return }
        var item = downloads[i]
        if event.retained == true && item.recovery == nil { item.recovery = .verify }
        defer { persist() }
        if item.stage == .removing {
            downloads.remove(at: i)
            clean(id)
            return
        } else if let path = event.path {
            item.stage = .completed
            item.recovery = nil
            removeFulfilledWishes(event)
            let summary = event.message?.replacingOccurrences(of: " · " + item.edition.title, with: "")
            item.message = [summary, event.detail].compactMap { $0 }.joined(separator: " · ")
            if results?.ticket == item.ticket, let row = results?.books?.firstIndex(where: { $0.id == item.edition.id }) {
                results?.books?[row].route = "Saved"
            }
            item.path = path
            item.verifiedBytes = event.verifiedBytes
            item.pendingRepairSHA256 = event.pendingRepairSHA256
            item.provider = event.provider ?? item.provider
            item.warnings = event.warnings
            item.facts = event.facts
            item.fraction = 1
            clean(id)
        } else if item.stage == .pausing || quitting {
            item.stage = .paused
            item.message = "Paused"
        } else if item.stage == .yielding {
            item.stage = .queued
            item.message = "Waiting for peers · will retry automatically"
            deferred.insert(id)
        } else if let prompt = event.prompt {
            item.stage = .waiting
            item.message = prompt
            if item.wishID == nil && tab == .downloads && confirm == nil {
                confirm = Confirmation(edition: item.edition, ticket: item.ticket, message: prompt, job: id)
            }
        } else {
            let stalled = event.networkStall == true && item.edition.source == "Soulseek"
            if stalled { item.provider = "Soulseek" }
            if changedNetwork && stalled && networkRetryEnabled {
                item.stage = .queued
                item.message = "Network changed · queued to retry"
            } else if stalled && networkRetryEnabled && item.wishID == nil {
                let date = now().addingTimeInterval(300)
                item.stage = .queued
                item.retryAt = date
                item.message = "Waiting for peer · next retry at \(date.formatted(date: .omitted, time: .standard))"
            } else {
                item.stage = .failed
                item.networkStall = stalled
                item.message = event.error ?? "The download did not finish."
            }
        }
        downloads[i] = item
    }

    var batchItems: [Batch.Item] {
        (batch?.items ?? []).filter { batchActions[$0.id ?? ""] != "remove" }
    }

    func canRetryBatch(_ item: Batch.Item) -> Bool {
        guard let id = item.id, item.stage == "running", batch?.live == true,
              batchActions[id] != "pause", batchActions[id] != "remove" else { return false }
        return TransferStatus(item.status, fraction: item.fraction, failed: false).retry != nil
    }

    func retryBatch(_ id: String) {
        guard let item = batchItems.first(where: { $0.id == id }), canRetryBatch(item) else { return }
        run("saved", "Checking saved edition…", ["release": id])
    }

    func retryBatch(_ id: String, selection: Event) {
        guard let item = batchItems.first(where: { $0.id == id }), canRetryBatch(item) else { return }
        guard let ticket = selection.ticket, let books = selection.books, books.count == 1,
              let book = books.first, ["P2P", "Resume"].contains(book.route), existing(book) == nil else {
            failure = "This edition is unavailable or already active. The original download was kept."
            return
        }
        enqueue(book, ticket: ticket, replacingBatch: id)
    }

    @discardableResult func controlBatch(_ id: String, _ action: String) -> Bool {
        let previous = batchActions[id]
        batchActions[id] = action
        if persist(true) { return true }
        batchActions[id] = previous
        return false
    }

    func clearCompleted() {
        downloads.removeAll { $0.stage == .completed }
        for item in batchItems where item.stage == "completed" {
            if let id = item.id { controlBatch(id, "remove") }
        }
        persist()
    }
}
