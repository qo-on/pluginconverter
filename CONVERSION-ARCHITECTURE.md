# pluginconverter conversion architecture

Version 0.5.1 keeps one verified change set behind the Windows desktop window, drag-and-drop and CLI. It handles two kinds of conflict. Same-format path and version repairs relink VST3, VST2 and CLAP instances using a matching identity without changing the format or saved state. CLAP and AU instances with a suitable installed VST3 can also be converted to VST3; that format direction is one-way. There is no per-plugin allow-list. A dropped FLP, FST or ZIP triggers a fresh scan, converts each instance whose installed VST3 can be identified and verified, and repairs exact same-format paths in the same new copy. Double-clicking the EXE opens a window with a checkmark per instance, so the same conversions and path repairs can be reviewed and selected individually. The `--menu` text mode offers conversion, read-only review, path repair, preset export and manual substitution separately. The explicit CLI command `convert` uses the drop behaviour. `relink` repairs same-format paths without converting. Standalone preset export leaves the original instance in place. Explicit `--replace-with` substitutions use the replacement's settings and retain the receiving slot's host fields.

The portable CLI and source run on macOS for inspection, planning and same-format path repair. There is no packaged macOS desktop app. Installed VST3 readback and generic CLAP or AU conversion require Windows x64. Projects saved on macOS can be repaired on Windows because the parser reads their saved paths and component identities.

Inspection and planning can cover several FLP files in one ZIP. Relinking and preset export each require exactly one FLP, either standalone or in a ZIP.

## Preset transfer in 0.5.1

For generic transfers, the converter checks each saved instance against the local VST3 catalog. This generic path has no per-plugin allow-list; the Saturn 2 and Pro-Q 4 adapters are optional shortcuts, not the scope of support. It can identify a class using an FL Studio database record or a VST3 bundle with suitable class and role metadata. It never uses a project-supplied path to choose the binary for readback. Recognized embedded VST3 presets carry an additional class ID. The converter checks the chunk directory and compares the saved component and controller streams with the installed plugin's response. An ambiguous identity, malformed preset, timeout or failed comparison leaves the source instance unchanged.

The two offline CLAP adapters reconstruct the original saved data from the new VST3 component and controller sections before writing. Both require a matching installed class. FL Studio playback, automation and save/reopen behavior need separate verification.

