# pluginconverter for FL Studio

**0.1.0 preview** | [Release notes](RELEASE.md) | [Architecture and test results](CONVERSION-ARCHITECTURE.md)

pluginconverter inspects an FLP or zipped project, compares its plugins with a local inventory, and creates a separate project copy with matching VST3 paths. It also supports Saturn 2 CLAP preset export and an experimental in-project switch to Saturn 2 VST3.

## Windows quick start

1. Download the Windows x64 ZIP from GitHub Releases. Extract the entire archive and keep the `_internal` folder beside `pluginconverter.exe`. Windows may warn that the program is unsigned.
2. Drag an FLP or zipped FL Studio project onto `pluginconverter.exe`. You can also double-click it, then drop a file into the console and press Enter. No Python installation is needed.
3. Review the proposed replacements. To change Saturn from CLAP to VST3, answer `Y` at the experimental replacement prompt. Confirm the save prompt to create a separate copy beside the original. Pressing Enter skips each action. The program offers standalone preset export separately.
4. Open the new copy in FL Studio and verify playback, automation and routing. Missing plugins still require installation on the destination computer.

## Command line

The portable edition uses Python 3.10 or newer and its standard library. Run `python pluginconverter.pyz --help` or use `python3` if needed. In the examples below, replace `python pluginconverter.py` with `python pluginconverter.pyz` for the portable edition or `.\pluginconverter.exe` for the Windows edition.

## Move a project to another computer

1. On the destination computer, create an inventory. Use the first command for a folder scan. If you have a local FL Studio database, use the second command instead and adjust its path. The database supplies class IDs for many single-file VST3s that lack bundle metadata.

```sh
python pluginconverter.py inventory -o local-plugins.json
python pluginconverter.py inventory --fl-database "$HOME/Documents/Image-Line/FL Studio/Presets/Plugin database" -o local-plugins.json
```

Add `--root "path/to/extra/plugins"` for each custom folder. Check `warnings` for skipped entries. The database path must contain `Installed`. Use a trusted destination catalog because it supplies the paths that FL Studio will open.

2. Substitute your own project path in these commands. Both commands leave the project unchanged. Their JSON outputs replace earlier reports at the selected paths.

```sh
python pluginconverter.py inspect "My Song.zip" --targets local-plugins.json -o inspection.json
python pluginconverter.py plan "My Song.zip" --targets local-plugins.json --to-format VST3 -o plan.json
```

Read `status_counts` and then `jobs`. `wrapper.event_index` identifies the saved record. `mixer_hint` gives a probable insert and a one-based slot number. Confirm these in FL Studio. Paths without a recognized wrapper provide clues only.

| Status | What you can do |
| --- | --- |
| `relink_available` | A unique class ID points to a different local VST3 path. Run `relink` for a new copy. |
| `already_linked` | The class ID and path match. Check that the plugin loads and is activated. |
| `preset_export_available` | Export the Saturn 2 preset. If `experimental_saturn_target` is present, you can also try an in-project conversion. |
| `no_name_match` | Check for the correct installed class, update FL Studio's database, then rebuild the inventory. |
| `ambiguous_target` | Resolve duplicate class entries before relinking. |
| `target_not_local` or `target_binary_missing` | Check the destination path and refresh the catalog on that computer. |
| `multiple_projects` | Select a single FLP or make a ZIP containing just one FLP and its assets. |

Other statuses include the reason and individual checks in `readiness_gates`. `conversion_ready` remains false because the utility cannot confirm a complete FL Studio session.

3. To relink, choose a new filename with the same extension. For a standalone FLP, use `.flp` on both sides.

```sh
python pluginconverter.py relink "My Song.zip" --targets local-plugins.json -o "My Song - relinked.zip"
```

`relink` recomputes matches from the catalog. It skips ambiguous IDs, missing binaries, opaque wrappers and format changes. It refuses to overwrite a copy or create one when no paths qualify. It checks all unrelated event and wrapper data and hashes every copied ZIP member. The JSON receipt goes to standard output. ZIP compression can change. On macOS and Linux choose an output filesystem that supports hard links.

4. Open the copy in FL Studio. Check missing plugins, input and output routing, sidechains, automation, and a render against a reference mix. Save under a new name and reopen it before relying on the result.

## Change Saturn 2 to VST3 inside the project

**Experimental**. The default `relink` command changes paths only and leaves CLAP in place. Add `--convert-saturn` to replace supported Saturn 2 CLAP instances in the output copy. This requires one matching installed VST3 class. The implementation uses the parameter IDs measured on Windows with Saturn 2.1.3. A different installed version may use different parameter IDs.

