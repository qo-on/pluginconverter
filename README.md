# pluginconverter for FL Studio

**English** · [Русский](README.ru.md) · [Website](https://qo-on.github.io/pluginconverter/)

pluginconverter converts CLAP and Audio Unit (AU) plugin instances in FL Studio projects to their installed VST3 versions. It works for any plugin, not a fixed list: it matches each instance to the locally installed VST3 and verifies that the VST3 returns the saved settings. It preserves the project and each preset in a new copy.

[Download for Windows x64](https://github.com/qo-on/pluginconverter/releases/download/v0.5.1/pluginconverter-0.5.1-windows-x64.zip) · [Latest release](https://github.com/qo-on/pluginconverter/releases/latest)

## Windows quick start

Extract the full Windows x64 ZIP and keep `_internal` beside `pluginconverter.exe`. Drop one or more `.flp`, `.fst` or `.zip` project files onto the EXE. The converter scans installed plugins for each project and converts its instances without asking questions. It also repairs verified plugin paths in the same copy. It saves a ` - VST3` copy beside the original only if at least one instance changes. The original files remain unchanged.

The quickest path is the desktop window: double-click `pluginconverter.exe` to see every plugin instance with a checkmark. Tick the conversions and path repairs you want, then press **Convert and save copy**. Click a checkmark or select a row and press Space to toggle it. The lower panel shows the full source and destination paths. The text menu is still available via `pluginconverter.exe --menu`.

Drop conversion covers the same verified changes as the window, without any questions. It does not export presets or substitute a match based on an unverified filename. Incompatible, missing, ambiguous or unverified instances are left unchanged.

Generic CLAP and AU transfers run the uniquely matched installed VST3 to check that it returns the original processor state. This executes plugin code with your account's permissions. **Only use projects and installations you trust.** In the window, untick "Run installed VST3 plugins" to refuse these checks. If the installed plugin does not pass the state check, that instance remains unchanged.

Text menu actions:

1. **Convert CLAP and AU, and repair exact plugin paths.** Convert instances and fix verified paths in one new copy.
2. **Review plugin matches without saving.** Preview the scan and matches. This does not launch plugins or change files.
3. **Repair paths without changing formats.** Run the separate path repair operation.
4. **Export saved VST3 presets.** Export supported VST3 states separately.
5. **Choose conversions and replacements manually.** Review options and choose individual actions.

Press Enter at the file prompt to reuse the previous project (or go back before one is chosen), and `0` at the menu to exit.

## What transfers

Conversion is universal. There is no allow-list of plugin brands: any CLAP or AU effect or instrument is processed by the same generic path, as long as its installed VST3 can be identified and verified on this PC.

| Source | Conversion |
| --- | --- |
| Any CLAP or AU effect or instrument | The converter identifies the installed VST3, loads the saved settings into it and requires the plugin to return matching component and controller state before writing the new copy. |
| FabFilter Saturn 2 CLAP | Optional built-in adapter; handles the state even without a readback check. |
| FabFilter Pro-Q 4 CLAP | Optional built-in adapter; handles the state even without a readback check. |

The generic path identifies a VST3 from `moduleinfo.json` metadata or a matching class identity in FL Studio's `Installed` plugin database. The binary must exist locally, the identity and role must agree, and there must be one unambiguous candidate. A similar display name alone is not sufficient. If the installed VST3 cannot be identified or does not reproduce the saved settings, that instance stays unchanged rather than being corrupted. Format-specific state and plugin versions can still differ, and automation mappings and playback in FL Studio should be checked manually.

The Saturn 2 and Pro-Q 4 adapters are conveniences for two plugins we test exhaustively; they are not the limit of support. Everything else uses the same universal transfer.

Waves needs no special handling either. A project may save an older WaveShell path than the one installed, for example `WaveShell1-VST3 17.1.vst3` saved and `WaveShell1-VST3 17.9_x64.vst3` installed. Waves keeps the VST3 class ID stable across these versions, so every installed Waves product in the project is relinked to your WaveShell automatically. A product missing from your WaveShell stays unchanged, and the report names the installed WaveShell and the products it contains.

## Command line

The examples below use the source edition. For the portable download, replace `pluginconverter.py` with `pluginconverter.pyz`. Both use Python 3.10 or newer and its standard library. Run `python pluginconverter.pyz --help` for options.

```sh
python pluginconverter.py plan "My Song.zip" -o plan.json
python pluginconverter.py convert "My Song.zip" -o "My Song - VST3.zip"
python pluginconverter.py convert "My Song.flp" --try-installed -o "My Song - checked.flp"
```

The desktop window and drag-and-drop use the same verified conversion and path repair as the command-line `convert`. Its `--targets` option accepts a local JSON catalog for operations that do not run installed plugins. Installed readback checks require a fresh local scan. If no eligible instance changes, no output file is written.

## Manual relinking and preset export

These older operations remain separate from direct drag-and-drop conversion. `relink` creates a copy with exact same-format path matches. `export-vst3` writes a supported saved VST3 state to a separate preset file.

```sh
python pluginconverter.py relink "My Song.zip" --targets local-plugins.json -o "My Song - relinked.zip"
python pluginconverter.py export-vst3 "My Song.zip" --event-index 120 -o "Recovered.vstpreset"
```

A manual `--replace-with` substitution uses the replacement file's settings. It does not transfer the original plugin's preset. Check automation and routing in FL Studio.

For the legacy command reference, see [the v0.3.0 README](https://github.com/qo-on/pluginconverter/blob/v0.3.0/README.md#command-line) and its sections on [manual relinking and replacement](https://github.com/qo-on/pluginconverter/blob/v0.3.0/README.md#recover-settings-or-replace-a-missing-plugin). For technical details and test evidence, see the [conversion architecture](CONVERSION-ARCHITECTURE.md).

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
