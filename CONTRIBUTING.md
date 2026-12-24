# Contributing

Start with the [project handoff](docs/codex-project-handoff.md) and [architecture](docs/architecture.md). For setup, run commands from the repository root on an Apple silicon Mac. The release targets macOS 15 or later.

## Local setup

Use Python 3.11, a full FFmpeg installation with FFprobe and an MP3 encoder for fixtures, and Swift 6 with a macOS 15 SDK or newer for the app. SwiftPM resolves Sparkle on the first build.

~~~sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
./m4b --help
swift build --package-path macos -c release
~~~

A Swift build alone lacks the bundled engine, media tools and app resources. To assemble a development app without launching it, run `./script/build_and_run.sh --build`. The default build creates its own Python environment in `dist`. Install CMake for the bundled speech worker. The first build downloads dependencies, the pinned media runtime, whisper.cpp and the multilingual base model. The build verifies the model checksum before packaging. Use a separate macOS account for full app experiments when a real library is present.

## Make a change

1. Reproduce the problem using a small fixture. Keep user data and temporary provider links out of commits.
2. Change the shared engine for selection, verification, metadata and storage rules. Keep presentation and queue scheduling in the clients. Keep existing settings, queue files and older engine responses readable.
3. Add a regression that covers failure as well as success. Run the [test suite](docs/testing.md) and `git diff --check`. Update the guide that owns the changed behavior.
4. Describe what changed, how you checked it and anything you could not reproduce. Identify live checks separately. Include a redacted example for interface changes.

Report sensitive issues [privately](SECURITY.md). Ordinary changes do not require a release. For a distribution task follow the [release runbook](docs/release-runbook.md).
