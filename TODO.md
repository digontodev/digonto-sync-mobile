# TODO – Digonto Sync for Android (for Digonto AI; Claude debugs later)

Goal: Digonto Sync becomes ONE public repo (`digontodev/digonto-sync`):
- hub installers for Linux (sh), Windows (PowerShell/cmd) and Mac (Terminal), with a web panel on :8090;
- apps for Linux, Windows, Mac and Android (iOS maybe later).
Engine: Syncthing (MPL-2.0, bundled; keep its license and credit it). Sync over LAN; from outside via Digonto VPN, or Syncthing relays as an opt-in.
This repo is the Android part; it moves into `digonto-sync/android/` once it works.

## Step 1 – make the APK build (in order)
- [ ] Fix the compile errors from GitHub Actions run 50684845802:
  - `EngineStarter` is missing (MainActivity.kt:73, SetupActivity.kt:42) → create it (see the next item);
  - MainActivity.kt:41 is missing the `context` argument;
  - MainActivity.kt lines 117–125 have broken syntax (`id.`, `when` with no else) → rewrite that part;
  - SyncEngine.kt:112: "None of the following candidates is applicable" → fix the call types.
- [ ] Bundle the engine: in `.github/workflows/build-apk.yml`, before the build, download the official Syncthing `syncthing-linux-arm64-v<latest>.tar.gz` from github.com/syncthing/syncthing/releases, check its sha256, and copy the `syncthing` binary to `app/src/main/jniLibs/arm64-v8a/libsyncthing.so`. In `app/build.gradle.kts`, set `packaging { jniLibs { useLegacyPackaging = true } }` and use ndk abiFilters arm64-v8a.
- [ ] `EngineStarter` + `SyncService` (a foreground service with a notification):
  - start `applicationInfo.nativeLibraryDir + "/libsyncthing.so" serve --no-browser --no-restart --home=<filesDir>/st`;
  - set the environment: `STGUIADDRESS=127.0.0.1:8384`, `STGUIAPIKEY=SyncEngine.apiKey(ctx, true)`, `STNODEFAULTFOLDER=1`, `STNOUPGRADE=1`;
  - restart it when it stops; stop it on Pause.
- [ ] Keep the join flow in SyncEngine as it is:
  - CA from `http://<server>/digonto-ca.crt`;
  - then `https://<server>:8090/get/client.sh` checked with that CA;
  - add the server device and the folder `digonto-sync` → `/storage/emulated/0/DigontoSync` (ask for the All-files permission);
  - private mode: global discovery off, relays off, NAT off.
- [ ] App screen: status (connected / syncing / paused, server name, last sync), a **Pause/Resume** button (pauses the folder via the REST API and stops the service), **Rescan**, a list of the **15 most recent files** synced (SyncEngine.recent), and an "Open hub panel" button.
- [ ] Push and watch Actions until "Build APK" is green. The APK is under Artifacts.

## Test
Razaur's phone (Galaxy A21s), home server 192.168.2.100 (LAN) or 10.8.0.10 (VPN). Approve the new device in the hub panel at https://<server>:8090, then check that a file syncs both ways.

## Later
- Step 2: a standalone hub (taken out of the home-server script): Syncthing + panel + CA + client.sh, with installers for Linux, Windows and Mac and an admin setup on first run.
- Step 3: move everything into `digonto-sync` (hub/, desktop/, android/, shared/), one release workflow, then archive this repo.
- Step 4: public docs and website.
