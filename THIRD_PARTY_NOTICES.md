# Third-party notices

Audiobook Downloader is distributed under the [GNU GPL](LICENSE). Dependencies retain their own licenses. Inspect `Contents/Resources/Licenses` inside a built app for the texts and versions packaged with that build.

| Component | Role | Source of record |
| --- | --- | --- |
| Python | Packaged engine runtime | [Python license](licenses/Python.txt) |
| Requests, Beautiful Soup, Mutagen, Pillow, keyring, aioslsk and Send2Trash | HTTP, listings, media, Keychain, Soulseek and recoverable cleanup | [Requirements](requirements.txt) and [notice generator](script/notices.py) |
| libtorrent | BitTorrent client | [License](licenses/libtorrent.txt) |
| FFmpeg and FFprobe | Media inspection, decode and encoding as separate programs | [Runtime source, checksum and recipe](licenses/Media.txt) and [runtime assembly](script/runtime.sh) |
| Podcast Visualizer | Pinned source of the arm64 media runtime | [Attribution](licenses/Podcast-Visualizer.txt) |
| Sparkle | macOS updates | [Swift package](macos/Package.swift) and `Licenses/Sparkle.txt` in the app |

The runtime's LGPL text is included under `Contents/Resources/Media`. [Additional license texts](licenses/) are copied by [bundle.sh](script/bundle.sh). Use a dedicated build environment so the generated notices reflect the intended dependencies. Review the packaged notices whenever dependencies change.

Provider catalogs, cover images and recordings are external content. Choose material you have permission to use.
