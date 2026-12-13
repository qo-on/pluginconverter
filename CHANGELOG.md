# Changelog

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
