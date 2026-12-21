# macOS release runbook

Use for an authorized release. Start from the previous public version in Applications. Record the installed version, build number, current tag and intended commit. Check that the active library, queue and account are safe to preserve. Keep a rollback copy outside registered app locations. Avoid changing an installation during transfers.

## Prepare the source

1. Review `git status -sb`, the full diff, all untracked files intended for the release and [testing](testing.md). Verify a clean source checkout works without personal caches.
2. Update `CFBundleShortVersionString` and increment `CFBundleVersion` in [Info.plist](../script/Info.plist). Add the [changelog](../CHANGELOG.md) entry. Preserve the bundle ID, feed URL, Sparkle public key and minimum OS unless there is an explicit migration.
3. Use a Developer ID Application identity in `IDENTITY`, the existing matching private key in Keychain and either `NOTARY_PROFILE` or configured `NOTARY_KEY`, `NOTARY_ID` and `NOTARY_ISSUER`. `SPARKLE_ACCOUNT` selects the Keychain account if it differs from the bundle identifier. Never print secrets or commit configuration files.

## Build and validate

Set `BUILD_DIR` to a fresh absolute output directory. The default Python build creates a virtual environment there. If using `PYTHON`, it must point to a dedicated environment with requirements and PyInstaller installed.

~~~sh
export BUILD_DIR="$(mktemp -d)"
./script/build_and_run.sh --build
app="$BUILD_DIR/Audiobook Downloader.app"
.venv/bin/python script/verify_bundle.py "$app"
./script/release.sh
codesign --verify --deep --strict "$app"
xcrun stapler validate "$app"
spctl --assess --type execute -vv "$app"
(cd "$BUILD_DIR" && shasum -a 256 -c SHA256SUMS)
~~~

[engine.sh](../script/engine.sh) freezes BookEngine. [runtime.sh](../script/runtime.sh) prepares and signs the media runtime and helper. [bundle.sh](../script/bundle.sh) assembles Swift, Sparkle, the helper, icon and notices, then runs diagnostics. Check that the nested BookEngine signature uses the same team as the app. An ad hoc helper can lose access to the saved login.

[release.sh](../script/release.sh) checks the Sparkle key, submits the signed app, waits for acceptance, staples the ticket and verifies Gatekeeper. It builds the final ZIP, signs the ZIP and feed, verifies both signatures and generates checksums. Inspect `notary.json` for **Accepted**. If a check fails, stop publication and diagnose it. Never distribute `submit.zip`, signing material, saved listings or the build directory.

## Publish and verify

1. Extract the final ZIP with `ditto -xk` into a new directory. Repeat the signature, stapler, Gatekeeper and packaged-engine checks on the extracted app. Review contents for private state. Confirm the tag will point to the tested source.
2. Push the reviewed commit and annotated `vX.Y.Z` tag. Publish a stable [GitHub release](https://github.com/aindaco1/audiobook-downloader/releases) with the final `Audiobook-Downloader-X.Y.Z.zip`, `appcast.xml` and `SHA256SUMS` together. Use the corresponding changelog section for release notes. The build script leaves publishing to the maintainer.
3. Download the [public feed](https://github.com/aindaco1/audiobook-downloader/releases/latest/download/appcast.xml), its enclosure and the public checksums into a separate directory. Compare all three byte for byte with the local artifacts. Check the enclosure URL and size, marketing version, numeric build and minimum OS. Verify the downloaded checksums.
4. In the previous installed app use **Check for Updates…**. Confirm the advertised version, install through Sparkle and let it relaunch. Check Settings, the running executable path, the app and helper signatures, and the affected feature. Verify one active installation, intact preferences and preserved queue state. Clear out temporary registered copies.
5. Distinguish notarization, public availability, upgrade installation and live provider behavior in the report. A signed ZIP alone proves no upgrade.

## Recovery

If the upgrade fails, preserve state and collect the redacted installer error. Quit only when transfers are safe. Restore the known-good signed copy if necessary. A published fix needs a higher build number. Avoid changing a published asset under an existing version. Never reset the user's Keychain, library or entire Launch Services database to diagnose a single app.
