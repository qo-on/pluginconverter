# pluginconverter conversion architecture

Version 1.0.0 keeps one verified change set behind the Windows desktop window, the macOS app, drag-and-drop and the CLI. It handles two kinds of conflict. Same-format path and version repairs relink VST3, VST2, CLAP and AU instances using a matching identity without changing the format or saved state; a version repair is a relink to an installed copy with the same class ID, and the saved version is only a hint. Instances whose saved format is not installed can be ported to an installed format of the same plugin: CLAP and AU to VST3, VST3 to CLAP, and VST3 to AU on macOS arm64 when the AU probe round-trip succeeds. VST3 to VST2 is not offered, and VST2 remains a same-format source for path repair only. There is no per-plugin allow-list.

On Windows x64 the packaged `pluginconverter.exe` desktop app, silent drag-and-drop and the CLI share the same change set. A dropped FLP, FST or ZIP triggers a fresh scan, converts each instance whose installed target can be identified and verified, and repairs exact paths in the same new copy. Double-clicking the EXE opens the review window with a checkmark per instance, so the same conversions and repairs can be reviewed and selected individually. The `--menu` text mode offers conversion, read-only review, path repair, preset export and manual substitution separately. The explicit CLI command `convert` uses the same policy as a drop; `relink` repairs same-format paths without converting unless its opt-in `--convert-saturn` or `--replace-with` option is used. Standalone preset export leaves the original instance in place. Explicit `--replace-with` substitutions use the replacement's settings and retain the receiving slot's host fields.

On macOS arm64 the packaged `pluginconverter.app` provides the same review window and policy. Dropping `.flp`, `.fst` or `.zip` onto the app icon is a silent convert-and-quit flow; launching the app manually opens the review window. The portable CLI and source run on both platforms.

Directions verified on Windows x64: CLAP → VST3, AU → VST3 and VST3 → CLAP. On macOS arm64 the same probe-based directions are implemented and have native arm64 round-trip tests in the macOS CI test job (tests/test_macos_native.py; the Audio Unit check skips where the runner exposes no system Audio Unit), verification pending. VST3 → AU is macOS arm64 only and offered only when the AU probe ClassInfo state round-trip succeeds at runtime (fail closed); it is not claimed as verified. VST3 → AU is not offered on Windows. Not offered: VST3 → VST2, CLAP → AU, AU → CLAP, AUv3, AAX and LV2.

Inspection and planning can cover several FLP files in one ZIP. Relinking and preset export each require exactly one FLP, either standalone or in a ZIP.

## Directions and platforms

| Direction | Windows x64 | macOS arm64 |
| --- | --- | --- |
| CLAP → VST3 | Verified | Implemented; native arm64 round-trip test in the macOS CI test job, verification pending |
| AU → VST3 | Verified | Implemented; native arm64 probe round-trip test in the macOS CI test job, verification pending |
| VST3 → CLAP | Verified | Implemented; native arm64 round-trip test in the macOS CI test job, verification pending |
| VST3 → AU | Not offered | Conditional: offered only when the AU probe ClassInfo state round-trip succeeds at runtime (fail closed); native arm64 round-trip test in the macOS CI test job, verification pending |
| VST3 → VST2 | Not offered | Not offered |

"Verified" on Windows x64 means the direction ships with installed-plugin readback or offline adapter checks and was exercised there. It covers the state transfer, not audio equivalence.

Same-format path repair matches the saved identity exactly: the VST3 GUID, the VST2 unique ID plus product and vendor, the case-sensitive CLAP identifier, and the AU component identity (`AU:` stripped from catalog IDs). A pathless AU wrapper (field 55 absent) is identity-addressed and already linked; a pathful AU rewrites field 55 at its real path position (`replace_path` raises when the field is missing). A version repair is a relink to an installed copy with the same class ID; the saved version is only a hint, and a changed class ID stays manual and never triggers automatic state transfer. Only field 55 and the lengths that enclose it change; saved state is not rewritten.

