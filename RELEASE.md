# pluginconverter 0.4.0 preview

Описание релиза на русском ниже · [Инструкция на русском](https://github.com/qo-on/pluginconverter/blob/v0.4.0/README.ru.md)

**Drop one or more trusted FLP, FST or ZIP files onto `pluginconverter.exe`** to convert compatible CLAP and Audio Unit instances to installed VST3 versions. Each project gets a fresh scan. The converter saves a ` - VST3` copy beside the original only when a format changes. It asks no questions and leaves other paths alone. It never exports separate presets on drop.

**Double-click the EXE** for a numbered menu. Choose automatic conversion, read-only review, path repair, VST3 preset export or manual replacements.

Automatic conversion can run installed VST3 plugins to check saved settings. Use only trusted projects and plugins. For a review without running plugins, choose option 2. The converter can use FL Studio's database or VST3 bundle metadata and recognizes embedded VST3 presets. Ambiguous matches and incompatible settings stay unchanged. Check sound, automation and routing in FL Studio.

## Downloads

- [Windows x64](https://github.com/qo-on/pluginconverter/releases/download/v0.4.0/pluginconverter-0.4.0-windows-x64.zip). Extract the entire archive. Keep `_internal` beside the unsigned EXE. No separate Python installation is needed.
- **Portable CLI**. Run `python pluginconverter.pyz --help` with Python 3.10 or newer.
- **Source**. `pluginconverter-source.zip` includes both guides, build scripts and synthetic tests. [Usage and compatibility](https://github.com/qo-on/pluginconverter/blob/v0.4.0/README.md)

Compare `Get-FileHash .\pluginconverter-0.4.0-windows-x64.zip -Algorithm SHA256` in PowerShell with `SHA256SUMS.txt`.

---

# Описание предварительной версии 0.4.0 на русском

**Перетащите один или несколько файлов FLP, FST или ZIP из надёжного источника на `pluginconverter.exe`.** Программа проверит установленные плагины для каждого проекта и заменит совместимые экземпляры CLAP и Audio Unit на VST3 с сохранением пресетов. Если удалось изменить формат хотя бы одного плагина, рядом с оригиналом появится копия с пометкой ` - VST3`. Конвертер не задаёт вопросов, не меняет пути к остальным плагинам и не экспортирует пресеты в отдельные файлы.

**Дважды щёлкните по EXE**, чтобы открыть меню. Выберите автоматическое преобразование, просмотр совпадений без сохранения, исправление путей, экспорт пресетов VST3 или ручную замену плагинов.

При автоматической проверке настроек программа может запускать установленные плагины VST3. Используйте только проекты и плагины, которым доверяете. Для просмотра без запуска плагинов выберите пункт 2. Конвертер умеет определять плагины по базе FL Studio и метаданным пакетов VST3, а также распознавать встроенные пресеты VST3. При неоднозначном совпадении или несовместимости настроек экземпляр останется без изменений. Проверьте звучание, автоматизацию и маршрутизацию сигнала в FL Studio.

## Что скачать

- [Windows x64](https://github.com/qo-on/pluginconverter/releases/download/v0.4.0/pluginconverter-0.4.0-windows-x64.zip). Полностью распакуйте архив. Оставьте папку `_internal` рядом с EXE. У программы нет цифровой подписи. Отдельно устанавливать Python не нужно.
- **Портативная версия для командной строки**. Выполните `python pluginconverter.pyz --help` с Python 3.10 или новее.
- **Исходный код**. В `pluginconverter-source.zip` входят инструкции на обоих языках, скрипты сборки и тесты на искусственно созданных проектах. [Инструкция и совместимость](https://github.com/qo-on/pluginconverter/blob/v0.4.0/README.ru.md)

В PowerShell выполните `Get-FileHash .\pluginconverter-0.4.0-windows-x64.zip -Algorithm SHA256` и сравните результат с контрольной суммой в `SHA256SUMS.txt`.
