import Foundation

enum Engine {
    static let home = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("Audiobook Downloader", isDirectory: true)

    static func start(_ payload: [String: Any], update: @escaping @MainActor (Event) -> Void) throws -> Process {
        let resources = Bundle.main.resourceURL!
        let process = Process(), input = Pipe(), output = Pipe()
        process.executableURL = resources.appendingPathComponent("BookEngine/BookEngine")
        process.currentDirectoryURL = resources
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        process.environment = [
            "PATH": resources.appendingPathComponent("Media/bin").path + ":/usr/bin:/bin:/usr/sbin:/sbin",
            "HOME": NSHomeDirectory(), "M4B_HOME": home.path,
            "LANG": "en_US.UTF-8", "TMPDIR": NSTemporaryDirectory()
        ]
        let data = try JSONSerialization.data(withJSONObject: payload)
        try process.run()
        try send(data, to: input.fileHandleForWriting, session: payload["action"] as? String == "soulseek-session")
        observe(process, output: output.fileHandleForReading, update: update)
        return process
    }

    static func send(_ data: Data, to writer: FileHandle, session: Bool) throws {
        // Keep the session's existing pipe open for a route-change notification.
        // A helper can exit at any time, including just before a write.
        let keepOpen = session && fcntl(writer.fileDescriptor, F_SETNOSIGPIPE, 1) == 0
        try writer.write(contentsOf: data + Data([10]))
        if !keepOpen { writer.closeFile() }
    }

    static func routeChanged(_ session: Process) {
        guard session.isRunning, let pipe = session.standardInput as? Pipe,
              pipe.fileHandleForWriting.fileDescriptor >= 0 else { return }
        try? pipe.fileHandleForWriting.write(contentsOf: Data([10]))
    }

    static func observe(_ process: Process, output: FileHandle, update: @escaping @MainActor (Event) -> Void) {
        // Foundation's AsyncBytes reader serializes blocking pipe reads. Give
        // each helper its own read loop so a silent session can't delay siblings.
        DispatchQueue.global(qos: .utility).async {
            var result: Event?
            var line = Data()
            func receive() {
                guard let event = try? JSONDecoder().decode(Event.self, from: line) else { return }
                if event.progress != nil { DispatchQueue.main.async { update(event) } }
                else { result = event }
            }
            while true {
                let chunk = output.availableData
                if chunk.isEmpty { break }
                var start = chunk.startIndex
                while let end = chunk[start...].firstIndex(of: 10) {
                    line.append(chunk[start..<end])
                    receive()
                    line.removeAll(keepingCapacity: true)
                    start = chunk.index(after: end)
                }
                line.append(chunk[start...])
            }
            if !line.isEmpty { receive() }
            process.waitUntilExit()
            let final = result ?? Event(error: process.terminationStatus == 0
                ? "No response from the download engine." : "Operation interrupted. Please try again.")
            DispatchQueue.main.async { update(final) }
        }
    }
}
