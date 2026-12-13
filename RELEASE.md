# pluginconverter 0.3.0 preview

Replace compatible CLAP and Audio Unit instances in FL Studio projects with the installed VST3 version. The converter writes a separate copy and leaves the original in place.

- Built-in transfers preserve the supported FabFilter Saturn 2 and Pro-Q 4 CLAP presets, including 951 and 600 parameter values respectively.
- For other compatible instances, Windows x64 can test the installed VST3 and compare its saved state with the original preset. This runs local plugin code. Only use it with trusted projects and plugins.
- Experimental Auto-Tune Pro AU embedding keeps the complete session data in the copy. An older VST3 can ignore newer settings. The tested Windows installation returned only the version 10 chunk of a version 10/11 session.
- The Windows package works without a separate Python installation. Each preset check uses a fresh temporary folder to avoid the TLS and file permission errors observed with Antares plugins.

## Downloads

- **Windows x64**. Extract `pluginconverter-0.3.0-windows-x64.zip` in full. Drop an FLP, FST or ZIP onto `pluginconverter.exe`. This single unsigned executable scans the PC automatically before reviewing each project. Keep `_internal` beside it.
- **Python 3.10 or later**. Run `python pluginconverter.pyz --help` for the portable command line.
- **Source**. `pluginconverter-source.zip` includes the build tools, documentation and synthetic tests.

Compare your download with `SHA256SUMS.txt`. In PowerShell, run `Get-FileHash .\pluginconverter-0.3.0-windows-x64.zip -Algorithm SHA256`.

## Before using a converted project

Check the conversion report for skipped instances. Manual FST substitutions use the replacement's settings. Verify sound, automation and routing in FL Studio. Scanner reports contain local paths and stay on the current computer. [Usage and compatibility](https://github.com/qo-on/pluginconverter/blob/v0.3.0/README.md)
