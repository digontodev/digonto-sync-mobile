# Moved

The Digonto Sync Android app now lives in **[digontodev/digonto-sync](https://github.com/digontodev/digonto-sync)** (folder `android/`). The APK is part of every Digonto Sync release.

This repo is no longer used.

# Digonto Sync (Android)

Android companion for [Digonto Sync](https://github.com/digontodev/digonto-sync) — the desktop sync engine (Python, `synckit`).
This app mirrors the desktop sync behavior so a Digonto account syncs to Android devices too.

## Status

Early skeleton (v0.1.0). The Kotlin sync engine (`SyncEngine.kt`) mirrors the protocol of the desktop
`synckit/core.py`: same REST endpoints, same auth flow, same device registration.

## Build

- **GitHub Actions**: push to `main` and the `Build APK` workflow produces a debug APK you can
  download from the run's Artifacts.
- **Android Studio**: open this folder, let Gradle sync, run on a device/emulator.

## Layout

| Path | What |
|---|---|
| `app/src/main/java/dev/digonto/sync/SyncEngine.kt` | Sync protocol client (mirrors `synckit/core.py`) |
| `app/src/main/java/dev/digonto/sync/SyncService.kt` | Foreground service that runs sync on a schedule |
| `app/src/main/java/dev/digonto/sync/MainActivity.kt` | Status screen + recent changes list |
| `app/src/main/java/dev/digonto/sync/SetupActivity.kt` | First-run: server URL + sign-in |

## Notes

- minSdk 26 (Android 8.0), targetSdk 34, no third-party dependencies — plain OkHttp-free
  `HttpURLConnection` so the build has zero network surprises.
- Credentials are stored in the app's private storage; the server URL is configurable on first run.