- **Windows x64:** packaged `pluginconverter.exe` (hidden console for drop), installed VST3 and CLAP readback, private isolated desktop for workers, same-format repair, preset export, silent drop and `%LOCALAPPDATA%\pluginconverter\drop.log`.
- **macOS arm64:** packaged `pluginconverter.app` (ad-hoc signed, macOS 11 or later), installed VST3 and CLAP probes, the AU probe for target and readback, same-format repair, silent drop and `~/Library/Logs/pluginconverter/drop.log`.
- **Projects saved on macOS** can be repaired on Windows because the parser reads their saved paths and component identities.

## Auto-port policy

The shared resolver behind the plan, report, relink and missing classifier decides each instance in this order.

Allowed converter directions are `CLAP → VST3`, `AU → VST3` and `VST3 → CLAP`, plus `VST3 → AU` only on macOS arm64 when the AU probe capability is present. A VST2 target is not offered.

1. Same-format exact identity is tried first, counting only targets that are actually installed: `binary_exists` true, a valid local path and a matching role. One installed same-format copy means relink (or `already_linked`). Two or more are ambiguous and the instance is skipped. A same-format copy with a different identity is never an automatic candidate.
2. Otherwise the resolver collects installed other-format copies of the same product that have a registered direction (generic probe or offline adapter), a local binary and a proven identity. Identity proof comes from VST3 `moduleinfo` metadata, AU `Info.plist` component entries or an FL Studio database stub, with normalized vendor, product name and role; AU matching uses normalized product name, role and uniqueness because its vendor field is the manufacturer FourCC. Candidates are deduplicated by `(format, path, id)`. Zero candidates leave the instance blocked (`no_name_match`, or `blocked_unverified_identity` when only unverified entries exist). Exactly one verified candidate in total is converted with the matching verification: installed-plugin readback for VST3, CLAP and AU probes, or an offline preset adapter for the Saturn 2 and Pro-Q 4 CLAP layouts. The Auto-Tune Pro embedding is opt-in and is not part of the automatic policy. Two or more candidates are skipped as ambiguous: the reason is `Multiple installed CLAP candidates.` when they share one format, and for example `Multiple installed formats: AU, CLAP` across formats. No format preference is applied. There is no fall-through to another candidate after a state failure.
3. An explicit request (`--to-format`) is binding; the review window shows the resolver's proposal for each instance and lets you tick or untick it. A requested target format restricts candidates to that format; when the requested format equals the source format, the same-format exact relink path applies; otherwise only cross-format verified candidates of that format are considered. An explicit target that differs from the source format overrides same-format-first.
4. VST2 sources never convert to VST3 (unsupported direction). AU sources convert to installed VST3 through the existing AU state parsing and VST3 readback; CLAP sources convert to VST3.
5. Version hints are informational only and never gate a decision.

Operation names are `clap_to_vst3`, `au_to_vst3`, `vst3_to_clap`, `vst3_to_au` and `relink_path`. Target wrapper format, identifier and role are validated on write. Reviewed options are compared by a stable option key (mode, normalized binary path, target format, class ID), so decision fields added around the option do not break review; revalidation uses the explicit target format and never silently resolves to another format.

## Probes and state transfers

### Binary resolution and architecture checks

`probe_bundle.py` resolves the loadable binary inside a plugin bundle. On Windows it returns `Contents/x86_64-win/<name>`; on macOS it returns `Contents/MacOS/<CFBundleExecutable>` from the bundle's `Info.plist` (read with `plistlib`, falling back to the bundle stem). It validates an existing local absolute path. `macho_slices(path)` reads thin Mach-O headers (`0xFEEDFACF` with cputype `0x0100000C` for arm64 or `0x01000007` for x86_64) and fat headers (`0xCAFEBABE`); `check_arch(path, 'arm64')` rejects bundles without an arm64 slice. The helpers are pure and testable on Windows with synthetic bytes.

### CLAP probe

