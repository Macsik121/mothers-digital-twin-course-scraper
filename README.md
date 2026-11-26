# Забор файлов курса

Набор из 5 Python-скриптов и интерактивного PowerShell-менеджера для скачивания учебных материалов (PDF и видео), проверки их целостности, конвертации видео в `.mp4`, сортировки документов и упаковки папок в `.zip`.

Скрипты подключаются к уже авторизованной сессии Google Chrome через Chrome DevTools Protocol (CDP), поэтому логины, пароли и токены нигде не сохраняются и не передаются в код.

---

```powershell
git clone https://github.com/Macsik121/...
cd ...
```

## Состав проекта

Папка с файлами страницы

```text
web-page-reverse-engineering/
```

Папка с исходным кодом
```text
src/
├── scrape-course.ps1    # Интерактивное PowerShell-меню для запуска всех этапов
├── download_course.py   # 1. Скачивание PDF и видео (.webm) через Chrome CDP
├── verify_course.py     # 2. Сверка со страницей курса, проверка сигнатур и очистка битых файлов
├── convert_to_mp4.py    # 3. Пакетная конвертация .webm -> .mp4 (H.264 + AAC) через FFmpeg
├── split_materials.py   # 4. Копирование документов и видео в отдельные папки (без изменения исходников)
└── zip_folders.py       # 5. Создание отдельных .zip архивов для указанных папок (универсальная утилита)
```

---

## Требования и установка

1. **Python 3.10+** (добавленный в `PATH`).
2. **Playwright** (нужен только для `download_course.py` и онлайн-режима `verify_course.py`):
   ```powershell
   pip install playwright
   ```
   > Команду `playwright install` выполнять **не нужно** — скрипты используют установленный в системе Google Chrome.
3. **FFmpeg** (нужен только для `convert_to_mp4.py`):
   ```powershell
   winget install Gyan.FFmpeg
   ```
   После установки **перезапусти терминал**, чтобы обновился `PATH`, и проверь работу командой `ffmpeg -version`.

---

## Быстрый старт

### Шаг 1. Запусти Chrome / Yandex с портом отладки и открой курс

Закрой старое окно отладочного профиля (если было открыто) и запусти Chrome с флагами `--remote-debugging-port=9222` и отдельной папкой профиля `--user-data-dir`:

```powershell
& "C:\Program Files\Google\Chrome\Application\chrome.exe" --user-data-dir="C:\Users\Public\chrome-debug-profile" --remote-debugging-port=9222 --disable-dns-prefetching
```

Или, если запускаем через Yandex(работает с установочным путём Яндекс браузера по умолчанию):

```powershell
& "C:\Program Files\Yandex\YandexBrowser\Application\browser.exe" "https://mei-yuga.prometeus.ru" --remote-debugging-port=9222 --user-data-dir="C:\Users\Public\yandex-debug-profile"
```

1. В открывшемся браузере войди в СДО вручную.
2. Перейди на страницу нужного курса (где отображается список модулей и материалов).
3. Оставь эту вкладку открытой на время работы скриптов.

> **Важно:** в актуальных версиях Chrome порт отладки заблокирован для стандартного пользовательского профиля — флаг `--user-data-dir` с отдельным путём обязателен.

### Шаг 2. Запусти процесс скачивания

*Находясь в корне проекта*

```python
cd src
python download-course.py
```

### Шаг 3. Запусти интерактивное меню

После скачивания, можно сделать следующее:

```powershell
powershell -ExecutionPolicy Bypass -File .\scrape-course.ps1
```

В меню доступны:
* запуск каждого скрипта отдельно с интерактивным выбором параметров;
* полный цикл (`Скачать -> Проверить -> Конвертировать в MP4`);
* смена целевой папки сохранения.

---

## Подробное описание скриптов и запуск вручную

### 1. `download_course.py` — скачивание курса

Подключается к открытой вкладке курса, находит фрейм со списком элементов (`#elements`), автоматически считывает `orderId`, названия модулей и названия материалов из текста ссылок `<a>`. Скачивает только учебные материалы (`type="book"`), пропуская тесты (`type="test"`).

