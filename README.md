# pluginconverter for FL Studio

**English** · [Русский](README.ru.md)

pluginconverter replaces unsupported CLAP and Audio Unit (AU) plugins in FL Studio `.flp` and `.zip` projects with installed VST3 versions of the same plugins while preserving the preset for supported conversions.

[Download for Windows x64](https://github.com/qo-on/pluginconverter/releases/download/v0.3.0/pluginconverter-0.3.0-windows-x64.zip) · [All v0.3.0 downloads](https://github.com/qo-on/pluginconverter/releases/tag/v0.3.0) · [Test results](CONVERSION-ARCHITECTURE.md)

The converter creates a new project beside your original. Each instance keeps its own settings. If the installed version is missing, ambiguous or unable to return a compatible preset, automatic conversion leaves the instance in place.

## Windows quick start

1. Extract the full Windows x64 ZIP. Keep the `_internal` folder beside the unsigned `pluginconverter.exe`.
2. Drop an FLP, FST or zipped FL Studio project onto `pluginconverter.exe`. It scans your computer for installed plugins before reviewing each project. No setup or separate scan is needed.
3. Review each target and answer `Y` to convert compatible presets. Press Enter to skip a prompt. Only approve installed plugin tests for projects and plugins you trust. Confirm the save prompt to write the copy.
4. Open the new copy in FL Studio and verify playback, automation and routing. Missing plugins still require installation on the destination computer.

## Which presets transfer?

| Source | What happens in the VST3 copy |
| --- | --- |
| FabFilter Saturn 2 CLAP | The supported 951-value layout keeps the parameter values and controller data. |
| FabFilter Pro-Q 4 CLAP | The supported 600-value layout keeps the parameter values, preset name, track label and metadata. |
| Other compatible CLAP or AU instances on Windows x64 | With your permission, the installed VST3 loads the preset in a separate process. The converter checks that the original processor data comes back unchanged and reads the VST3 parameter IDs. Incompatible instances stay in place. |
| Auto-Tune Pro AU (AT81) | A separate experimental option embeds the full versioned session in VST3. An older VST3 can ignore newer settings. Verify the controls in FL Studio before using the copy. |

CLAP and AU can store different preset data from VST3. A matching name alone cannot establish compatibility. The Windows test requires FL Studio's Installed database, a unique matching VST3 and compatible state data. AU matching also checks the saved component codes. The scanner and the two built-in FabFilter conversions run without loading plugins. The optional VST3 test executes local plugin code with your account's permissions.

The Windows package includes its own runtime. Each optional preset check uses a fresh writable temporary folder to avoid the TLS and file permission errors observed with Antares plugins. If the converter cannot create the folder, it skips that check and leaves the instance unchanged.

**Check automation and sound in FL Studio.** Parameter IDs can differ between formats. The converter preserves other project events and ZIP assets but cannot verify that automation still controls the intended parameters.

## How the automatic scan works

Each time you open a project, pluginconverter checks FL Studio's Installed database, standard plugin folders and Windows VST registry paths. It reads metadata without opening the plugins or saving a list to disk. If a plugin is missing, add its folder under **Options > Manage plugins** in FL Studio, choose **Find installed plugins**, then drop the project onto the converter again.

Verified identity means the saved FL database preset and the catalog agree and a local binary exists. Discovery alone cannot confirm that a plugin loads. When a single unindexed VST3 or CLAP file has the same filename, the Windows converter may offer a path-only attempt. Confirm only a trusted installation of the same product. It keeps the source ID and state. The program skips ambiguous names and shared shells.

## Command line

The portable edition uses Python 3.10 or newer and its standard library. Run `python pluginconverter.pyz --help` or use `python3` if needed. In the examples below, replace `python pluginconverter.py` with `python pluginconverter.pyz` for the portable edition or `.\pluginconverter.exe` for the Windows edition.

Preview the matches, then create a copy using the built-in conversions. Use the third command on Windows x64 to also try compatible installed VST3s.

```sh
python pluginconverter.py plan "My Song.zip" -o plan.json
python pluginconverter.py convert "My Song.zip" -o "My Song - VST3.zip"
python pluginconverter.py convert "My Song.flp" --try-installed -o "My Song - checked.flp"
```

`convert` also repairs matching VST3 and VST2 paths. Read `format_changes` and `skipped` in the JSON result. A path repair alone can create a copy with zero format changes. If nothing qualifies, `copy` is null and the command exits with code 2. Use a ZIP with exactly one FLP.

For an experimental Auto-Tune Pro AU copy, add `--embed-autotune` to `convert`. It bypasses readback for that plugin and marks the result `embedded_only`. The Windows VST3 tested here returned only the version 10 chunk of a session containing both version 10 and 11 settings.

## Move a project to another computer

1. Run `plan` or `relink` directly on the destination computer to scan automatically. To save an explicit inventory or check coverage, use the following commands. The last command overrides the detected database folder.

```sh
python pluginconverter.py scan -o local-plugins.json
python pluginconverter.py coverage -o coverage.json
python pluginconverter.py inventory --fl-database "$HOME/Documents/Image-Line/FL Studio/Presets/Plugin database" -o local-plugins.json
```

Add `--root "path/to/extra/plugins"` for each custom folder. Check `warnings` for skipped entries. The database path must contain `Installed`. Use a trusted destination catalog because it supplies the paths that FL Studio will open.

2. Substitute your own project path in these commands. Both commands leave the project unchanged. Their JSON outputs replace earlier reports at the selected paths.

```sh
python pluginconverter.py inspect "My Song.zip" --targets local-plugins.json -o inspection.json
python pluginconverter.py plan "My Song.zip" --targets local-plugins.json -o plan.json
```

Read `status_counts` and then `jobs`. `wrapper.event_index` identifies the saved record. `mixer_hint` gives a probable insert and a one-based slot number. Confirm these in FL Studio. Paths without a recognized wrapper provide clues only.

| Status | What you can do |
| --- | --- |
| `relink_available` | A unique identity points to a different local path. Run `relink` for a new copy. |
| `already_linked` | The class ID and path match. Check that the plugin loads and is activated. |
| `conversion_available` | Run `convert` to transfer the saved preset. |
| `state_test_required` | Use `convert --try-installed` with a trusted project and installation on Windows x64. |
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

`relink` recomputes matches from the catalog. By default it updates same-format paths only. It skips ambiguous IDs, missing binaries and opaque wrappers. It refuses to overwrite a project copy. It checks unrelated event and wrapper data and hashes copied ZIP members. The JSON receipt goes to standard output. ZIP compression can change. On macOS and Linux choose an output filesystem that supports hard links.

4. Open the copy in FL Studio. Check missing plugins, input and output routing, sidechains, automation, and a render against a reference mix. Save under a new name and reopen it before relying on the result.

## Recover settings or replace a missing plugin

Use `inspect` to find the wrapper event number. A `vst3_preset` entry indicates an exportable VST3 state. Export works even when the original binary is missing. Use `--event-index` to select a specific instance. A matching VST3 class is needed to use the preset.

```sh
python pluginconverter.py export-vst3 "My Song.zip" --event-index 120 -o "Recovered.vstpreset"
```

For a missing or incompatible plugin, configure a replacement in FL Studio and save an FST or an FLP containing just that external instance. In the Windows converter, enter the unresolved event number and drop the saved file at the prompt. The CLI accepts repeated `--replace-with` options.

```sh
python pluginconverter.py relink "My Song.zip" --replace-with 120 "My effect.fst" -o "My Song - replacement.zip"
```

**Experimental substitution uses the replacement's settings.** The source settings stay in the original project. Choose effects for effect slots and instruments for instrument slots. Empty database entries cannot supply settings. Verify automation links and sidechains manually. The command can also repair exact paths elsewhere in the copy.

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
- Path repair covers recognized VST3, VST2 and CLAP effect and instrument wrappers. VST2 also requires a matching product and vendor. CLAP requires a matching CLAP identifier. Native FL plugin names are checked against the local database and their saved events are preserved. AAX and LV2 support is limited to discovery.
- The converter does not install plugins or verify activation. Manual substitutions with `--replace-with` use the replacement's settings. Use `convert` for preset transfer.

## Tests

The regular tests use synthetic projects and local temporary files. Run them from the extracted directory.

```sh
python -B -S -W error -m unittest discover -s tests
python -B -S tests/check_release.py pluginconverter.py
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

GitHub Actions runs the synthetic suite on Windows, macOS and Linux. Pushing a version tag matching `pluginconverter.VERSION`, such as `v0.3.0`, prepares a draft prerelease after the tests and packaging checks pass. Review the attached files and release notes before publishing.

## Privacy

The converter operates locally. Catalogs and reports can contain personal filesystem paths, track names and installed software details. Redact them before sharing. Keep projects, third-party binaries and audio out of public issue reports. pluginconverter is an independent utility and includes no commercial plugins.