`clap_probe.py` uses the standard library `ctypes` only. It loads a `.clap` DLL on Windows or a Mach-O bundle on macOS, reads the exported `clap_entry` const struct, calls `entry.init(path)`, gets the `clap.plugin-factory`, matches the descriptor id exactly and then casefold using the descriptor's bytes, creates and initialises the plugin, and gets the `clap.state` extension. State is loaded from bytes through a `clap_istream` and saved into a growing buffer through a `clap_ostream` with a 64 MiB cap. Stream errors are checked, callbacks and structs are kept alive, and the minimal host answers `get_extension` with NULL, counts the restart and process requests, and drains the `request_callback` flag through `on_main_thread` before save. Destroy and deinit run in `finally`.

The probe runs in a child process with a 20 second timeout. `--clap-worker` takes length-prefixed JSON plus raw state and returns `{ok, plugin_id, name, vendor, version, entry_version, state_in_len, state_out_len, exact_match, diff, error, elapsed_ms}` plus the saved bytes. The parent `clap_readback` validates the response framing and returns the saved state; `clap_transfer` performs the exact comparison. `clap_probe.descriptors` can list descriptors, but the scanner does not call it: CLAP IDs come from the FL Studio database stub or the saved wrapper.

### VST3 to CLAP state transfer

The VST3 source state is read from the component section (key 3), controller section (key 2) and parameter section (key 4), or from an embedded VST3 preset matched by class ID. Candidate CLAP streams are, in order: the component bytes with the JUCE VST3 private trailer stripped, the raw component bytes, and registered adapter candidates (for example the inverse FabFilter merge). Non-empty controller data without a registered adapter is rejected before probing. The target CLAP is loaded with `clap_readback` and saved; the saved bytes must equal the candidate, or an adapter must reach its fixed point. A mismatch skips the instance.

The CLAP wrapper keeps host fields below 50, sets field 50 to `struct.pack('<4I', 12 for a generator else 11, 0, 0, 0)`, field 53 to 4 zero bytes followed by the state, field 54 to the name, field 55 to the `.clap` path, field 56 to the vendor and field 58 to the CLAP id. Fields 51, 52 and 57 are dropped. The keyset `{50, 53, 54, 55, 56, 58}` is validated on write.

JUCE VST3 trailer normalization: VST3 `getState` appends 8 zero bytes, private data, an int64 size and the `JUCEPrivateData` magic; VST3 `setState` strips it. The transfer strips that trailer before using the component bytes as a CLAP stream and handles the optional `JUCE_VST3_CAN_REPLACE_VST2` wrapping.

### VST3 to AU on macOS arm64

VST3 → AU is macOS arm64 only and fails closed. `au_probe.py` uses `ctypes` with CoreFoundation and AudioToolbox: `AudioComponentFindNext`, `AudioComponentInstanceNew`, `AudioUnitGetProperty`, `AudioUnitSetProperty` and `AudioComponentInstanceDispose`, with `kAudioUnitProperty_ClassInfo = 0` on the Global scope, element 0. The template-driven transfer reads the ClassInfo property list, replaces the payload under the key `jucePluginState` of a JUCE AU (or `data` otherwise) with the VST3 component bytes after stripping the JUCE 8 VST3 private trailer (8 zero bytes + private data + int64 size + `JUCEPrivateData`, with optional `JUCE_VST3_CAN_REPLACE_VST2` handling), sets the property, reads it back, serializes the plist and extracts the payload again with the same rule. Only exact equality accepts the transfer.

The AU wrapper gets field 53 = `struct.pack('<IQ', 0, len(plist)) + plist` and the keyset `{50, 52, 53, 54}`; fields 55, 56, 57 and 58 are absent from the converted wrapper. Field 52 must match the plist: `struct.pack('<4I', manufacturer, type, subtype, 0)` with big-endian FourCC integers. Field 50 kind is 10 iff the type is `aumu`, otherwise 9. The probe and transfer run only on macOS arm64; Windows never performs this path. The direction is offered only when the runtime round-trip succeeds; a native arm64 round-trip test (tests/test_macos_native.py: compiled CLAP fixture and, when the runner registers one, a built-in CoreAudio Audio Unit) runs in the macOS CI test job (the built-in Audio Unit check skips where the runner exposes none) and its verification is pending.