The [Pro-Q 4 test project](https://github.com/dawhubapp/flpdiff/blob/main/tests/corpus/re_base/fl25/clap_one_proq4.flp) contains 600 `FFBS` values followed by an `FQ4p` version 3 controller. The Windows VST3 returned the component bytes unchanged. Its controller renamed the instance label. The converter keeps the original label and metadata. The tested parameter table has 600 sequential IDs followed by 137 IDs starting at `0x40000000`.

The [FL Studio 25 AU example](https://github.com/DutchPuma/DAWScanner/blob/6371bf3b7490bc7760b86b3e0656b0d7ee197a19/testflp/puma%20-%20ready.flp) contains five Auto-Tune Pro Audio Units with no path or vendor fields. Each field 52 matches the manufacturer, type, subtype and zero padding from the length-prefixed Apple property list in field 53. The reader checks both descriptions and extracts the [JUCE processor state](https://github.com/juce-framework/JUCE/blob/8.0.8/modules/juce_audio_plugin_client/juce_audio_plugin_client_AU_1.mm#L826-L918). In the Windows test, Auto-Tune Pro returned one of two saved version chunks. The exact-state check rejects this conversion. The separate `--embed-autotune` option keeps both chunks in the VST3 copy with the observed 113 IDs. This does not prove that the installed VST3 restores both versions.

On a Windows drop, in menu option 1 or with `--try-installed`, a Windows x64 child process opens the locally indexed VST3 class when required, sets the source state, reads it back and enumerates the controller's parameter IDs. The process has a 20-second timeout. It runs native code with the user's privileges. Use only trusted projects and plugins. The converter accepts identical processor bytes, allowing the [JUCE VST3 private trailer](https://github.com/juce-framework/JUCE/blob/8.0.8/modules/juce_audio_plugin_client/juce_audio_plugin_client_VST3.cpp#L2897-L2983) for the supported unbypassed layouts. Split FabFilter states must reproduce both streams. Failure leaves the instance unchanged. There is no automatic fallback to a default preset.

## Windows test with path relinking only

An FL Studio 26.1.4.5356 project contained 4,969 events and 12 recognized Fruity Wrapper records. Parsing and rewriting the event stream without edits reproduced every byte. The records referenced six distinct plugin paths. Nine instances used macOS paths and three used Windows paths.

| Plugins | Instances | Result with the test catalog |
| --- | --- | --- |
| Auto-Key and Ozone 12 | 2 | Relinked to local VST3 installations with matching class IDs |
| Auto-Tune Pro and Fresh Air | 3 | Already matched the local VST3 paths |
| Waves Tune Real-Time, AudioTrack and Sibilance | 6 | Two of each product, all missing matching VST3 classes |
| FabFilter Saturn 2 | 1 | Exported a VST3 preset separately and retained the CLAP instance |

A second inspection with the same catalog found five matching VST3 paths and six unresolved Waves instances. Reversing the two path edits restored the original event stream byte for byte. All 12 saved states and all 25 audio files (24 WAVs and one MP3) matched the source. FL Studio playback was not tested.

## Reading FL Studio projects

pluginconverter checks chunk boundaries and requires one `FLhd` header, one `FLdt` data chunk and a byte-identical event round trip before writing. If event parsing fails, inspection can still report strings in ASCII or ASCII characters encoded as UTF-16LE. A string match alone never authorizes an edit.

Event tags 0 through 63 carry one byte, 64 through 127 carry two and 128 through 191 carry four. Higher tags use a variable-length unsigned byte count. The writer preserves the original length encoding when the payload size stays the same and leaves unknown events intact.

The reader recognizes `201, 212, [203], [155, 128, 41], 213`. Tag 201 names Fruity Wrapper in UTF-16LE. Tag 213 contains the version and a series of fields with little-endian 32-bit keys and 64-bit lengths. Version 12 requires a state field. Version 8 support is limited to identity records without saved state.

| Wrapper field | Meaning in the supported layouts |
| --- | --- |
| 50 | Effect and generator class pairs for VST2 (3/4), VST3 (7/8), AU (9/10) and CLAP (11/12) |
| 51 | VST2 four-byte ID, stored little-endian |
| 52 | VST3 class ID in little-endian GUID form or AU component description |
| 53 | Saved plugin state |
| 54, 55, 56 | Display name, UTF-8 plugin path and vendor |
| 58 | CLAP identifier |

The parser skips wrappers with missing required fields, duplicate keys, invalid lengths or unsupported layouts. For recognized wrappers, it reads the path only from field 55. A pathless AU uses its component identity for reporting. The parser reports mixer locations when the wrapper header agrees with the insert sequence and the following slot event. These hints help locate effects in FL Studio and never determine which records change.

## Matching installed plugins

The scanner reads standard plugin folders, optional search roots and FL Studio database metadata. A VST3 bundle can expose several classes. The scanner records each path and class separately and excludes explicit controller classes. It can also read Audio Unit component identities. Some formats provide only filenames.

The converter compares VST3 class IDs as canonical UUIDs. VST2 requires a unique ID plus matching product and vendor. CLAP identifiers are case-sensitive. The automatic writer requires a single exact match and a locally present binary. The Windows console can separately confirm a single unindexed, same-format VST3 or CLAP filename. This retains the original identifier and records the match as unverified. Neither method verifies licensing or loading.

The scanner checks installed identities against FL database presets and reports native FL effects and generators separately. It reads no plugin code. Bundle metadata and database entries are combined by path and identity. A simulated move test used 57 installed database identities and synthetic saved-state wrappers. Every original wrapper payload was recoverable by restoring the original path. This verifies the file transformation only.

### Shared WaveShell installations

The six Waves instances shared WaveShell 17.1. A shell filename cannot identify an individual product. For the supported layout, pluginconverter checks the bounds of the `XPst` payload in field 53 and reads its version 3 `PresetChunkXMLTree` header. The product code must agree with both the component header and the VST3 class ID. If the catalog lacks a matching class, install the required product and rescan the destination.

## Verifying a project copy

The default path relink changes only field 55 and the lengths that enclose it. It reparses the output, compares every untouched event and verifies that restoring each old path reproduces the original wrapper payload. If no eligible paths change, it creates no copy.

pluginconverter stages the copy beside the destination and checks for source changes before publishing. ZIP inspection reads only directory metadata for companion files. During copying, pluginconverter streams the members, verifies their uncompressed contents and preserves member order, duplicate names and the archive comment. It refuses to overwrite an existing destination. Windows uses a rename to publish the copy. The POSIX hard-link procedure still needs testing on a POSIX host.

## Saturn 2 preset export

The exporter checks the CLAP identifier, vendor and product name. It accepts an `FFBS` version 1 block with 951 finite little-endian floating-point values followed by an `FS2a` version 3 controller section with recognized `CuSV` metadata. An unknown layout or a non-finite value stops export.

The VST3 preset stores the component and controller data in `Comp` and `Cont` chunks with `FFpr` and `FFed` trailers. The experimental `.ffp` export copies only the values into an `FS2a` version 4 factory template with an empty `CuSV` section. Only the VST3 preset has been load-tested.

### What the audio test established

On Windows, Pedalboard 0.9.26 ran four fresh Saturn 2 VST3 instances in the order default, imported, imported, default. Each processed the same seeded stereo noise for 96,000 frames at 48 kHz in 512-frame blocks. Both imported instances returned all 4,015 preset bytes unchanged after rendering.

Output RMS rose from about 0.09522 at the default setting to 0.36697 after import. The maximum sample difference between the two imported renders was below 0.00004. The plugin accepted the preset and changed its audio output. Host parameter readouts were unreliable. Without a source CLAP render, the test cannot establish audio equivalence across formats.

## Experimental in-project replacement

The installed Windows Saturn 2.1.3 VST3 controller returned 1,088 parameter IDs. The first 951 range from 0 through 950. The remaining 137 start at `0x40000000`. A separate test copy uses the matching VST3 class ID, replaces field 58 with field 52 and sets the wrapper type to 7. Field 53 contains the observed 80-byte FL host header, native component and controller bytes in sections 3 and 2, and the counted parameter list in section 4.

Only the Saturn event changed relative to the path-only output. The copy contained 12 VST3 wrappers, zero CLAP references and 25 unchanged assets. Both native state sections matched the tested VST3 preset. All 951 saved values matched the CLAP source byte for byte. Six VST3 instances matched the local catalog and six Waves instances remained unresolved.

The tester confirmed that Saturn 2 VST3 opened in FL Studio. The implementation infers the host envelope from other FL Studio VST3 records. It leaves host automation events untouched. A preset exported from the loaded instance would let us check which values FL Studio restored. Routing, automation, audio equivalence and save/reopen behavior still need separate checks.