```powershell
python download_course.py
python download_course.py --dir "D:\Courses" --cdp "[http://127.0.0.1:9222](http://127.0.0.1:9222)"
```

| Параметр | По умолчанию | Описание |
| :--- | :--- | :--- |
| `--dir` | `downloaded_course` | Корневая папка, внутри которой создаётся каталог курса и подпапки модулей |
| `--cdp` | `http://127.0.0.1:9222` | Адрес Chrome DevTools Protocol |

---

### 2. `verify_course.py` — проверка целостности и полноты

Сверяет файлы на диске со списком материалов на открытой странице курса и проверяет бинарные заголовки (сигнатуры): PDF (`%PDF-` + наличие `%%EOF` в конце), WebM/MKV (EBML), MP4/MOV (`ftyp`), AVI, ZIP/Office, а также отлавливает HTML-страницы, сохранившиеся под видом документов или видео.

```powershell
# Полная сверка с открытой страницей курса в Chrome
python verify_course.py

# Локальная проверка папки без запущенного Chrome
python verify_course.py --offline

# Удалить найденные битые/пустые файлы и недокачанные .crdownload/.part
python verify_course.py --clean
```

| Параметр | По умолчанию | Описание |
| :--- | :--- | :--- |
| `--dir` | `downloaded_course` | Папка со скачанным курсом |
| `--cdp` | `http://127.0.0.1:9222` | Адрес Chrome CDP |
| `--offline` | выкл | Не подключаться к Chrome, проверять только локальные файлы |
| `--clean` | выкл | Удалить битые, пустые и недокачанные файлы для последующей докачки |

После `--clean` достаточно повторно запустить `download_course.py` — он докачает только удалённые и отсутствующие материалы.

---

### 3. `convert_to_mp4.py` — конвертация `.webm` в `.mp4`

Рекурсивно находит все `.webm` внутри указанной папки, проверяет их EBML-заголовок и перекодирует в универсальный `.mp4` (`libx264`, `yuv420p`, `aac 128k`, `+faststart`, автоподгон чётных размеров кадра).

```powershell
# Конвертировать с сохранением исходных .webm
python convert_to_mp4.py

# Конвертировать и удалять .webm после успешного создания .mp4
python convert_to_mp4.py --delete-webm

# Настроить качество и скорость кодирования
python convert_to_mp4.py --dir "D:\Courses" --crf 20 --preset medium --delete-webm
```

| Параметр | По умолчанию | Описание |
| :--- | :--- | :--- |
| `--dir` | `downloaded_course` | Папка для рекурсивного поиска `.webm` |
| `--delete-webm` | выкл | Удалять исходный `.webm` после успешной конвертации |
| `--crf` | `23` | Качество видео (18–28; меньше = выше качество и размер) |
| `--preset` | `fast` | Скорость кодирования FFmpeg (`ultrafast`..`slow`) |

Уже существующие непустые `.mp4` пропускаются автоматически.

---

### 4. `split_materials.py` — разделение документов и видео

Копирует файлы из папки курса в отдельную директорию, раскладывая их на `documents/` и `videos/`. Исходная папка курса используется строго в режиме чтения и остаётся нетронутой.

```powershell
# Скопировать документы и видео с сохранением структуры модулей
python split_materials.py

# Вынести только документы (PDF и Office), не дублируя тяжёлые видео
python split_materials.py --docs-only

# Вынести все PDF в одну плоскую папку (с префиксом номера модуля M01_, M02_...)
python split_materials.py --docs-only --flat --out .\course_pdfs
```

| Параметр | По умолчанию | Описание |
| :--- | :--- | :--- |
| `--dir` | `downloaded_course` | Исходная папка курса (не изменяется) |
| `--out` | `sorted_course` | Папка назначения (не должна находиться внутри `--dir`) |
| `--docs-only` | выкл | Копировать только документы, игнорируя видео |
| `--flat` | выкл | Сложить файлы в плоские папки без подпапок модулей |

---

### 5. `zip_folders.py` — архивация любых папок в отдельные `.zip`

