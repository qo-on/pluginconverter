# pluginconverter 0.3.0 preview

Описание релиза на русском ниже · [Инструкция на русском](https://github.com/qo-on/pluginconverter/blob/main/README.ru.md)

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

---

# Описание версии 0.3.0 на русском

В этой предварительной версии можно заменить совместимые плагины CLAP и Audio Unit (AU) в проектах FL Studio на установленные VST3-версии тех же плагинов. Программа создаёт отдельную копию проекта и оставляет оригинал без изменений.

- Встроенные преобразования переносят поддерживаемые пресеты FabFilter Saturn 2 и Pro-Q 4 из CLAP в VST3. Программа сохраняет все значения параметров (951 для Saturn 2 и 600 для Pro-Q 4).
- Для других совместимых плагинов в Windows x64 можно загрузить пресет в установленную VST3-версию и сравнить данные, которые она вернёт, с исходными. При этом выполняется код плагина. Разрешайте проверку, только если доверяете и проекту, и плагину.
- Экспериментальный режим для Auto-Tune Pro AU встраивает в копию все данные сеанса. Старая VST3-версия может проигнорировать новые настройки. При проверке в Windows плагин вернул только блок версии 10 из сеанса с настройками версий 10 и 11.
- В Windows отдельно устанавливать Python не нужно. Для каждой проверки пресета программа создаёт новую временную папку. Это помогает избежать ошибок инициализации TLS и отказа в доступе к файлам, которые возникали с плагинами Antares.

## Что скачать

- **Windows x64**. Полностью распакуйте [архив для Windows](https://github.com/qo-on/pluginconverter/releases/download/v0.3.0/pluginconverter-0.3.0-windows-x64.zip). Перетащите файл FLP, FST или ZIP на `pluginconverter.exe`. Это единственный исполняемый файл в архиве. У него нет цифровой подписи. Перед проверкой каждого проекта программа сама найдёт установленные плагины. Оставьте папку `_internal` рядом с `pluginconverter.exe`.
- **Python 3.10 или новее**. Для справки по портативной версии выполните `python pluginconverter.pyz --help`.
- **Исходный код**. В архиве `pluginconverter-source.zip` есть инструменты сборки, документация и тесты на искусственно созданных проектах.

Чтобы проверить скачанный архив, выполните в PowerShell `Get-FileHash .\pluginconverter-0.3.0-windows-x64.zip -Algorithm SHA256` и сравните результат с контрольной суммой в `SHA256SUMS.txt`.

## Перед работой с копией

Проверьте в отчёте, какие экземпляры плагинов программа пропустила. При ручной замене через FST используются настройки из выбранного файла. В FL Studio проверьте звучание, автоматизацию и маршрутизацию сигнала. Отчёты сканирования содержат локальные пути и остаются на вашем компьютере. [Инструкция и совместимость](https://github.com/qo-on/pluginconverter/blob/main/README.ru.md)
