# OrcaVault 0.5.1

Плагин OrcaSlicer для двусторонней синхронизации выбранных профилей через Moonraker. Вкладка в OrcaSlicer показывает различия, историю и конфликты. Сетевой обмен выполняет локальный процесс `ui/manage.py serve`.

**Предварительная версия для изолированных испытаний.** Используйте отдельный каталог Orca и тестовое хранилище. Работа с реальным принтером при печати не проверена. На внешнем сервере физическая очистка истории отключена.

## Установка и удаление

Проверенная среда — Windows 11 x64, OrcaSlicer MSIX 2.5.4.0 с Pages, PowerShell 7.7 и CPython 3.12.14. Достаточно стандартной библиотеки Python. Сохраните каталоги `ui` и `sync` рядом. Команды выполняются из корня проекта или распакованного ZIP.

Закройте OrcaSlicer. Укажите существующий тестовый каталог с `OrcaSlicer.conf` и `user/default`. Для числовой папки аккаунта замените `default` на её имя.

```powershell
$data = 'D:\OrcaVault-Test\OrcaData'
py -3.12 -B -X utf8 ui/manage.py install --data-dir $data --account default
```

Повторный `install` обновляет вкладку. Для удаления остановите исполнитель, закройте Orca и выполните `py -3.12 -B -X utf8 ui/manage.py uninstall --data-dir $data`. Профили, очередь и настройки в `.orcavault` сохраняются.

## Подключение

Замените адрес на тестовый. Команда `check` читает UUID существующего хранилища. Сверьте его на обоих ПК. Только для нового пустого сервера с разрешённой записью один раз выполните `py -3.12 -B -X utf8 ui/manage.py init-vault --url $url --confirm-create`. Для ключа или JWT укажите `--auth api-key` или `--auth jwt` при проверке, создании и привязке. Вводите секрет по запросу в консоли и используйте HTTPS.

```powershell
$url = 'https://test-printer.invalid'
py -3.12 -B -X utf8 ui/manage.py check --url $url
$vault = Read-Host 'Подтверждённый UUID'
py -3.12 -B -X utf8 ui/manage.py bind --data-dir $data --url $url --vault $vault
py -3.12 -B -X utf8 ui/manage.py serve --data-dir $data --allow-sync
```

Оставьте консоль открытой. Во второй консоли с тем же значением `$data` запустите `orca-slicer.exe --datadir $data`. Откройте OrcaVault, проверьте принтер и выберите профили. Перед обменом проверьте приватные поля и G-code. При смене принтера снова откройте вкладку.

Для применения ожидающих изменений закройте Orca, остановите `serve` через Ctrl+C и выполните `py -3.12 -B -X utf8 ui/manage.py apply --data-dir $data --allow-sync`. Затем запустите исполнитель и Orca, откройте вкладку для подтверждения загрузки.

## Проверки из исходников

Для автоматических тестов нужны CPython 3.12 и Node.js 24. Команда `py -3.12 -B -X utf8 tests/check.py` запускает тесты с локальным имитатором Moonraker, собирает ZIP в `dist/` и проверяет его содержимое. Проверки установки и обновления выполняются на Windows. Отдельная сборка доступна через `py -3.12 -B -X utf8 ui/build.py`.

Дополнительные локальные проверки запускаются из корня проекта.

```powershell
py -3.12 -B -X utf8 -m tests.interruptions
py -3.12 -B -X utf8 -m tests.stress all
```

Для ручного теста без принтера выполните `py -3.12 -B -X utf8 -m tests.stand demo` один раз, затем `py -3.12 -B -X utf8 -m tests.stand run A`. Синтетические клиенты хранятся в `tests/.work`. Запускайте A и B по очереди. Для удаления вкладки на закрытом стенде используйте `py -3.12 -B -X utf8 -m tests.stand uninstall A` и повторите для B.