AU target discovery reads the Components roots and `Info.plist` entries with type in `{aufx, aumf, aumu}`. Role is derived (`aumu` → Generators, `aufx`/`aumf` → Effects), and a candidate needs a normalized product name (vendor prefix stripped), matching role, uniqueness and an arm64 executable slice. The AU vendor is the manufacturer FourCC and is never compared to the VST3 vendor name.

AU source and relink: `EXACT` includes the AU component identity, `catalog_id` strips the `AU:` prefix, and local paths accept `.component` bundles. A pathless AU is already linked; a pathful AU rewrites field 55 at its real path position in `replace_path`.

### VST3 to VST2

Not offered. VST2 remains a same-format source for path repair only. No VST2 target writer, probe or suffix ships in 1.0.0.

### macOS probes and capability matrix

| Capability | Windows x64 | macOS arm64 |
| --- | --- | --- |
| VST3 probe (installed VST3 readback) | Yes | Yes, targeted; macOS CI test job runs the native probe suite, verification pending |
| CLAP probe (installed CLAP readback) | Yes | Yes, targeted; macOS CI test job compiles tests/native/clap_fixture.c and runs the round-trip, verification pending |
| AU readback and VST3 → AU target | No | Runtime-gated: only when the AU probe ClassInfo round-trip succeeds; macOS CI test job runs the built-in Audio Unit ClassInfo round-trip when the runner exposes one (skipped otherwise), verification pending |
| Same-format repair (VST3, VST2, CLAP, AU component) | Yes | Yes |

Platform capability (`win32` x64 or `darwin` arm64) replaces the earlier platform guard in `preset_transfer` and `vst3_probe`. The GUI takes `readback_available` from the plan (or calls `pluginconverter.readback_available()`) and passes it to `gui_model.build_jobs`, which blocks probe conversions when readback is unavailable.

## Verified transfers in 1.0.0

For generic transfers, the converter checks each saved instance against the local catalog of installed targets. There is no per-plugin allow-list; the Saturn 2 and Pro-Q 4 adapters are optional shortcuts, not the scope of support. It can identify a class using an FL Studio database record or a VST3 bundle with suitable class and role metadata. It never uses a project-supplied path to choose the binary for readback. Recognized embedded VST3 presets carry an additional class ID. The converter checks the chunk directory and compares the saved component and controller streams with the installed plugin's response. An ambiguous identity, malformed preset, timeout or failed comparison leaves the source instance unchanged.

The two offline CLAP adapters reconstruct the original saved data from the new VST3 component and controller sections before writing; the optional Auto-Tune embedding keeps both observed version chunks in the VST3 copy. All require a matching installed class. FL Studio playback, automation and save/reopen behavior need separate verification.

