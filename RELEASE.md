# pluginconverter 0.5.1

Описание релиза на русском ниже · [Инструкция на русском](https://github.com/qo-on/pluginconverter/blob/v0.5.1/README.ru.md)

**Drop one or more trusted FLP, FST or ZIP files onto `pluginconverter.exe`** to convert CLAP and Audio Unit instances to installed VST3 versions and repair verified plugin paths in the same copy. Conversion is universal: any plugin is processed by the same verified path, with no allow-list of brands. Each project gets a fresh scan. The converter saves a ` - VST3` copy beside the original only when an instance can be converted. It asks no questions and never exports separate presets on drop. Originals stay unchanged.

**Double-click the EXE** to open a desktop window listing every external plugin instance with a checkmark. Tick the conversions and path repairs you want, review the full source and destination paths, then press **Convert and save copy**. The text menu remains available with `pluginconverter.exe --menu`.

Waves projects often save an older WaveShell than the one installed, for example `WaveShell1-VST3 17.1.vst3` in the project and `WaveShell1-VST3 17.9_x64.vst3` on the PC. Waves keeps the VST3 class ID stable across these versions, so every installed Waves product is relinked to your shell. A product that is not in your WaveShell stays unchanged, and the report names the installed shell and the products it contains, so it is clear whether the plugin is missing or simply not licensed.

Automatic conversion can run installed VST3 plugins to check saved settings. Use only trusted projects and plugins. Untick the readback option in the window to review without running plugins. The converter can use FL Studio's database or VST3 bundle metadata and recognizes embedded VST3 presets. Ambiguous matches and incompatible settings stay unchanged. Check sound, automation and routing in FL Studio.

## Downloads

- [Windows x64](https://github.com/qo-on/pluginconverter/releases/download/v0.5.1/pluginconverter-0.5.1-windows-x64.zip). Extract the entire archive. Keep `_internal` beside the unsigned EXE. No separate Python installation is needed.
- **Portable CLI**. Run `python pluginconverter.pyz --help` with Python 3.10 or newer.
- **Source**. `pluginconverter-source.zip` includes both guides, build scripts and synthetic tests. [Usage and compatibility](https://github.com/qo-on/pluginconverter/blob/v0.5.1/README.md)

Compare `Get-FileHash .\pluginconverter-0.5.1-windows-x64.zip -Algorithm SHA256` in PowerShell with `SHA256SUMS.txt`.

---

# Описание версии 0.5.1 на русском

**Перетащите один или несколько файлов FLP, FST или ZIP из надёжного источника на `pluginconverter.exe`.** Программа проверит установленные плагины для каждого проекта, заменит экземпляры CLAP и Audio Unit на VST3 и исправит подтверждённые пути в той же копии. Конвертация универсальна: любой плагин проходит один и тот же проверенный путь, списка разрешённых брендов нет. Копия с пометкой ` - VST3` создаётся, только если хотя бы один плагин удалось сконвертировать. Конвертер не задаёт вопросов и не экспортирует пресеты в отдельные файлы. Оригиналы не изменяются.

**Дважды щёлкните по EXE**, чтобы открыть окно со списком всех внешних плагинов и галочками. Отметьте нужные конвертации и исправления путей, проверьте исходный и новый пути и нажмите **Convert and save copy**. Текстовое меню остаётся доступным: `pluginconverter.exe --menu`.

В проектах Waves часто сохранена более старая версия WaveShell, чем установленная: например, `WaveShell1-VST3 17.1.vst3` в проекте и `WaveShell1-VST3 17.9_x64.vst3` на компьютере. Waves сохраняет идентификатор класса VST3 между этими версиями, поэтому каждый установленный плагин Waves привязывается к вашей версии WaveShell. Если плагина нет в WaveShell, он остаётся без изменений, а отчёт показывает установленный WaveShell и список его плагинов — так видно, чего не хватает: самого плагина или лицензии.

При автоматической проверке настроек программа может запускать установленные плагины VST3. Используйте только проекты и плагины, которым доверяете. Чтобы просмотреть совпадения без запуска плагинов, снимите галочку проверки в окне. Конвертер умеет определять плагины по базе FL Studio и метаданным пакетов VST3, а также распознавать встроенные пресеты VST3. При неоднозначном совпадении или несовместимости настроек экземпляр останется без изменений. Проверьте звучание, автоматизацию и маршрутизацию сигнала в FL Studio.

## Что скачать

- [Windows x64](https://github.com/qo-on/pluginconverter/releases/download/v0.5.1/pluginconverter-0.5.1-windows-x64.zip). Полностью распакуйте архив. Оставьте папку `_internal` рядом с EXE. У программы нет цифровой подписи. Отдельно устанавливать Python не нужно.
- **Портативная версия для командной строки**. Выполните `python pluginconverter.pyz --help` с Python 3.10 или новее.
- **Исходный код**. В `pluginconverter-source.zip` входят инструкции на обоих языках, скрипты сборки и тесты на искусственно созданных проектах. [Инструкция и совместимость](https://github.com/qo-on/pluginconverter/blob/v0.5.1/README.ru.md)

В PowerShell выполните `Get-FileHash .\pluginconverter-0.5.1-windows-x64.zip -Algorithm SHA256` и сравните результат с контрольной суммой в `SHA256SUMS.txt`.
