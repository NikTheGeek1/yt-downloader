# Releases and remote support

## Sending the first copy

Share [the Windows installer](https://github.com/NikTheGeek1/yt-downloader/releases/latest/download/YT-Downloader-Setup.exe). Only that one file is needed. It installs in `%LOCALAPPDATA%\Programs\YTDownloader` with Desktop and Start menu shortcuts. The installer does not require admin access. Windows may display an unknown publisher warning because the installer has no Authenticode certificate.

The original script's `Desktop\youtube-downloader\τραγούδια` folder is the default. **Ctrl+Shift+O** selects a different folder and saves it in `%APPDATA%\YT Downloader\settings.json`. Upgrades from 1.0.0–1.0.3 using the default library recover categorized MP3s from Music once. The `music-recovered` marker beside the settings file records completion. A failed recovery retries at startup.

## Shipping an update

Use a trusted Mac with Python 3.13, Tk, `makensis` (Homebrew), GitHub CLI with repository and workflow access, and the virtual environment described in the README. Keep the 32-byte Ed25519 seed at `~/.config/yt-downloader/updates.key` private, with a secure backup outside the project. Its public half is pinned in the installer. Losing the seed requires redistributing a new base installer. Never place the seed in a GitHub secret, workflow input or release asset.

1. Make changes, then increase `__version__` in `downloader/__init__.py` to a higher three-part number, for example `1.0.9`. Commit and push the changes to main.
2. Run the following in a clean checkout.

```sh
.venv/bin/python packaging/release.py --publish
```

This tests and signs the build locally, creates a draft, and invokes the package workflow. The runner must reproduce the exact signed ZIPs before uploading the installer and packages. A Windows runner verifies the setup checksum, installs the app, tests conversion, simulates a signed upgrade and rollback, opens the Desktop shortcut, and tests uninstall. After publication a second Windows test downloads and probes the public OTA package. It also installs v1.0.0 and verifies that the same shortcut launches the new version after an automatic update. Omit `--publish` to leave a tested draft for review. A failed pre-publication check leaves the draft unpublished.

The Windows job also moves generated music to a disposable FAT32 volume. It simulates the removable drive type and substitutes a VHD dismount for physical USB ejection. The UI test checks one-click transfers, inline selection between multiple drives, cancellation, ejection failure, retries and deferred updates. For older USB failures in Firebase, look for the `library` stage with `usb` or `eject` in the trace. A `DriveChanged` error means that the selected volume is no longer available at the same drive letter.

For a yt-dlp upgrade, change the pin in `requirements.txt`, then refresh the lock and the local environment before step 1.

```sh
source .venv/bin/activate
uv pip compile --python-platform x86_64-pc-windows-msvc --python-version 3.13 --only-binary=:all: --generate-hashes -o packaging/desktop.lock requirements.txt
uv pip install -r requirements-dev.txt
```

Keep the public repository URL, the initial release's archived encoder source, and the signing key stable. For changes to PyAV, update the matching source URLs, checksums and third-party notices in `packaging/`. Replacing a published version in place will not update existing clients. Publish a higher version for corrections.

## How updates work

The stable launcher starts the newest usable signed version. The app fetches [latest.json](https://github.com/NikTheGeek1/yt-downloader/releases/latest/download/latest.json) on startup, hourly, after five minutes on error or on request. The signed metadata binds the product, version, sizes and SHA-256 digests. The app downloads `app.zip` and reuses the installed runtime whenever the signed runtime digest matches. A runtime change also downloads `runtime.zip`.

After verification and a dependency probe, a directory rename makes the candidate available on next launch. From 1.0.2, a Greek dialog offers **Επανεκκίνηση τώρα** after the current song finishes. **Αργότερα** defers activation until the next launch. Press **F5** to check manually or reopen the prompt. Earlier versions still use their original update controls when receiving 1.0.2. Incomplete staging directories are cleared at next startup. The launcher retains the previous usable version and the installed base. It marks failed launches and falls back automatically. It never uses the song folder for updates. The original launcher itself stays in the base folder.

## Reading diagnostics

Use the Firebase console for the **yt-downloader-diagnostics** Realtime Database, under **events**. The project owner can also use the Google Cloud CLI with an authorized account. Run the following to print the 100 latest events or filter by the code displayed by pressing **F1**.

```sh
python3 firebase/admin.py
python3 firebase/admin.py --device 012345abcdef
```

Group reports by `device` and `session`. Match `version` to the release tag. The `time` and `received` fields are Unix milliseconds. Check `stage`, `reason`, `error`, numeric `code` and `trace` to locate the failure. For example, `convert` points to the encoder and `extract` to YouTube metadata or format handling. The original launcher reports its own version for launch failures. Local startup and update exceptions are logged in `desktop.log` in the installation directory. That file is never uploaded.

Reporting is on by default and disclosed in setup. It captures activity and failures, suppresses repeated errors in the same process, and queues up to 40 reports locally. Reports are retried while the program is open. The user can disable reporting and clear pending reports by pressing **F1**. A request already in flight can finish. Remote records remain until an administrator removes them.

The dedicated database accepts only schema-limited creates in time-based slots. At most one event is accepted per five-second slot across the installation base. Simultaneous reporters retry. A clock more than three minutes out of sync can block reporting. Public clients cannot read, change or remove records. Anyone can submit a valid report, so treat reports as untrusted hints. No Firebase admin key is shipped. To deploy a reviewed change to this database's rules, run `python3 firebase/admin.py --deploy-rules`. This replaces the dedicated instance's rules only.

## USB triage from 1.0.7

On the installed PC, press **F1** for the version, reporting setting and diagnostic ID. Open the app and insert the stick, even with no local music. Leave it online for about a minute for the initial reports. Keep transfers and repairs off the original drive until the music has been backed up.

Order reports by client `time`, then group by `device`, `session` and `metrics.mount`. Mount numbers reset at each app start. Receipt time may be much later. Missing data, including an incomplete sequence from closing the app or a full queue, does not prove a removal or successful transfer.

- `app/opened` and `download/saved` show launches and successful saves. USB events use stage `usb`. Monitoring is best effort while the app scans between jobs. Short disconnects between scans can be missed.
- `detected` means first observed, including devices already inserted. `slot_unavailable` can mean an empty reader or unreadable volume. A drive without a visible drive letter may produce no report.
- `volume` reports capacity and free space in MiB, cluster bytes, read-only and dirty flags. Filesystems 1–6 are FAT, FAT32, exFAT, NTFS, ReFS and RAW. 0 indicates other. A value of -1 indicates unavailable. Dirty status may require privileges or be unsupported. Never elevate or run repairs for these checks.
- `inventory` counts top-level entries and MP3s in the four numbered folders. The bounded scan samples up to 24 newest MPEG-1 Layer III headers, skipping tag payloads. Rates describe the first frame and may vary in VBR audio. Unknown headers do not establish corruption. Check `limited`, `read_errors`, `scan_error`, zero-length files and partial copies.
- `transfer_started`, `transfer_complete` and `transfer_failed` give batch size, verified bytes, copied and name-skipped counts. A missing drive letter at failure is a clue. `eject_started` counts attempts. `eject_confirmed` requires Windows to approve PnP removal and the drive letter to disappear. Other outcomes include a veto, a volume change, a timeout and an API failure.
- `no_longer_visible` can also mean safe removal through Windows. It is not evidence that someone unplugged a stick prematurely. `disk_history` summarizes up to 128 recent System disk events from seven days, scoped by disk number. Look for an increase in `surprise` ([event 157](https://learn.microsoft.com/en-us/troubleshoot/windows-server/backup-and-storage/troubleshoot-data-corruption-and-disk-errors)), `retries` (153) or `io_errors` (7, 11, 51). Compare the latest event milliseconds with transfer times. Windows reuses disk numbers. Repeated reports can include the same historical events. `history_ok=0` means the query failed. Unmapped events are excluded from matched counts.

## Local USB support from 1.0.8

**F2** opens a local panel and pauses normal app operations. For an incident, select the device and save a music backup to a separate internal drive. The tool reads MP3 and .part files in the root and the four managed folders. Each source file is streamed once, then the PC copy is re-read and verified with SHA-256. Unverified bytes keep an .incomplete suffix. Completed copies retain their original extension. No repair, deletion, automatic ejection or remote-control channel is part of F2.

The optional Firebase summaries use reasons `backup_started` or `check_started` and the corresponding `_complete`, `_partial`, `_cancelled` or `_failed` outcome. Compare `copied` and `verified_bytes` with `mp3 + partial` and `bytes`. File enumeration itself can fail. Always inspect `limited`, `read_errors`, `skipped`, `write_errors` and the local Greek report. The app skips individual unreadable files without retrying, stops for hardware failures, and detects volume replacement. It blocks transfers to a volume with observed read errors for this process.

- `corrupt` counts Windows errors 1392 and 1393. `bad_folder1` through `bad_folder4` count read errors by numbered folder. `scan_error` is a numeric code.
- `partial` counts all .part entries. `app_parts` counts names matching the .yt- prefix, which is a clue to origin. `part_audio` counts recognized MPEG-1 Layer III headers. `part_frames` counts locally backed-up .part files with continuous MP3 frames.
- `frame_ok` and `frame_issues` apply to nonempty .mp3 copies. Frame checks are structural and can flag unsupported tags or padding. They cannot establish completeness, successful decoding or stereo compatibility. Checks without backup only examine headers. Filenames, audio bytes, hashes and the local report stay on the PC.