The [Pro-Q 4 test project](https://github.com/dawhubapp/flpdiff/blob/main/tests/corpus/re_base/fl25/clap_one_proq4.flp) contains 600 `FFBS` values followed by an `FQ4p` version 3 controller. The Windows VST3 returned the component bytes unchanged. Its controller renamed the instance label. The converter keeps the original label and metadata. The tested parameter table has 600 sequential IDs followed by 137 IDs starting at `0x40000000`.

The [FL Studio 25 AU example](https://github.com/DutchPuma/DAWScanner/blob/6371bf3b7490bc7760b86b3e0656b0d7ee197a19/testflp/puma%20-%20ready.flp) contains five Auto-Tune Pro Audio Units with no path or vendor fields. Each field 52 matches the manufacturer, type, subtype and zero padding from the length-prefixed Apple property list in field 53. The reader checks both descriptions and extracts the [JUCE processor state](https://github.com/juce-framework/JUCE/blob/8.0.8/modules/juce_audio_plugin_client/juce_audio_plugin_client_AU_1.mm#L826-L918). In the Windows test, Auto-Tune Pro returned one of two saved version chunks. The exact-state check rejects this conversion. The separate `--embed-autotune` option keeps both chunks in the VST3 copy with the observed 113 IDs. This does not prove that the installed VST3 restores both versions.

On a Windows drop, in menu option 1 or with `--try-installed`, a child process opens the locally indexed VST3 or CLAP class when required, sets the source state, reads it back and, for VST3, enumerates the controller's parameter IDs. The process has a 20-second timeout and runs without a visible window, on a private isolated desktop for VST3 workers. It runs native code with the user's privileges. Use only trusted projects and plugins. The converter accepts identical processor bytes, allowing the [JUCE VST3 private trailer](https://github.com/juce-framework/JUCE/blob/8.0.8/modules/juce_audio_plugin_client/juce_audio_plugin_client_VST3.cpp#L2897-L2983) for the supported unbypassed layouts. Split FabFilter states must reproduce both streams. Failure leaves the instance unchanged. There is no automatic fallback to a default preset. State readback is not an audio-equivalence test.

## Review window, permission and logs

The review window rows are format-aware: `Convert to VST3 + readback test` (or CLAP / AU), `Convert to VST3 (offline preset adapter)`, `Repair path`, `Already linked`, `Needs readback` and `Preset only`. The details pane shows full source and destination paths, the saved and installed versions, `Installed version differs` when they differ, the operation, the verification and the installed formats.

The checkbox `Run installed plugins to verify saved settings (trusted projects only)` is on by default. With it unticked the app passes `try_installed=False`: ticked probe conversions that require readback are left out of the write, the status line shows `Probe conversions are off: tick the checkbox to enable them.` when probe rows exist, and path repairs and offline preset adapters still run. Unticking is not a save-blocking error. The CLI keeps the explicit `--try-installed` option, and drag-and-drop passes `try_installed=True`. The window copy is English only.

`gui_theme.py` supplies the dark palette, row tags and a high-contrast fallback to the native theme; macOS opens folders with `open`.

Drop logs are written to `%LOCALAPPDATA%\pluginconverter\drop.log` on Windows (packaged EXE on a project drop only) and to `~/Library/Logs/pluginconverter/drop.log` on macOS. Each entry is a timestamped block with the input, output, progress, missing counts, errors and an `OK` or `FAILED` result. Windows drop prints `Missing plugins: N` lines when plugins are missing and never opens a dialog.

## Silent drop

On Windows the PyInstaller build uses `--console --hide-console hide-early` so a drop shows no console. `--menu` and the Tk-unavailable fallback call `_show_console_if_hidden()`. Readback workers run with `CREATE_NO_WINDOW`; on a frozen Windows build `worker_desktop.py` starts them on a private isolated desktop (`CreateDesktopW`, `CreateProcessW` with `STARTUPINFO.lpDesktop` and inheritable stdio handles, `CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT`, a 20 second wait then `TerminateProcess`, and the desktop closed in `finally`). A failure raises and the instance is skipped; there is no visible fallback. The desktop is not a security boundary.

`output_suffix(target_formats)` names the copy: ` - VST3`, ` - CLAP` or ` - AU` for a single target, ` - converted` for mixed targets, ` - relinked` for path-only changes and ` - replacements` for manual templates. A drop writes a copy whenever any relink or conversion applies, including path-only repairs. When nothing can be changed it prints `No compatible changes. No copy created.` and creates no copy.

On macOS arm64, `macos_app.py` registers `::tk::mac::OpenDocument`, `ReopenApplication`, `Quit` and the `OpenDocuments` alias immediately after creating a hidden Tk root, before slow imports, so a Finder drop is handled before the review window appears. A cold drop converts silently and quits. A drop that arrives while the review window is empty and untouched closes that window and continues silently; a drop while a project is open runs silently in the background and updates the status line without replacing the open project's ticks. Worker flags (`--vst3-worker`, `--clap-worker`, `--au-worker`) are dispatched before argparse and Tk. `--version`, `--licenses`, `--help` and `--self-test` work on the inner binary. macOS cannot isolate plugin-own dialogs during silent readback.

## Missing classifier and plan v2

Plan reports are version 2. Top level: the existing keys plus `plan_version: 2`, `tool_version` (equal to `VERSION`), `readback_available`, a `missing` list and `missing_count` (sum of counts). No timestamps are written. Jobs keep their existing keys and add flat fields: `action` (`convert`, `relink`, `already_linked` or `blocked`), `target_format`, `target_identity` (`{kind: vst3_guid, vst2_id, clap_id or au_component, value}` or null), `operation`, `verification` (`installed_plugin_readback`, `offline_preset_adapter`, `path_only` or `none`), `requires_readback`, `missing`, `installed_formats`, `installed_candidates` (`[{format, binary_path, plugin_id}]`), `saved_version_hint`, `installed_version`, `version_diff` and `version_source` (`{saved, installed}`). Jobs carry no nested decision sidecar. Report records carry the `resolve` sidecar at `wrapper['resolve']` with the auto decision, identity evidence, readback, verification and installed formats.

`MissingPlugin` items have the shape `{name, source_format, category: missing|not_converted, reason, count, formats, event_indices, source_paths}`. A category is `missing` iff `installed_formats` is empty and the status is not in `{multiple_projects, target_format_not_selected}`. The plan `missing` snapshot covers blocked statuses; `job.missing` is a boolean.

`still_missing(plan, receipt)` in `gui_model` starts from `plan['missing']` and merges receipt instances: changed and already linked entries are omitted; skipped entries become `not_converted`; unresolved entries are `not_converted` when `installed_formats` is non-empty and `missing` otherwise. Reports from version 1 fall back to deriving groups from jobs. `warning_lines(groups, missing_limit=10, unchanged_limit=4)` renders the two sections with caps.

After saving in the opened review window, the app shows one modal: `showwarning('Some plugins are still missing', body)` when a `missing` category exists, with the applicable sections `Still missing outright (not installed in any format)` and `Installed but left unchanged (not missing)` and the footer `The copy keeps these plugins as they were. Install the missing plugins, then run the converter again on the original project. Check sound, automation and routing in FL Studio.` Otherwise it shows `showinfo('New copy saved', body)`. Silent drop never opens a dialog.

Receipts list `instances[]` for every recognized wrapper on all return paths, including the early no-change return with `copy: None`: `event_index`, `project_entry`, `source_plugin`, `source_format`, `source_path`, `outcome` (`changed`, `already_linked`, `skipped` or `unresolved`), `operation`, `reason`, `target_format`, `installed_formats`, `installed_candidates`, `saved_version_hint`, `installed_version`, `version_diff` and `version_source`, plus `before` and `after` where changed.

## Version hints

`_saved_version_hint`, `_normalize_version` and `version_pair` produce informational hints. The saved version comes from the Waves XML `PluginVersion` or the path basename; the installed version comes from the catalog `plugin_version` passed through target candidates or from the basename. `version_diff` and `version_source` record whether and where the values differ. Hints never gate a decision and are not part of option equality. The details pane shows `Saved version`, `Installed version` and `Installed version differs`.

## Reading FL Studio projects

pluginconverter checks chunk boundaries and requires one `FLhd` header, one `FLdt` data chunk and a byte-identical event round trip before writing. If event parsing fails, inspection can still report strings in ASCII or ASCII characters encoded as UTF-16LE. A string match alone never authorizes an edit.

Event tags 0 through 63 carry one byte, 64 through 127 carry two and 128 through 191 carry four. Higher tags use a variable-length unsigned byte count. The writer preserves the original length encoding when the payload size stays the same and leaves unknown events intact.

The reader recognizes `201, 212, [203], [155, 128, 41], 213`. Tag 201 names Fruity Wrapper in UTF-16LE. Tag 213 contains the version and a series of fields with little-endian 32-bit keys and 64-bit lengths. Version 12 requires a state field. Version 8 support is limited to identity records without saved state.

| Wrapper field | Meaning in the supported layouts |
| --- | --- |
| 50 | Effect and generator class pairs for VST2 (3/4), VST3 (7/8), AU (9/10) and CLAP (11/12) |
| 51 | VST2 four-byte ID, stored little-endian; zero or absent for AU and CLAP |
| 52 | VST3 class ID in little-endian GUID form or AU component description |
| 53 | Saved plugin state (AU: 12-byte header plus plist; CLAP: 4 zero bytes plus state) |
| 54, 55, 56 | Display name, UTF-8 plugin path and vendor |
| 58 | CLAP identifier |

The parser skips wrappers with missing required fields, duplicate keys, invalid lengths or unsupported layouts. For recognized wrappers, it reads the path only from field 55. A pathless AU uses its component identity for reporting as `AU:` plus the component identity. The parser reports mixer locations when the wrapper header agrees with the insert sequence and the following slot event. These hints help locate effects in FL Studio and never determine which records change.

The AU wrapper rules are: mandatory `{50, 54}` with 52 effectively mandatory; 51 absent or four zero bytes; 57 and 58 forbidden; kind 10 iff `aumu`; state field 53 is `struct.pack('<IQ', 0, len(state) - 12) + plist`. The parser requires the CLAP wrapper keyset `{50, 53, 54, 55, 56, 58}` (58 present, 51 and 52 rejected) and the VST3 wrapper requires 52 and rejects 51 and 58. Produced conversion wrappers never include field 57.

## Matching installed plugins

The scanner reads standard plugin folders, optional search roots and FL Studio database metadata. A VST3 bundle can expose several classes. The scanner records each path and class separately and excludes explicit controller classes. It can also read Audio Unit component identities from `Info.plist`. CLAP IDs come from the FL Studio database stub or the saved wrapper; a `.clap` file without database metadata is recorded by filename only. Some formats provide only filenames.

The converter compares VST3 class IDs as canonical UUIDs. VST2 requires a unique ID plus matching product and vendor. CLAP identifiers are case-sensitive. The automatic writer requires a single exact match and a locally present binary. The Windows console can separately confirm a single unindexed, same-format VST3 or CLAP filename. This retains the original identifier and records the match as unverified. Neither method verifies licensing or loading.

The scanner checks installed identities against FL database presets and reports native FL effects and generators separately. It reads no plugin code. Bundle metadata and database entries are combined by path and identity. A simulated move test used 57 installed database identities and synthetic saved-state wrappers. Every original wrapper payload was recoverable by restoring the original path. This verifies the file transformation only.

### Shared WaveShell installations

The six Waves instances shared WaveShell 17.1. A shell filename cannot identify an individual product. For the supported layout, pluginconverter checks the bounds of the `XPst` payload in field 53 and reads its version 3 `PresetChunkXMLTree` header. The product code must agree with both the component header and the VST3 class ID. If the catalog lacks a matching class, the installed product bundle can still identify the shell path on Windows: `waves_bundle_names` lists installed product bundles in the `Waves\Plug-Ins V*` folders under `Program Files` (memoized by folder mtimes), and `waves_shell_repair_path` returns the installed shell only when the installation path is a local file with a `.vst3` suffix, the role agrees and the product matches a bundle name (with Mono/Stereo stem aliases). Multiple distinct installed shells fail closed. The synthesized candidate has `identity_match` `waves_product_file`, `identity_source` `waves_bundle` and `identity_verified` false, and is admitted only for path repair, never for cross-format conversion. A product missing from the installed shell stays unchanged, and the report names the installed shell and the products it contains.

## Verifying a project copy

The default path relink changes only field 55 and the lengths that enclose it; a pathful AU rewrites field 55 at its real path position. It reparses the output, compares every untouched event and verifies that restoring each old path reproduces the original wrapper payload. If no eligible paths change, it creates no copy. On a drop, any relink or conversion writes a copy, including path-only changes marked ` - relinked`; the no-copy rule applies only when nothing can be changed.

Writer validation requires replacement keys to be a subset of the wrapper event indices, the replacement tag to be 213 and the source wrapper version to be 12. The record format, identifier and role must equal the expected target, and every field must be within the format's allowed set: VST3 `{50, 52, 53, 54, 55, 56}`, CLAP `{50, 53, 54, 55, 56, 58}`, AU `{50, 52, 53, 54, 55, 56}`, plus host fields below 50. Field 50 has a zero tail, and state framing is re-validated: `flp.au_state` for AU, 4 zero bytes for CLAP and VST3 preset sections for VST3. Unrelated events stay byte-equal and the `FLdt` length changes only with the body size. The copy is built in memory, reparsed and written atomically; no partial output is produced.

pluginconverter stages the copy beside the destination and checks for source changes before publishing. ZIP inspection reads only directory metadata for companion files. During copying, pluginconverter streams the members, verifies their uncompressed contents and preserves member order, duplicate names and the archive comment. It refuses to overwrite an existing destination. Windows uses a rename to publish the copy; other platforms use a hard link, and the test suite exercises that path on the ubuntu-latest CI job.

## Saturn 2 preset export

The exporter checks the CLAP identifier, vendor and product name. It accepts an `FFBS` version 1 block with 951 finite little-endian floating-point values followed by an `FS2a` version 3 controller section with recognized `CuSV` metadata. An unknown layout or a non-finite value stops export.

The VST3 preset stores the component and controller data in `Comp` and `Cont` chunks with `FFpr` and `FFed` trailers. The experimental `.ffp` export copies only the values into an `FS2a` version 4 factory template with an empty `CuSV` section. Only the VST3 preset has been load-tested.

### What the audio test established

On Windows, Pedalboard 0.9.26 ran four fresh Saturn 2 VST3 instances in the order default, imported, imported, default. Each processed the same seeded stereo noise for 96,000 frames at 48 kHz in 512-frame blocks. Both imported instances returned all 4,015 preset bytes unchanged after rendering.

Output RMS rose from about 0.09522 at the default setting to 0.36697 after import. The maximum sample difference between the two imported renders was below 0.00004. The plugin accepted the preset and changed its audio output. Host parameter readouts were unreliable. Without a source CLAP render, the test cannot establish audio equivalence across formats.

## Windows test with path relinking only

An FL Studio 26.1.4.5356 project contained 4,969 events and 12 recognized Fruity Wrapper records. Parsing and rewriting the event stream without edits reproduced every byte. The records referenced six distinct plugin paths. Nine instances used macOS paths and three used Windows paths.

| Plugins | Instances | Result with the test catalog |
| --- | --- | --- |
| Auto-Key and Ozone 12 | 2 | Relinked to local VST3 installations with matching class IDs |
| Auto-Tune Pro and Fresh Air | 3 | Already matched the local VST3 paths |
| Waves Tune Real-Time, AudioTrack and Sibilance | 6 | Two of each product, all missing matching VST3 classes |
| FabFilter Saturn 2 | 1 | Exported a VST3 preset separately and retained the CLAP instance |

A second inspection with the same catalog found five matching VST3 paths and six unresolved Waves instances. Reversing the two path edits restored the original event stream byte for byte. All 12 saved states and all 25 audio files (24 WAVs and one MP3) matched the source. FL Studio playback was not tested.

## Experimental in-project replacement

The installed Windows Saturn 2.1.3 VST3 controller returned 1,088 parameter IDs. The first 951 range from 0 through 950. The remaining 137 start at `0x40000000`. A separate test copy uses the matching VST3 class ID, replaces field 58 with field 52 and sets the wrapper type to 7. Field 53 contains the observed 80-byte FL host header, native component and controller bytes in sections 3 and 2, and the counted parameter list in section 4.

Only the Saturn event changed relative to the path-only output. The copy contained 12 VST3 wrappers, zero CLAP references and 25 unchanged assets. Both native state sections matched the tested VST3 preset. All 951 saved values matched the CLAP source byte for byte. Six VST3 instances matched the local catalog and six Waves instances remained unresolved.

The tester confirmed that Saturn 2 VST3 opened in FL Studio. The implementation infers the host envelope from other FL Studio VST3 records. It leaves host automation events untouched. A preset exported from the loaded instance would let us check which values FL Studio restored. Routing, automation, audio equivalence and save/reopen behavior still need separate checks.

## Attribution

The `rain` pixel effect on the website's `pluginconverter` wordmark is adapted from Dubias (https://github.com/Ikaleio/dubias), MIT License, Copyright (c) 2026 xqy2006. The full MIT notice ships with the site at `site/assets/THIRD-PARTY-DUBIAS.txt`, a header note is in `site/assets/site.js`, and the footer of both language pages links the third-party notice. The adaptation keeps the rain math and timing with legibility deviations: a `REST=0.32` floor inside the glyph mask, full-strength ink and no left transparent gradient.