Автономная утилита на стандартной библиотеке Python (`zipfile`). Не привязана к курсу — подходит для архивации любых директорий. Исходные папки не изменяются.

```powershell
# Упаковать конкретные папки в отдельные .zip
python zip_folders.py --folders ".\sorted_course\documents" ".\sorted_course\videos" --out .\archives

# Создать отдельный .zip для каждой подпапки внутри директории (например, по модулям)
python zip_folders.py --subdirs-of ".\downloaded_course\Курс Энергетический переход" --out .\archives

# Упаковать без обёрточной корневой папки внутри архива и перезаписать существующие .zip
python zip_folders.py --folders "D:\MyFolder" --out "D:\Backups" --no-root-folder --overwrite
```

| Параметр | По умолчанию | Описание |
| :--- | :--- | :--- |
| `--folders` | — | Список путей к папкам (каждая станет отдельным `.zip`) |
| `--subdirs-of` | — | Создать отдельный `.zip` для каждой подпапки внутри указанной директории |
| `--out` | `archives` | Папка для сохранения готовых архивов |
| `--no-root-folder` | выкл | Класть файлы в корень архива без оборачивания в имя папки |
| `--store-only` | выкл | Упаковывать все файлы без сжатия (`ZIP_STORED`) |
| `--level` | `6` | Уровень сжатия `1–9` для сжимаемых файлов |
| `--overwrite` | выкл | Перезаписывать уже существующие `.zip` с тем же именем |

---

## Важные нюансы и устранение проблем

### Ошибка парсера при запуске `scrape-course.ps1` в Windows PowerShell 5.1
Если при запуске появляются кракозябры (`РЅР°Р№РґРµРЅРЅС‹Рµ...`) и синтаксические ошибки, файл сохранён в UTF-8 **без BOM**. Windows PowerShell 5.1 читает `.ps1` без BOM как Windows-1251.

**Решение:** пересохранить `scrape-course.ps1` в кодировке **UTF-8 with BOM**:
* В VS Code: нажать `UTF-8` в правом нижнем углу -> **Save with Encoding** -> **UTF-8 with BOM**.
* Или выполнить одной командой в PowerShell:
  ```powershell
  $p = (Resolve-Path .\scrape-course.ps1).Path
  [IO.File]::WriteAllText($p, [IO.File]::ReadAllText($p, [Text.Encoding]::UTF8), (New-Object Text.UTF8Encoding $true))
  ```
*(В PowerShell 7+ можно запускать без BOM командой `pwsh -ExecutionPolicy Bypass -File .\scrape-course.ps1`.)*

### Коды возврата Python-скриптов
* `0` — успешное завершение без ошибок.
* `1` — критическая ошибка запуска (нет подключения к Chrome, не найдена страница курса, не найден FFmpeg или исходная папка).
* `2` — завершено с частичными ошибками (некоторые файлы не удалось скачать, проверить или сконвертировать — подробности выводятся в итоговом отчёте).

### Не найдена страница курса (`#elements`)
Убедись, что:
1. Chrome запущен именно с `--remote-debugging-port=9222` и отдельной папкой `--user-data-dir`.
2. В браузере открыта именно страница со списком тем/элементов курса (а не главная страница СДО).
3. Сессия не протухла по таймауту (при необходимости обнови страницу курса в Chrome и перезапусти скрипт).

### Решение конфликта браузеров после нескольких запусков с debug-profile

Закрываем все браузеры, проверяем.
```powershell
(Invoke-RestMethod http://localhost:9222/json/version)
(Invoke-RestMethod http://localhost:9222/json/list) | Where-Object type -eq "page" | Select-Object title , url
```

Не должно быть ни одного подключения к 9222. Если есть:

```powershell
Get-NetTCPConnection -LocalPort 9222 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object { Stop-Process -Id $_ -Force }

Stop-Process -Name chrome -Force -ErrorAction SilentlyContinue
```

Повтори шаг 1.

Проверка:
```powershell
(Invoke-RestMethod[http://localhost:9222/json/list](http://localhost:9222/json/list)) | Where-Object type -eq "page" | Select-Object title, url
```
