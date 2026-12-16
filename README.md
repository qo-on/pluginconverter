# pluginconverter for FL Studio

**English** · [Русский](README.ru.md) · [Website](https://qo-on.github.io/pluginconverter/)

pluginconverter repairs plugin version and path conflicts in FL Studio projects and converts compatible CLAP and Audio Unit (AU) plugin instances to installed VST3 versions. It preserves saved settings and writes a new copy, leaving the original project unchanged. It is not only a CLAP or AU to VST3 converter.

[Download for Windows x64](https://github.com/qo-on/pluginconverter/releases/download/v0.5.1/pluginconverter-0.5.1-windows-x64.zip) · [Latest release](https://github.com/qo-on/pluginconverter/releases/latest)

## What it actually does

| Job | What happens |
| --- | --- |
| Repair version and path conflicts | Matches the saved plugin identity to an installed copy and updates the path. A common case is Waves: the project points at WaveShell 17.1, the PC has 17.9, and the stable VST3 class ID identifies the installed product. Matching VST3, VST2 and CLAP paths can be repaired the same way. The plugin format stays the same and its saved state is not rewritten. |
| Convert compatible CLAP or AU to VST3 | Works for effects and instruments when one installed VST3 can be identified and verified. On Windows the converter loads the saved state into the VST3 and requires matching processor state readback before writing. Not every plugin or saved-state layout is compatible. |
| Preserve the project in a new copy | Writes a copy marked ` - VST3` beside the source only when an allowed format change is applied. Companion audio, untouched plugin records and the original file stay as they were. |
| Review, export and replace manually | The desktop window and CLI can list changes for review. Supported VST3 presets can be exported. A manual replacement uses the settings from the chosen donor file, not the original preset. |

## Direction and platforms

**Format conversion is one-way: CLAP or AU to installed VST3.** pluginconverter does not convert VST3 back to AU or CLAP. Same-format path and version repairs work in place and keep the plugin format.

- **Windows x64:** the packaged `pluginconverter.exe` desktop app, drag and drop, installed VST3 readback verification, path repair and preset export.
- **macOS:** the portable CLI and source run for project inspection, planning and same-format path repair of matching VST3, VST2 and CLAP paths. There is no packaged macOS desktop app. Installed VST3 readback and the generic CLAP or AU conversion require Windows x64.
- **Projects saved on macOS** can be repaired on Windows: old macOS plugin paths are matched to local installed copies by class identity.

## Windows quick start

Extract the full Windows x64 ZIP and keep `_internal` beside `pluginconverter.exe`. Drop one or more `.flp`, `.fst` or `.zip` project files onto the EXE. The converter scans installed plugins for each project, converts instances it can verify, and repairs verified plugin paths in the same copy. It saves a ` - VST3` copy beside the source only if at least one format changes. No prompts are shown.

Double-click `pluginconverter.exe` to open the desktop window. Every plugin instance appears with a checkmark. Tick conversions and path repairs, inspect the full source and destination paths, then press **Convert and save copy**. Click a checkmark or select a row and press Space to toggle it. The text menu is still available with `pluginconverter.exe --menu`.

Generic CLAP and AU transfers run the installed VST3 to check that it returns the original processor state. This executes plugin code with your account's permissions. **Only use projects and installations you trust.** In the window, untick "Run installed VST3 plugins" to refuse these checks. A failed readback leaves the instance unchanged.

Text menu actions:

1. **Convert CLAP and AU, and repair exact plugin paths.** Convert compatible instances and fix verified paths in one new copy.
2. **Review plugin matches without saving.** Preview the scan and matches without launching plugins or changing files.
3. **Repair paths without changing formats.** Run the separate path repair operation.
4. **Export saved VST3 presets.** Export supported VST3 states separately.
5. **Choose conversions and replacements manually.** Review options and choose individual actions.

Press Enter at the path prompt to reuse the previous project, or `0` at the menu to exit.

## Matching and state checks

There is no fixed list of plugin brands. The converter identifies a VST3 by its class ID from FL Studio's `Installed` database or VST3 `moduleinfo.json` metadata. The binary must exist locally, the class identity and plugin role must agree, and there must be one unambiguous candidate. A similar display name alone is not enough.

For a generic CLAP or AU conversion, the converter checks the saved state layout and compares the state returned by the installed VST3. Embedded VST3 presets must match the destination class and reproduce both component and controller data. Raw processor states and JUCE AU states are handled when the exact check passes. If the plugin cannot be identified or does not reproduce the saved settings, the instance remains unchanged. Format-specific state and plugin versions can still differ, and automation mappings and playback in FL Studio should be checked manually.

Some known CLAP layouts have built-in offline adapters. They are shortcuts for those layouts, not the limit of support. The generic path handles other compatible plugins through the same checks.

Waves is handled by the same class-ID matching. A project can save an older WaveShell path than the installed one, for example `WaveShell1-VST3 17.1.vst3` saved and `WaveShell1-VST3 17.9_x64.vst3` installed. Every installed Waves product in the project can be relinked to the installed shell. A product missing from that shell stays unchanged, and the report names the installed shell and the products it contains.

## Command line

The examples below use the source edition. For the portable download, replace `pluginconverter.py` with `pluginconverter.pyz`. Both use Python 3.10 or newer and its standard library. Run `python pluginconverter.pyz --help` for options.

```sh
python pluginconverter.py plan "My Song.zip" -o plan.json
python pluginconverter.py convert "My Song.zip" -o "My Song - VST3.zip"
python pluginconverter.py convert "My Song.flp" --try-installed -o "My Song - checked.flp"
```

The desktop window and drag-and-drop use the same verified changes as the `convert` command. Its `--targets` option accepts a local JSON catalog for operations that do not run installed plugins. Installed readback checks require a fresh local scan. If no eligible instance changes, no output file is written.

## Manual relinking and preset export

These operations remain separate from automatic conversion. `relink` creates a copy with exact same-format path matches. `export-vst3` writes a supported saved VST3 state to a separate preset file.

```sh
python pluginconverter.py relink "My Song.zip" --targets local-plugins.json -o "My Song - relinked.zip"
python pluginconverter.py export-vst3 "My Song.zip" --event-index 120 -o "Recovered.vstpreset"
```

A manual `--replace-with` substitution uses the replacement file's settings. It does not transfer the original plugin's preset. Check automation and routing in FL Studio.

For technical details and test evidence, see the [conversion architecture](CONVERSION-ARCHITECTURE.md).

## Limits and privacy

The converter does not install plugins, verify activation or validate an entire FL Studio session. Check each generated copy in FL Studio, including sound, automation, routing, missing plugins and save/reopen behavior. If a transfer cannot be identified and verified, the source instance remains unchanged.

Scanning, project analysis and conversion run locally. Plugin inventories and reports can contain local paths and installed software details. Do not share them without reviewing and redacting those details. Keep projects, plugin binaries, presets and audio out of public issue reports.

## Tests

Run the synthetic test suite from the extracted source directory:

```sh
python -B -S -W error -m unittest discover -s tests
python -B -S tests/check_release.py pluginconverter.py
```

## Build a release

On Windows x64 with Python 3.12, use a new output directory:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements-build.txt
.\.venv\Scripts\python.exe -B -S build_release.py dist
.\.venv\Scripts\python.exe -B build_windows.py dist
.\.venv\Scripts\python.exe -B -S verify_release.py dist
```
