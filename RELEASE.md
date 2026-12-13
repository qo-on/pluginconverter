# pluginconverter 0.1.0 preview

Move an FL Studio project to a computer with different plugin paths. pluginconverter can create a separate copy with verified VST3 class matches and export a supported Saturn 2 CLAP state as a VST3 preset. To try the experimental in-project conversion, answer yes to the Saturn replacement prompt or add `--convert-saturn` to `relink`.

## Downloads

- **Windows x64**. Extract `pluginconverter-0.1.0-windows-x64.zip` in full. Drop one FLP or ZIP onto `pluginconverter.exe`. The executable is unsigned and includes its Python runtime. Keep the `_internal` folder beside it.
- **Python 3.10 or later**. Run `python pluginconverter.pyz --help` for the portable command line.
- **Source**. `pluginconverter-source.zip` includes the build tools, documentation and synthetic tests.

Compare your download with `SHA256SUMS.txt`. In PowerShell, run `Get-FileHash .\pluginconverter-0.1.0-windows-x64.zip -Algorithm SHA256`.

## Before using a converted project

Keep the original and verify the new copy in FL Studio. Check missing plugins, routing, automated passages and a reference render. A preset export leaves the CLAP instance in place. FL Studio playback and automation migration remain unverified. The Windows package was tested locally. Native macOS and Linux behavior still needs independent validation.
