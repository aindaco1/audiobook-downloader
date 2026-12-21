#!/bin/bash
# Run after building the signed app. Does not publish to GitHub.
set -euo pipefail
cd "$(dirname "$0")/.."
out="${BUILD_DIR:-$PWD/dist}"
app="$out/Audiobook Downloader.app"
plist="$app/Contents/Info.plist"
value() { plutil -extract "$1" raw -o - "$plist"; }
version="$(value CFBundleShortVersionString)"
build="$(value CFBundleVersion)"
account="${SPARKLE_ACCOUNT:-$(value CFBundleIdentifier)}"
feed="$out/appcast.xml"
name="Audiobook-Downloader-$version.zip"
tools=macos/.build/artifacts/sparkle/Sparkle/bin
[[ "$("$tools/generate_keys" -p --account "$account")" == "$(value SUPublicEDKey)" ]] || {
    echo "Set SPARKLE_ACCOUNT to the existing Keychain account matching SUPublicEDKey." >&2
    exit 1
}
codesign --verify --strict --deep "$app"
# Ad hoc helper signatures pass structural checks but lose Keychain access.
engine="$app/Contents/Resources/BookEngine/BookEngine"
team=$(codesign -dv "$app" 2>&1 | sed -n 's/^TeamIdentifier=//p')
[[ "$team" =~ ^[A-Z0-9]{10}$ ]] || exit 1
codesign --verify --strict -R="identifier BookEngine and anchor apple generic and certificate leaf[subject.OU] = \"$team\"" "$engine"
if [[ -n "${NOTARY_PROFILE:-}" ]]; then
  args=(--keychain-profile "$NOTARY_PROFILE")
else
  args=(--key "${NOTARY_KEY:?}" --key-id "${NOTARY_ID:?}" --issuer "${NOTARY_ISSUER:?}")
fi
ditto --norsrc --noextattr -c -k --keepParent "$app" "$out/submit.zip"
xcrun notarytool submit "$out/submit.zip" "${args[@]}" --wait --output-format json > "$out/notary.json"
if [[ "$(plutil -extract status raw -o - "$out/notary.json")" != Accepted ]]; then
    xcrun notarytool log "$(plutil -extract id raw -o - "$out/notary.json")" "${args[@]}" "$out/notary-log.json"
    exit 1
fi
xcrun stapler staple "$app"
xcrun stapler validate "$app"
spctl --assess --type execute -vv "$app"
ditto --norsrc --noextattr -c -k --keepParent "$app" "$out/$name"
# Use Sparkle's own Keychain helper for this dedicated key. The export is
# private to this user, outside the build tree and removed on exit.
umask 077
temp="$(mktemp -d)"
trap 'rm -f "$temp/ed.key"; rmdir "$temp"' EXIT
"$tools/generate_keys" --account "$account" -x "$temp/ed.key"
sign() { "$tools/sign_update" --ed-key-file "$temp/ed.key" "$@"; }
signature=$(sign -p "$out/$name")
sign --verify "$out/$name" "$signature"
base="$(value SUFeedURL)"
cat > "$feed" <<XML
<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle">
<channel>
<title>Audiobook Downloader</title>
<item>
<title>Audiobook Downloader $version</title>
<pubDate>$(LC_ALL=C date -u '+%a, %d %b %Y %T +0000')</pubDate>
<sparkle:version>$build</sparkle:version>
<sparkle:shortVersionString>$version</sparkle:shortVersionString>
<sparkle:minimumSystemVersion>$(value LSMinimumSystemVersion)</sparkle:minimumSystemVersion>
<enclosure url="${base%/latest/download/appcast.xml}/download/v$version/$name" length="$(stat -f%z "$out/$name")" type="application/octet-stream" sparkle:edSignature="$signature"/>
</item>
</channel>
</rss>
XML
sign "$feed"
sign --verify "$feed"
(cd "$out" && shasum -a 256 "$name" appcast.xml > SHA256SUMS)
chmod 644 "$out/SHA256SUMS" "$feed"