```sh
python pluginconverter.py relink "My Song.zip" --targets local-plugins.json --convert-saturn -o "My Song - Saturn VST3 test.zip"
```

In one Windows test, Saturn opened as VST3 in FL Studio and all 951 saved parameter values matched the original project. Check the controls in the loaded instance, especially Drive, Mix, tone and output gain. An edited sound can still have the preset name `Default Setting`. Compare a render and check automated passages before relying on the copy.

## Export Saturn 2 settings separately

For the supported CLAP layout, this creates a standalone native VST3 preset without requiring a template or a running plugin.

```sh
python pluginconverter.py export-saturn "My Song.zip" -o "Saturn 2.vstpreset"
```

Use `--event-index NUMBER` from the inspection report when a project has multiple Saturn 2 instances. Choose a new output name. Load the preset through a host that supports VST3 preset import with the matching Saturn 2 class. Test on a separate slot with the original effect bypassed. Compare the settings and rebuild any required automation before replacing the original. A VST3 preset cannot carry FL Studio's mixer routing or automation links.

The example preset preserved all 951 parameter words. Two fresh Windows Saturn 2 VST3 instances loaded it in Pedalboard and returned the exact preset bytes after rendering. The original CLAP audio and FL Studio project playback remain unverified.

For hosts without VST3 preset import, an experimental parameter-only `.ffp` export uses your own Saturn 2 factory template. This output has not been load-tested in FabFilter.

```powershell
python pluginconverter.py export-saturn 'My Song.zip' --template "$HOME\Documents\FabFilter\Presets\Saturn 2\Default Setting.ffp" -o 'Saturn 2.ffp'
```

## Supported formats and platforms

- The Python scanner searches standard Windows, macOS and Linux plugin folders. It reads VST3 bundle classes, Audio Unit component IDs and optional FL Studio metadata. It also discovers CLAP, VST2, AAX and LV2 files or bundles. A DLL or shared object may be a helper module.
- FL Studio project editing covers recognized Fruity Wrapper v12 VST3 paths. The Saturn 2 translator covers one CLAP state layout. AU, VST2, AAX and LV2 discovery does not enable project conversion for those formats.
- Actual file and plugin checks ran on Windows. macOS and Linux execution still need testing. The portable core does not start FL Studio, activate plugins or scan native code.

## Optional Windows reports

The PowerShell scanner reads FL Studio's existing Installed database and checks file presence. It writes JSON, CSV and Markdown under `inventory/` by default. It also lists files without corresponding database entries. Use `inventory/windows-plugins.json` as `--targets` in place of `local-plugins.json`.

```powershell
.\scan-plugins.ps1
.\scan-plugins.ps1 -DatabasePath 'D:\Image-Line\FL Studio\Presets\Plugin database' -OutputDirectory '.\reports'
```

## Tests and optional audio check

The regular tests use synthetic projects and local temporary files. Run them from the extracted directory.

```sh
python -B -S -W error -m unittest discover -s tests
python -B -S tests/check_release.py pluginconverter.py
```

Only the optional validator loads native code. Use a trusted installed Saturn 2 VST3 in a separate Python environment with NumPy and Pedalboard. The recorded Windows test used Pedalboard 0.9.26. The script checks class identity and finite output, reports render differences, and exits unsuccessfully if either converted instance fails exact preset readback.

```powershell
python -m pip install numpy pedalboard==0.9.26
python validate_saturn.py 'C:\Program Files\Common Files\VST3\FabFilter\FabFilter Saturn 2.vst3' 'Saturn 2.vstpreset'
```

See the [architecture and example evidence](CONVERSION-ARCHITECTURE.md) for the observed layouts, verification steps and remaining risks.

## Build a release

On Windows x64, run these commands from the source directory with Python 3.12. Start with a new output directory. The verification script exercises the packaged programs with synthetic fixtures before writing SHA-256 checksums.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements-build.txt
.\.venv\Scripts\python.exe -B -S build_release.py dist
.\.venv\Scripts\python.exe -B build_windows.py dist
.\.venv\Scripts\python.exe -B -S verify_release.py dist
```

GitHub Actions runs the synthetic suite on Windows, macOS and Linux. Pushing a version tag matching `pluginconverter.VERSION`, such as `v0.1.0`, prepares a draft prerelease after the tests and packaging checks pass. Review the attached files and release notes before publishing.

## Privacy

The converter operates locally. Catalogs and reports can contain personal filesystem paths, track names and installed software details. Redact them before sharing. Keep projects, third-party binaries and audio out of public issue reports. pluginconverter is an independent utility and includes no commercial plugins.
