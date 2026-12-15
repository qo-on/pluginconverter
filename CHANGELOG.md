# Changelog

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
