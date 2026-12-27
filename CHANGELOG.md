# Changelog

## Unreleased

- Website: added an illustrative handoff animation. `exampleproject.zip` starts in a macOS Finder window with a tooltip listing its `.au`, `.vst2`, `.clap`, and `.vst3` plugin states, moves fluidly to Windows 11 Explorer, drops into the pluginconverter review window, and produces `exampleproject - VST3.zip` while the original stays untouched. The sequence runs when the section enters view, offers a replay control, and uses a static final frame under `prefers-reduced-motion`.

## 1.0.0

- Directions: CLAP to VST3 and AU to VST3 remain verified on Windows x64. VST3 to CLAP is added on Windows x64 and macOS arm64, using installed CLAP readback through a stdlib ctypes CLAP probe; the compiled CLAP fixture and VST3 to CLAP worker transfer pass in macOS CI. CLAP to VST3 and AU to VST3 still require installed target plugins. VST3 to AU is macOS arm64 only and is offered only when the AU probe ClassInfo state round-trip succeeds at runtime (fail closed); it is not described as verified and is not offered on Windows. VST3 to VST2 is not offered; VST2 remains a same-format source for path repair only. CLAP to AU, AU to CLAP, AUv3, AAX and LV2 are not offered.
- Same-format repair covers VST3 GUID, VST2 unique ID, CLAP ID and AU component identity. A pathless AU is identity-addressed and already linked; a pathful AU rewrites field 55 at its real path position. Version repair stays a same-class-ID relink to an installed copy, and a changed class ID stays manual. Only the path changes; saved state is untouched.
- Auto-port policy: same-format exact identity is tried first, counting only actually installed targets (existing local binary, valid local path, matching role). Otherwise the converter collects installed other-format copies of the same plugin that have a supported direction, a local binary and a verified identity. Exactly one verified candidate in total is converted with installed-plugin readback or an offline preset adapter; zero leaves the instance blocked; two or more are skipped as ambiguous (`Multiple installed CLAP candidates.` for one format, or for example `Multiple installed formats: AU, CLAP` across formats) with no format preference. `--to-format` allows an explicit choice that overrides same-format-first when it differs from the source format; the review window shows the automatic proposal for each instance and lets you tick or untick it. Version hints (Waves XML PluginVersion or path basename compared with the catalog) are informational only.
- Silent drop on Windows: the packaged EXE is built with a hidden console; readback workers use `CREATE_NO_WINDOW` and a private isolated desktop with a 20 second timeout, and a failure skips the instance. Progress, missing counts and errors go to `%LOCALAPPDATA%\pluginconverter\drop.log` (packaged EXE on a project drop only). A drop writes one new copy beside the source whenever any relink or conversion applies, including path-only drops. Suffixes are ` - VST3`, ` - CLAP` or ` - AU` for a single target, ` - converted` for mixed targets, ` - relinked` for path-only changes and ` - replacements` for manual templates. When nothing can be changed, no copy is created (`No compatible changes. No copy created.`).
- macOS arm64 app: a packaged `pluginconverter.app` built by `build_macos.py` (PyInstaller onedir, ad-hoc signed, not notarized) is attached as `pluginconverter-1.0.0-macos-arm64.zip`. Dropping `.flp`, `.fst` or `.zip` on the app icon converts and quits silently; the log is `~/Library/Logs/pluginconverter/drop.log`. Manual launch opens the review window, and the docs cover the first-launch right-click Open or System Settings > Privacy & Security > Open Anyway flow. A drop arriving while the empty review window is untouched closes it and continues silently; a drop while a project is open runs silently in the background and updates the status line. macOS cannot isolate plugin-own dialogs during silent readback. GitHub Actions adds a `package-macos` job on `macos-15`, and the draft release job merges both artifacts and regenerates `SHA256SUMS.txt`.
- Review window: rows are format-aware (`Convert to VST3/CLAP/AU + readback test`, offline adapter rows, `Repair path`, `Already linked`, `Needs readback`), and the details panel shows saved and installed versions, operation, verification and installed formats. The checkbox is `Run installed plugins to verify saved settings (trusted projects only)`, on by default; unticking skips probe conversions but keeps path repairs and offline adapters, and is not a save-blocking error.
- Missing classifier and plan v2: `missing` means no installed copy in any supported format; installed-but-unchanged is a separate group and does not trigger the warning. Saving in the opened window shows `Some plugins are still missing` only when a missing group exists (sections `Still missing outright (not installed in any format)` and `Installed but left unchanged (not missing)`), otherwise `New copy saved`. Silent drop never opens a dialog and writes `Missing plugins: N` lines to the log when plugins are missing. Plan version 2 adds `tool_version`, `readback_available`, a `missing` list with `missing_count`, and per-job `action`, `target_format`, `target_identity`, `operation`, `verification`, `requires_readback`, `missing`, `installed_formats`, `installed_candidates`, `saved_version_hint`, `installed_version`, `version_diff` and `version_source`. Report records carry the `resolve` sidecar at `wrapper['resolve']`, and receipts list instances on all return paths.
- CLAP probe and VST3 to CLAP state transfer: a stdlib ctypes probe loads the CLAP entry, plugin factory and `clap.state` extension (64 MiB cap, 20 second child process), matches the descriptor id exactly then casefold, and compares load/save round trips. VST3 source state comes from component, controller and parameter sections or an embedded preset. Transfer candidates start with the component bytes with the JUCE trailer stripped, then the raw bytes, plus registered adapter candidates (for example the inverse FabFilter merge); non-empty controller data without an adapter is rejected before probing. CLAP wrappers keep host fields, write kind 11/12 with zero tail, vendor, name, `.clap` path and CLAP id, and drop fields 51, 52 and 57.
- AU target probe on macOS arm64: template-driven AudioUnit ClassInfo readback (`kAudioUnitProperty_ClassInfo`), payload replacement in `jucePluginState` (or `data`) after stripping the JUCE 8 VST3 private trailer, with optional `JUCE_VST3_CAN_REPLACE_VST2` unwrapping. The round trip must return the same payload under the same key or the instance stays unchanged. AU wrappers use the minimal `{50, 52, 53, 54}` field set plus host fields below 50, and field 52 must match the plist description.
- Writer validation hardened: replacement keys must be wrapper events, tag 213 and version 12 are enforced, format, identifier, role, exact per-format required key sets (AU conversions emit only `{50, 52, 53, 54}`, and a template AU may carry zero field 51 and fields 55/56), field 50 zero tail and state framing are validated, and the copy is built in memory and reparsed before writing.
- macOS native probe tests: `tests/test_macos_native.py` (macOS arm64 only, skipped elsewhere) compiles `tests/native/clap_fixture.c` into a CLAP library and checks the probe descriptor/casefold matching, the load/save state round-trip and the VST3 → CLAP transfer through the worker child; it also runs the ClassInfo round-trip and the VST3 → AU transfer against a built-in system CoreAudio Audio Unit (the Audio Unit part is skipped when the runner registers none). The GitHub Actions test job runs the suite explicitly on `macos-latest`. Workflow triggers ignore documentation and license-only changes (`paths-ignore` in release.yml) so adding a LICENSE or editing the guides does not rerun the tests and builds.
- Waves repair is wired to installed product bundles: a saved older WaveShell path relinks to the installed shell even when the FL Studio database does not list the product, using the installed `.bundle` names on disk. Only the WaveShell path changes; the class ID and saved settings stay as they were.
- Website rebuilt: light paper manual design with a working dark toggle, the real Inter `plugin-converter` headline, and the continuous Dubias `rain` pixel matrix in four brightness levels (0.25/0.5/0.75/1) drawn as a native-resolution background behind the hero; numbered chapters, a real dark-theme screenshot, compatibility and verification sections, downloads, favicon and the page title `pluginconverter`. The rain effect is adapted from Dubias (MIT, Copyright (c) 2026 xqy2006), credited in `site/assets/THIRD-PARTY-DUBIAS.txt` and the site script header, and linked from the footer of both language pages.

