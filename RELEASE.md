# pluginconverter 1.0.0

Описание релиза на русском ниже · [Инструкция на русском](https://github.com/qo-on/pluginconverter/blob/v1.0.0/README.ru.md)

**Drop one or more trusted FLP, FST or ZIP files onto `pluginconverter.exe`** to convert plugin instances to installed formats of the same plugin and repair verified plugin paths in the same copy. A new copy is written beside the source whenever any relink or conversion applies, including path-only repairs. The drop is silent: no console window, prompts or dialogs. Progress, missing counts and errors go to `%LOCALAPPDATA%\pluginconverter\drop.log`. Originals stay unchanged, and no copy is created when nothing can be changed.

**Double-click the EXE** to open the review window. It lists every plugin instance with a checkmark and a format-aware action. Tick the changes you want, review the saved and installed versions and the installed formats, then press **Convert and save copy** (the button reads `Repair paths and save copy` when the list has only path-repair rows, and `Save copy` otherwise). The checkbox `Run installed plugins to verify saved settings (trusted projects only)` is on by default; unticking it skips probe conversions but keeps path repairs and offline adapters.

Directions: CLAP → VST3, AU → VST3 and VST3 → CLAP are verified on Windows x64. On macOS arm64 the same probe-based directions are implemented and have native arm64 round-trip tests in the macOS CI test job (tests/test_macos_native.py; the Audio Unit check skips where the runner exposes no system Audio Unit), verification pending. VST3 → AU is macOS arm64 only and is offered only when the AU probe state round-trip succeeds at runtime (fail closed); it is not offered on Windows. VST3 → VST2 is not offered. Same-format path and version repairs cover VST3, VST2, CLAP and AU component identity; version repair is a same-class-ID relink to the installed copy, and a changed class ID stays manual.

The automatic mode tries a same-format installed copy first. Otherwise it converts when exactly one installed other-format copy of the same plugin is verified, and skips ambiguous cases with `Multiple installed CLAP candidates.` or `Multiple installed formats: AU, CLAP`. Version hints are informational only. State readback is not an audio-equivalence test. Check sound, automation and routing in FL Studio.

After saving in the review window, a plugin that is missing in every supported format triggers the warning `Some plugins are still missing`; installed-but-unchanged plugins are a separate group and do not trigger it. Silent drop never opens a dialog and logs `Missing plugins: N` lines.

Waves projects often save an older WaveShell than the installed one, for example `WaveShell1-VST3 17.1.vst3` in the project and `WaveShell1-VST3 17.9_x64.vst3` on the PC. Waves keeps the VST3 class ID stable across these versions, so every installed Waves product is relinked to your shell, including when the FL Studio database does not list the product but its installed bundle is on disk. A product that is not in your WaveShell stays unchanged, and the report names the installed shell and the products it contains. Only the WaveShell path changes; the class ID and saved settings stay as they were.

`pluginconverter-1.0.0-macos-arm64.zip` is a packaged Apple Silicon app, ad-hoc signed and not notarized. On first launch, right-click the app and choose Open, or allow it in System Settings > Privacy & Security > Open Anyway. Dropping a project on the app icon converts and quits silently, with the log at `~/Library/Logs/pluginconverter/drop.log`; launching the app manually opens the review window. macOS cannot isolate plugin-own dialogs during silent readback. The macOS artifact is built by the `package-macos` GitHub Actions job on `macos-15`; macOS probe conversions have native arm64 round-trip tests in the macOS CI test job and remain pending verification.

## Downloads

- [Windows x64](https://github.com/qo-on/pluginconverter/releases/download/v1.0.0/pluginconverter-1.0.0-windows-x64.zip). Extract the entire archive. Keep `_internal` beside the unsigned EXE. No separate Python installation is needed.
- [macOS arm64](https://github.com/qo-on/pluginconverter/releases/download/v1.0.0/pluginconverter-1.0.0-macos-arm64.zip). Requires an Apple Silicon Mac and macOS 11 or later. Unzip the archive and move `pluginconverter.app` to Applications. The app is ad-hoc signed and not notarized; on first launch use right-click Open or allow it in System Settings > Privacy & Security > Open Anyway.
- **Source**. [pluginconverter-source.zip](https://github.com/qo-on/pluginconverter/releases/download/v1.0.0/pluginconverter-source.zip) includes the guides in both languages, build scripts and synthetic tests. [Usage and compatibility](https://github.com/qo-on/pluginconverter/blob/v1.0.0/README.md)
- **Portable CLI**. [pluginconverter.pyz](https://github.com/qo-on/pluginconverter/releases/download/v1.0.0/pluginconverter.pyz). Run `python pluginconverter.pyz --help` with Python 3.10 or newer.

Compare the SHA256 hash of a download with `SHA256SUMS.txt`:

```powershell
Get-FileHash .\pluginconverter-1.0.0-windows-x64.zip -Algorithm SHA256
```

```sh
shasum -a 256 pluginconverter-1.0.0-macos-arm64.zip
```

---

# Описание версии 1.0.0 на русском

**Перетащите один или несколько файлов FLP, FST или ZIP из надёжного источника на `pluginconverter.exe`.** Программа преобразует экземпляры плагинов в установленные форматы того же плагина и исправит подтверждённые пути в той же копии. Новая копия записывается рядом с исходником, если применено хотя бы одно преобразование или исправление пути, включая исправление только путей. Перетаскивание проходит тихо: без окна консоли, вопросов и диалогов. Ход работы, количество отсутствующих плагинов и ошибки записываются в `%LOCALAPPDATA%\pluginconverter\drop.log`. Оригиналы не изменяются, а если изменить нечего, копия не создаётся.

**Дважды щёлкните по EXE**, чтобы открыть окно проверки. В нём перечислены все экземпляры плагинов с галочками и действиями для соответствующего формата. Отметьте нужные изменения, посмотрите сохранённую и установленную версии и установленные форматы и нажмите **Convert and save copy** (кнопка называется `Repair paths and save copy`, если в списке только исправления путей, и `Save copy` в остальных случаях). Галочка `Run installed plugins to verify saved settings (trusted projects only)` включена по умолчанию; если её снять, проверочные преобразования пропускаются, но исправление путей и офлайн-адаптеры остаются доступными.

Направления: CLAP → VST3, AU → VST3 и VST3 → CLAP проверены в Windows x64. В macOS arm64 те же направления по пробам реализованы и имеют нативные круговые проверки на arm64 в задании CI macOS (tests/test_macos_native.py; проверка Audio Unit пропускается, если на раннере нет системного Audio Unit), проверка ожидается. VST3 → AU доступен только в macOS arm64 и предлагается только если круговая проверка состояния через AU-пробу проходит во время работы (при ошибке экземпляр остаётся без изменений); в Windows он не предлагается. VST3 → VST2 не предлагается. Исправление путей и версий без смены формата охватывает VST3, VST2, CLAP и идентификатор компонента AU; исправление версии - это привязка к установленной копии с тем же идентификатором класса, а изменённый идентификатор класса остаётся ручным случаем.

Автоматический режим сначала выбирает установленную копию в том же формате. Иначе он преобразует, когда подтверждён ровно один установленный кандидат в другом формате, а неоднозначные случаи пропускает (`Multiple installed CLAP candidates.` или `Multiple installed formats: AU, CLAP`). Подсказки о версии носят информационный характер. Проверка чтением состояния не является проверкой совпадения звучания. Проверьте звук, автоматизацию и маршрутизацию в FL Studio.

Если плагина нет ни в одном поддерживаемом формате, после сохранения в окне проверки появляется предупреждение `Some plugins are still missing`; установленные, но оставленные без изменений плагины выделены в отдельную группу и предупреждение не вызывают. При тихом перетаскивании количество отсутствующих плагинов пишется в журнал (`Missing plugins: N`), диалог не открывается.

В проектах Waves часто сохранена более старая версия WaveShell, чем установленная: например, `WaveShell1-VST3 17.1.vst3` в проекте и `WaveShell1-VST3 17.9_x64.vst3` на компьютере. Waves сохраняет идентификатор класса VST3 между этими версиями, поэтому каждый установленный продукт Waves привязывается к вашей версии WaveShell, в том числе когда база FL Studio не перечисляет продукт, но его установленный пакет есть на диске. Если продукта нет в WaveShell, он остаётся без изменений, а отчёт показывает установленный WaveShell и список его продуктов. Меняется только путь WaveShell; идентификатор класса и сохранённые настройки остаются как были.

`pluginconverter-1.0.0-macos-arm64.zip` - упакованное приложение для Apple Silicon, подписанное ad-hoc и не нотаризованное. При первом запуске щёлкните по приложению правой кнопкой и выберите «Открыть» либо разрешите его в «Системные настройки» > «Конфиденциальность и безопасность» > «Всё равно открыть». Перетаскивание проекта на значок приложения выполняется молча и завершается выходом, журнал пишется в `~/Library/Logs/pluginconverter/drop.log`; обычный запуск открывает окно проверки. macOS не позволяет изолировать собственные диалоги плагинов при тихой проверке чтением. Сборка macOS создаётся задачей GitHub Actions `package-macos` на `macos-15`; у преобразований по пробам есть нативные круговые проверки на arm64 в задании CI macOS, их проверка пока не завершена.

## Что скачать

- [Windows x64](https://github.com/qo-on/pluginconverter/releases/download/v1.0.0/pluginconverter-1.0.0-windows-x64.zip). Полностью распакуйте архив. Оставьте папку `_internal` рядом с EXE. У программы нет цифровой подписи. Отдельно устанавливать Python не нужно.
- [macOS arm64](https://github.com/qo-on/pluginconverter/releases/download/v1.0.0/pluginconverter-1.0.0-macos-arm64.zip). Нужны Apple Silicon и macOS 11 или новее. Распакуйте архив и переместите `pluginconverter.app` в «Программы». Приложение подписано ad-hoc и не нотаризовано; при первом запуске щёлкните правой кнопкой и выберите «Открыть» либо разрешите его в «Системные настройки» > «Конфиденциальность и безопасность» > «Всё равно открыть».
- **Исходный код**. [pluginconverter-source.zip](https://github.com/qo-on/pluginconverter/releases/download/v1.0.0/pluginconverter-source.zip): инструкции на обоих языках, скрипты сборки и синтетические тесты. [Инструкция и совместимость](https://github.com/qo-on/pluginconverter/blob/v1.0.0/README.ru.md)
- **Портативная версия для командной строки**. [pluginconverter.pyz](https://github.com/qo-on/pluginconverter/releases/download/v1.0.0/pluginconverter.pyz). Выполните `python pluginconverter.pyz --help` с Python 3.10 или новее.

Сравните хеш SHA256 загрузки с `SHA256SUMS.txt`:

```powershell
Get-FileHash .\pluginconverter-1.0.0-windows-x64.zip -Algorithm SHA256
```

```sh
shasum -a 256 pluginconverter-1.0.0-macos-arm64.zip
```
