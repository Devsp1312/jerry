# Jerry for iPhone

Native SwiftUI client (iOS 18+) for the Jerry Mac service. Three tabs:

- **Chat** – *Record* mode submits a receipt, order email or note; *Ask* mode asks questions over stored facts. The camera button runs on-device OCR (Vision) on a receipt photo and puts only the text in the box for you to edit; the image is never stored or sent.
- **Inbox** – answer or dismiss the follow-up questions the Mac asks, and confirm or skip proposed calendar events.
- **Search** – browse and search facts. Online it queries the Mac; offline it searches the local copy.

Settings holds the Mac address (defaults to the Tailscale HTTPS address) and the bearer token. The token is stored only in the iOS Keychain (this-device-only) and is never in source, UserDefaults or files.

## Calendar

Events are written with EventKit **write-only** access, and only when you tap *Add to Calendar* on a card. Nothing is added silently. After writing, the app reports the calendar event id to the Mac (`POST /v1/events/{id}/synced`). If that report fails the id is remembered locally and re-sent later, so a retry never creates a duplicate event.

## Offline copy

`FactCache` mirrors the last 180 days of facts into SQLite (system SQLite, FTS5 search) in Application Support, with complete file protection, excluded from backups. Phase 1 keeps it simple: the whole window is replaced on every sync (`GET /v1/sync`), not synced incrementally, and it is not encrypted beyond iOS file protection.

## Not in phase 1

No push notifications or proactive messages, no offline upload queue (a record submitted offline is not saved), no incremental sync or tombstones, no SQLCipher, no Face ID lock.

## Build

```sh
brew install xcodegen          # only if you change project.yml
cd ios/Jerry
xcodegen generate              # regenerates Jerry.xcodeproj (also committed)
open Jerry.xcodeproj
```

Run on a device with free personal signing (team set in `project.yml`; change `DEVELOPMENT_TEAM` for another account). Free provisioning profiles expire after 7 days; rebuild and re-install from Xcode to refresh.

Tests: `xcodebuild -project Jerry.xcodeproj -scheme Jerry -destination 'platform=iOS Simulator,name=iPhone 17' test`

The app needs the `/v1/events`, `/v1/events/{id}/synced|declined` and `/v1/sync` endpoints added in the same branch as this app.
