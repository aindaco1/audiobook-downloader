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
        input.fileHandleForWriting.write(data)
        input.fileHandleForWriting.closeFile()
        Task.detached {
            var result: Event?
            do {
                for try await line in output.fileHandleForReading.bytes.lines {
                    guard let event = try? JSONDecoder().decode(Event.self, from: Data(line.utf8)) else { continue }
                    if event.progress != nil { await update(event) } else { result = event }
                }
            } catch { result = Event(error: error.localizedDescription) }
            process.waitUntilExit()
            await update(result ?? Event(error: process.terminationStatus == 0
                ? "No response from the download engine." : "Operation interrupted. Please try again."))
        }
        return process
    }
}
