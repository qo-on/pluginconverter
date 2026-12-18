# pluginconverter for FL Studio

**English** · [Русский](README.ru.md) · [Website](https://qo-on.github.io/pluginconverter/)

pluginconverter repairs plugin version and path conflicts in FL Studio projects and ports instances whose saved format or version is not installed to an installed format of the same plugin, retaining saved settings where the transfer can be verified. It writes a new copy and leaves the original project unchanged.

[Download for Windows x64](https://github.com/qo-on/pluginconverter/releases/download/v1.0.0/pluginconverter-1.0.0-windows-x64.zip) · [Download for macOS arm64](https://github.com/qo-on/pluginconverter/releases/download/v1.0.0/pluginconverter-1.0.0-macos-arm64.zip) · [Latest release](https://github.com/qo-on/pluginconverter/releases/latest)

## What it actually does

| Job | What happens |
| --- | --- |
| Repair version and path conflicts | Matches the saved plugin identity to an installed copy and updates the path. A common case is Waves: the project points at WaveShell 17.1, the PC has 17.9, and the stable VST3 class ID identifies the installed product. Matching VST3, VST2 and CLAP paths are repaired the same way, and AU components are matched by component identity. The plugin format stays the same and its saved state is not rewritten; only the path changes. A version repair is a relink to an installed copy with the same class ID; the saved version is only a hint. A changed class ID stays manual. |
| Port to an installed format or version | Converts CLAP to VST3, AU to VST3, VST3 to CLAP, and on macOS arm64 VST3 to AU when the AU probe round-trip succeeds. A transfer is written only when the installed target returns the saved state (installed-plugin readback) or an offline preset adapter reproduces it; the opt-in Auto-Tune Pro embedding writes the AU session data without readback. |
| Preserve the project in a new copy | Writes one new copy beside the source, marked ` - VST3`, ` - CLAP` or ` - AU` for a single target format, ` - converted` for mixed targets, ` - relinked` for path-only changes and ` - replacements` for manual templates. Companion audio, untouched plugin records and the original file stay as they were. No copy is created when nothing can be changed. |
| Review, export and replace manually | The desktop window and CLI list changes for review. Supported VST3 presets can be exported. A manual replacement uses the settings from the chosen donor file, not the original preset. |

## Direction and platforms

| Direction | Windows x64 | macOS arm64 |
| --- | --- | --- |
| CLAP → VST3 | Verified | Implemented, native arm64 round-trip test in the macOS CI test job, verification pending |
| AU → VST3 | Verified | Implemented, native arm64 round-trip test in the macOS CI test job, verification pending |
| VST3 → CLAP | Verified | Implemented, native arm64 round-trip test in the macOS CI test job, verification pending |
| VST3 → AU | Not offered | Conditional: macOS arm64 only, offered only when the AU probe state round-trip succeeds at runtime (fail closed) |
| VST3 → VST2 | Not offered | Not offered |
| CLAP ↔ AU, AUv3, AAX, LV2 | Not offered | Not offered |

- **Windows x64:** the packaged `pluginconverter.exe` desktop app, silent drag and drop, installed-plugin readback, path repair and preset export. VST3 → AU is not offered on Windows.
- **macOS arm64:** the packaged `pluginconverter.app` (Apple Silicon, macOS 11 or later) with the same review window, drag and drop, installed-plugin readback and same-format repair. VST3 → AU is conditional there, as described above.
- **Portable CLI:** `pluginconverter.pyz` and the source run on both platforms with Python 3.10 or newer.
- **Projects saved on macOS** can be repaired on Windows: old macOS plugin paths are matched to local installed copies by class identity.

macOS probe conversions (VST3, CLAP and AU) have native arm64 round-trip tests in the macOS CI test job (tests/test_macos_native.py: compiled CLAP fixture and, when the runner registers one, a built-in CoreAudio Audio Unit); the CLAP fixture round-trip and the packaging checks pass in CI, but the GitHub runners expose no system Audio Unit, so the AU check skips there. Real plugin verification stays pending on the target machine.

## Windows quick start

Extract the full Windows x64 ZIP and keep `_internal` beside `pluginconverter.exe`.

Drop one or more `.flp`, `.fst` or `.zip` project files onto the EXE. The packaged EXE is built with a hidden console and shows no console window, prompts or dialogs. It scans installed plugins for each project, converts instances it can verify, and repairs verified plugin paths in the same copy. A new copy is written beside the source whenever any relink or conversion applies, including path-only repairs. The mark is ` - VST3`, ` - CLAP` or ` - AU` for a single target format, ` - converted` for mixed targets, ` - relinked` for path-only changes and ` - replacements` for manual templates. When nothing can be changed, no copy is created. Originals stay unchanged.

Progress, missing counts and errors go to `%LOCALAPPDATA%\pluginconverter\drop.log`. The log is written only by the packaged EXE on a project drop. Readback workers run without a window and on a private isolated desktop; a check that times out after 20 seconds is skipped and the instance stays unchanged.

Double-click `pluginconverter.exe` to open the review window. Every plugin instance appears with a checkmark and an action such as `Convert to VST3 + readback test`, `Convert to VST3 (offline preset adapter)`, `Repair path`, `Already linked` or `Needs readback`. Tick conversions and path repairs, inspect the saved and installed versions, operation, verification and installed formats in the lower panel, then press **Convert and save copy**. The button reads `Repair paths and save copy` when the list has only path-repair rows, and `Save copy` otherwise. Click a checkmark or select a row and press Space to toggle it. Check all and Check none are next to the list. The text menu is available with `pluginconverter.exe --menu`, and `pluginconverter.exe --gui "project.zip"` opens a project directly.

The checkbox `Run installed plugins to verify saved settings (trusted projects only)` is on by default. Readback and probe conversions run installed plugins with your account's permissions. **Only use projects and plugin installations you trust.** Unticking the checkbox skips probe conversions but keeps path repairs and offline adapters; this is not a save-blocking error. A failed check leaves the instance unchanged.

Text menu actions:

1. **Convert compatible instances to installed formats and repair plugin paths.** Convert compatible instances and fix verified paths in one new copy.
2. **Review plugin matches without saving.** Preview the scan and matches without launching plugins or changing files.
3. **Repair paths without changing formats.** Run the separate path repair operation.
4. **Export saved VST3 presets.** Export supported VST3 states separately.
5. **Choose conversions and replacements manually.** Review options and choose individual actions.

Press Enter at the path prompt to reuse the previous project, or `0` at the menu to exit.

## macOS quick start

Download `pluginconverter-1.0.0-macos-arm64.zip`, unzip it and move `pluginconverter.app` to Applications. The app is Apple Silicon (arm64) only and requires macOS 11 or later. It is ad-hoc signed and not notarized. On first launch, right-click the app and choose Open, or allow it in System Settings > Privacy & Security > Open Anyway.

Drop one or more `.flp`, `.fst` or `.zip` files onto the app icon. The app scans, converts and repairs silently, writes the new copy beside the source with the suffixes listed above, and quits without opening a window. Progress, missing counts and errors go to `~/Library/Logs/pluginconverter/drop.log`. Originals stay unchanged, and no copy is created when nothing can be changed.

Launch the app normally to open the review window, tick the changes you want and press **Convert and save copy**. The same checkbox, row labels and lower-panel details apply; unticking the checkbox skips probe conversions but keeps path repairs and offline adapters. A drop that arrives while the review window is empty and untouched closes the empty window and continues silently. A drop while a project is open runs silently in the background and updates the status line without replacing the open project's ticks.

macOS cannot isolate a plugin's own dialogs during silent readback, so a plugin may show its own window. A failed check, a timeout or a missing plugin binary leaves the instance unchanged. Use only trusted projects and installations. VST3 → AU is offered on macOS arm64 only when the AU probe state round-trip succeeds at runtime (fail closed); macOS probe conversions have native arm64 round-trip tests in the macOS CI test job and their verification is pending.

## Verified porting rules and auto policy

A transfer is written only when the installed target returns the saved state through installed-plugin readback, or an offline preset adapter reproduces it. The opt-in `--embed-autotune` embedding writes the Auto-Tune Pro AU session data into the VST3 copy without readback. State readback is not an audio-equivalence test. Check sound, automation and routing in FL Studio.

The automatic mode (`auto`) is the default for drops and for `plan`/`convert` without `--to-format`:

1. Same-format exact identity is tried first, counting only targets that are actually installed: an existing local binary, a valid local path and a matching role. One such copy means relink to it (or the instance is already linked). Two or more copies are ambiguous and the instance is skipped. A same-format copy with a different class identity is never an automatic target.
2. Otherwise the converter collects installed other-format copies of the same plugin that have a supported direction, a local binary and a verified identity. Exactly one verified candidate in total means convert, using installed-plugin readback or an offline preset adapter. Zero candidates leave the instance blocked. Two or more candidates are skipped as ambiguous (`Multiple installed CLAP candidates.` when they share one format; for example `Multiple installed formats: AU, CLAP` across formats), and no format preference is applied.
3. `--to-format` allows an explicit choice, and the review window shows the automatic proposal for each instance and lets you tick or untick it. An explicit target that differs from the source format overrides same-format-first.
4. Version hints, such as the Waves XML PluginVersion or the path basename compared with the catalog, are informational only.

There is no fixed list of plugin brands. The converter identifies a VST3 by its class ID from FL Studio's `Installed` database or VST3 `moduleinfo.json` metadata. The binary must exist locally, the class identity, product and plugin role must agree, and there must be one unambiguous candidate. A similar display name alone is not enough. Built-in offline adapters cover the Saturn 2 and Pro-Q 4 CLAP layouts; the optional Auto-Tune Pro embedding is a separate AU state adapter that writes without readback. These adapters are shortcuts for those layouts, not the limit of support.

For a generic transfer, the converter checks the saved state layout and compares the state returned by the installed target. Embedded VST3 presets must match the destination class and reproduce both component and controller data. Raw processor states, JUCE AU states, VST3 component or controller sections used for VST3 → CLAP, and the JUCE state payload for VST3 → AU are accepted only when the exact check passes. If the plugin cannot be identified or does not reproduce the saved settings, the instance stays unchanged. Format-specific state and plugin versions can still differ, and automation mappings and playback in FL Studio should be checked manually.

Waves is handled by the same class-ID matching. A project can save an older WaveShell path than the installed one, for example `WaveShell1-VST3 17.1.vst3` saved and `WaveShell1-VST3 17.9_x64.vst3` installed. Every installed Waves product in the project can be relinked to the installed shell, including when the FL Studio database does not list the product but the installed product bundle is present on disk; on Windows the converter also checks the installed product bundles under `Program Files`. A product missing from that shell stays unchanged, and the report names the installed shell and the products it contains. Only the WaveShell path changes; the class ID and saved settings stay as they were.

## Still missing plugins

A plugin is `missing` when there is no installed copy of it in any supported format. A plugin that is installed but left unchanged is a separate group and does not trigger the warning.

After saving in the opened review window, the window shows the warning `Some plugins are still missing` only when a missing group exists. The warning lists `Still missing outright (not installed in any format)` for missing plugins and `Installed but left unchanged (not missing)` for the installed ones, with this footer:

> The copy keeps these plugins as they were. Install the missing plugins, then run the converter again on the original project. Check sound, automation and routing in FL Studio.

If no plugin is missing, the window shows `New copy saved`. Silent drop never opens a dialog; when plugins are missing it writes `Missing plugins: N` lines to the log. The `plan` report carries the same information in its `missing` list, `missing_count`, and per-job `missing` and `installed_formats` fields.

## Storage and logs

The converter writes the new project copy beside the source and never modifies the original. Logs are written to `%LOCALAPPDATA%\pluginconverter\drop.log` on Windows (packaged EXE on a project drop only) and to `~/Library/Logs/pluginconverter/drop.log` on macOS. Each log entry has a timestamped block with progress, missing counts, errors and an `OK` or `FAILED` result.

Scanning, project analysis and conversion run locally. Plugin inventories and reports can contain local paths and installed software details. Do not share them without reviewing and redacting those details. Keep projects, plugin binaries, presets and audio out of public issue reports.

## Command line

The examples below use the source edition. For the portable download, replace `pluginconverter.py` with `pluginconverter.pyz`. Both use Python 3.10 or newer and its standard library. Run `python pluginconverter.pyz --help` for options.

```sh
python pluginconverter.py plan "My Song.zip" -o plan.json
python pluginconverter.py convert "My Song.zip" -o "My Song - converted.zip"
python pluginconverter.py convert "My Song.flp" --try-installed --to-format clap -o "My Song - CLAP.flp"
```

`convert` and `plan` accept `--to-format auto|vst3|clap` with the default `auto`, case-insensitive. On macOS arm64 the choices also include `au`. An invalid value exits with status 2 and the message `Invalid --to-format value: {value}. Choose auto, vst3 or clap.` (the message lists `au` on macOS arm64). The desktop window and drag-and-drop use the same verified changes as the `convert` command. Its `--targets` option accepts a local JSON catalog for operations that do not run installed plugins. Installed readback checks require a fresh local scan. `convert --embed-autotune` experimentally embeds Auto-Tune Pro AU session data in the VST3 copy without readback; older VST3 versions may ignore newer settings. If no eligible instance changes, no output file is written.

The `plan` report is version 2. It includes `plan_version: 2`, `tool_version`, `readback_available`, a `missing` list with `missing_count`, and per-job fields for `action`, `target_format`, `target_identity`, `operation`, `verification`, `requires_readback`, `missing`, `installed_formats`, `installed_candidates` and the version hints `saved_version_hint`, `installed_version`, `version_diff` and `version_source`.

## Manual relinking and preset export

These operations remain separate from automatic conversion. `relink` creates a copy with exact same-format path matches and keeps its options `--convert-saturn` and `--replace-with`. `export-vst3` writes a supported saved VST3 state to a separate preset file.

```sh
python pluginconverter.py relink "My Song.zip" --targets local-plugins.json -o "My Song - relinked.zip"
python pluginconverter.py export-vst3 "My Song.zip" --event-index 120 -o "Recovered.vstpreset"
```

A manual `--replace-with` substitution uses the replacement file's settings. It does not transfer the original plugin's preset. Check automation and routing in FL Studio.

For technical details and test evidence, see the [conversion architecture](CONVERSION-ARCHITECTURE.md). The plain-text guides are [WINDOWS.txt](WINDOWS.txt), packed as `START-HERE.txt` in the Windows zip, and [MACOS.txt](MACOS.txt), placed at the root of the macOS zip.

## Limits and privacy

The converter does not install plugins, verify activation or validate an entire FL Studio session. Check each generated copy in FL Studio, including sound, automation, routing, missing plugins and save/reopen behavior. If a transfer cannot be identified and verified, the source instance remains unchanged.

VST3 → VST2 is not offered. VST3 → AU is not offered on Windows, and on macOS arm64 it is offered only when the AU probe state round-trip succeeds at runtime (fail closed). CLAP ↔ AU, AUv3, AAX and LV2 are not offered. The macOS build is ad-hoc signed, not notarized, and arm64 only. macOS cannot isolate plugin-own dialogs during silent readback.

The repository tests do not load real plugins, and a successful transfer in the window still needs a check in FL Studio. Keep projects, plugin binaries, presets and audio out of public issue reports.

## Tests

Run the synthetic test suite from the extracted source directory:

```sh
python -B -S -W error -m unittest discover -s tests
python -B -S tests/check_release.py pluginconverter.py
```

The repository tests are synthetic and do not load real plugins, except the native macOS arm64 probe round-trip suite (tests/test_macos_native.py), which loads a compiled CLAP fixture and, when the runner registers one, a built-in CoreAudio Audio Unit in the macOS CI test job. Real plugin transfers are checked on the target machine at runtime; the native suite is skipped on other systems (its Audio Unit check is skipped when no system Audio Unit is exposed).

The GitHub Actions workflow runs these tests and builds the artifacts when code, the site, the workflows or build inputs change. Pushes that only touch documentation or the license (markdown, the text guides, LICENSE) are ignored by its path filters, so adding a license or editing the guides does not start a run; use `workflow_dispatch` when a manual run is needed.

## Build a release

On Windows x64 with Python 3.12, use a new output directory:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements-build.txt
.\.venv\Scripts\python.exe -B -S build_release.py dist
.\.venv\Scripts\python.exe -B build_windows.py dist
.\.venv\Scripts\python.exe -B -S verify_release.py dist
```

`build_release.py` creates the source zip and `pluginconverter.pyz`; `build_windows.py` adds the Windows zip. `verify_release.py` validates the Windows release folder only: the Windows zip, the source zip, `pluginconverter.pyz` and `SHA256SUMS.txt`.

On macOS arm64 with Python 3.12, use a new output directory:

```sh
python3 -m venv .venv
./.venv/bin/python -m pip install --only-binary=:all: -r requirements-build.txt
./.venv/bin/python -B build_macos.py dist
```

`build_macos.py` builds `pluginconverter.app` with PyInstaller (`--windowed --onedir --noupx --name pluginconverter`), writes the bundle `Info.plist` (identifier `io.github.qo-on.pluginconverter`, minimum macOS 11.0, Finder document types for FLP, FST and ZIP, and exported UTTypes for FLP and FST), re-signs it ad-hoc (`codesign --force --deep --sign - --identifier io.github.qo-on.pluginconverter`), checks that every Mach-O file in the bundle contains an arm64 slice (Mach-O header parsing in `verify_archs`, not the `lipo` tool), and zips it with `ditto` as `pluginconverter-1.0.0-macos-arm64.zip` with `pluginconverter.app/...` and `MACOS.txt` at the zip root. It requires a macOS arm64 host. `verify_release.py` does not validate the macOS folder.

GitHub Actions (`.github/workflows/release.yml`) runs the test matrix on `ubuntu-latest`, `windows-latest` and `macos-latest` with Python 3.10 and 3.12, the Windows `package` job, the `package-macos` job on `macos-15`, and a `draft` job that downloads both artifacts, regenerates `SHA256SUMS.txt` and creates the draft release with `gh release create`. The `draft` job runs only for a pushed `v*` tag, verifies that the tag equals `v` plus the version and marks non `x.y.z` tags as prereleases.
