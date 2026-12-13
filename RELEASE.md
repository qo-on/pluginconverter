# pluginconverter 0.2.0 preview

Drop a project onto the converter to scan the current computer and repair matching VST3, VST2 and CLAP paths in a new copy. The bundled scanner remembers custom folders. This preview adds VST3 preset recovery, native FL plugin checks and an experimental option to replace an unresolved instance with a plugin you configured in FL Studio.

## Downloads

- **Windows x64**. Extract `pluginconverter-0.2.0-windows-x64.zip` in full. Drop an FLP, FST or ZIP onto `pluginconverter.exe`. Double-click `pluginscanner.exe` to see installed identities or drop extra plugin folders onto it. Keep `_internal` beside both unsigned executables.
- **Python 3.10 or later**. Run `python pluginconverter.pyz --help` for the portable command line.
- **Source**. `pluginconverter-source.zip` includes the build tools, documentation and synthetic tests.

Compare your download with `SHA256SUMS.txt`. In PowerShell, run `Get-FileHash .\pluginconverter-0.2.0-windows-x64.zip -Algorithm SHA256`.

## Before using a converted project

Keep the original. Exact path repairs preserve saved settings. Manual substitutions use the replacement's settings. Only the supported Saturn 2 CLAP state has an automatic VST3 translator. Verify sound, automation and routing in FL Studio. Scanner reports contain local paths and stay on the current computer.