## 0.5.1 preview

- Waves version differences are now explained. Instances are matched by VST3 class ID, which Waves keeps stable across WaveShell versions, so installed products relink even when the project saved an older shell. When a Waves product is not in the installed WaveShell, the report names the installed shell and the products it contains, so it is clear whether the plugin is missing or merely unlicensed.
- The moduleinfo, database and class-ID matching rules are unchanged.

## 0.5.0 preview

- Conversion is now documented and described as universal: every CLAP or AU instance uses the same verified generic transfer, with no allow-list of plugin brands. The Saturn 2 and Pro-Q 4 adapters are optional shortcuts, not the limit of support. Documentation no longer implies otherwise.
- Double-clicking the Windows EXE now opens a desktop window with a checkmark per plugin instance. Tick conversions and path repairs, review source and destination paths, and save one new copy. The text menu remains available with `--menu`.
- Drag-and-drop conversion now also repairs exact matching VST3 and VST2 paths in the same new copy, but still creates no copy when nothing can be converted.
- `plan --to-format auto` now offers VST3 when a CLAP or AU instance has no same-format installed target, instead of reporting the source format as the requested destination.
- Path repair reports "no exact plugin path changes" instead of treating a nothing-to-do project as a failure.
- The text menu remembers the previous project for quick repeat runs and expands `~` in pasted paths.

## 0.4.0 preview

- Dropping one or more trusted projects on the Windows EXE scans each project and converts compatible CLAP and AU instances to VST3 without prompts. Only format changes create a copy. Other paths and presets stay untouched.
- Double-clicking the EXE opens a numbered menu for conversion, read-only review, path repair, VST3 preset export and manual replacements.
- Added VST3 bundle metadata as an identity source and support for embedded VST3 preset containers. Automatic conversion runs matched local plugins when needed and skips incompatible readbacks.
- Removed plugin-specific export prompts from project review and unified the VST3 conversion plan.

## 0.3.0 preview

- Combined Windows plugin detection and project conversion into one executable. Every project triggers a fresh local scan.
- Added `convert` and drag-and-drop conversion for supported CLAP and AU presets with installed VST3 targets.
- Added Pro-Q 4 CLAP support alongside Saturn 2 and verified reconstruction of each saved state.
- Added Windows x64 VST3 readback checks, AU component matching and optional Auto-Tune Pro session embedding.
- Removed the one-off Saturn audio validation script and superseded PowerShell scanner.

## 0.2.0 preview

- Added a Windows scanner, automatic project scans, remembered custom folders and local coverage reports.
- Added same-format relinking for recognized VST2 and CLAP wrappers, VST3 instruments and FL preset files.
- Added checks for native FL plugin names, preset recovery for supported VST3 states and explicit replacement using a saved instance.
- Added a separate confirmation for unique filename suggestions when class metadata is missing.

## 0.1.0 preview

- Added Windows drag-and-drop review, explicit prompts for each output and numbered filenames for existing copies.
- Added local plugin inventory, optional FL Studio database import and JSON reports for FLP files and ZIP archives.
- Added VST3 path relinking to new copies with exact class matches and verification of companion assets.
- Identified individual Waves products within supported WaveShell saved states.
- Added native Saturn 2 VST3 preset export from a supported CLAP layout and experimental FabFilter template export.
- Added opt-in Saturn 2 CLAP to VST3 replacement in a project copy using the Windows Saturn 2.1.3 parameter table. FL Studio playback remains unverified.
