[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$TargetDir = Join-Path $ScriptDir "downloaded_course"
$CdpUrl = "http://127.0.0.1:9222"

function Get-PythonCmd {
    if (Get-Command python -ErrorAction SilentlyContinue) { return "python" }
    if (Get-Command py -ErrorAction SilentlyContinue) { return "py" }
    Write-Host "Ошибка: Python не найден в PATH." -ForegroundColor Red
    exit 1
}

function Ask-YesNo([string]$Prompt, [bool]$DefaultYes = $false) {
    $hint = if ($DefaultYes) { "[Y/n]" } else { "[y/N]" }
    $ans = (Read-Host "$Prompt $hint").Trim().ToLower()
    if ([string]::IsNullOrEmpty($ans)) { return $DefaultYes }
    return ($ans -in @("y", "yes", "д", "да"))
}

function Invoke-PyScript([string]$ScriptName, [string[]]$ScriptArgs) {
    $path = Join-Path $ScriptDir $ScriptName
    if (-not (Test-Path $path)) {
        Write-Host "Файл не найден: $path" -ForegroundColor Red
        return 1
    }
    Write-Host "`n>>> $Python $ScriptName $($ScriptArgs -join ' ')`n" -ForegroundColor DarkGray
    & $Python $path @ScriptArgs
    return $LASTEXITCODE
}

$Python = Get-PythonCmd

while ($true) {
    Write-Host ""
    Write-Host "==============================================" -ForegroundColor Cyan
    Write-Host "  Менеджер выгрузки курса (СДО Прометей)" -ForegroundColor Cyan
    Write-Host "==============================================" -ForegroundColor Cyan
    Write-Host "Папка сохранения: $TargetDir" -ForegroundColor DarkGray
    Write-Host ""
    Write-Host "  1. Скачать / докачать курс (download-course.py)"
    Write-Host "  2. Проверить файлы курса   (verify-course.py)"
    Write-Host "  3. Конвертировать видео    (convert-to-mp4.py)"
    Write-Host "  4. Полный цикл (Скачать -> Проверить -> MP4)"
    Write-Host "  5. Изменить папку сохранения"
    Write-Host "  6. Разделить PDF и видео   (split-materials.py)"
    Write-Host "  0. Выход"
    Write-Host ""

    $choice = (Read-Host "Выбери действие [0-5]").Trim()

    switch ($choice) {
        "1" {
            Invoke-PyScript "download_course.py" @("--dir", $TargetDir, "--cdp", $CdpUrl) | Out-Null
        }
        "2" {
            $argsList = @("--dir", $TargetDir, "--cdp", $CdpUrl)
            if (Ask-YesNo "Проверять оффлайн (без подключения к Chrome)?" $false) {
                $argsList += "--offline"
            }
            if (Ask-YesNo "Удалять найденные битые/пустые файлы (--clean)?" $false) {
                $argsList += "--clean"
            }
            Invoke-PyScript "verify_course.py" $argsList | Out-Null
        }
        "3" {
            $argsList = @("--dir", $TargetDir)
            if (Ask-YesNo "Удалять исходные .webm после успешной конвертации?" $true) {
                $argsList += "--delete-webm"
            }
            Invoke-PyScript "convert_to_mp4.py" $argsList | Out-Null
        }
        "4" {
            $deleteWebm = Ask-YesNo "Удалять исходные .webm после конвертации в MP4?" $true

            Write-Host "`n[Шаг 1/3] Скачивание материалов..." -ForegroundColor Yellow
            $code = Invoke-PyScript "download_course.py" @("--dir", $TargetDir, "--cdp", $CdpUrl)
            if ($code -eq 1) {
                Write-Host "Остановлено: проверь, что Chrome запущен с --remote-debugging-port=9222 и открыт на курсе." -ForegroundColor Red
                continue
            }

            Write-Host "`n[Шаг 2/3] Проверка скачанных файлов..." -ForegroundColor Yellow
            $vCode = Invoke-PyScript "verify_course.py" @("--dir", $TargetDir, "--cdp", $CdpUrl)
            if ($vCode -ne 0) {
                if (Ask-YesNo "Найдены проблемы. Всё равно запустить конвертацию в MP4?" $false) {
                    $cArgs = @("--dir", $TargetDir)
                    if ($deleteWebm) { $cArgs += "--delete-webm" }
                    Write-Host "`n[Шаг 3/3] Конвертация видео..." -ForegroundColor Yellow
                    Invoke-PyScript "convert_to_mp4.py" $cArgs | Out-Null
                }
            } else {
                $cArgs = @("--dir", $TargetDir)
                if ($deleteWebm) { $cArgs += "--delete-webm" }
                Write-Host "`n[Шаг 3/3] Конвертация видео..." -ForegroundColor Yellow
                Invoke-PyScript "convert_to_mp4.py" $cArgs | Out-Null
            }
        }
        "5" {
            $newDir = (Read-Host "Введи новый путь к папке сохранения").Trim('" ')
            if (-not [string]::IsNullOrWhiteSpace($newDir)) {
                $TargetDir = $newDir
                Write-Host "Папка обновлена: $TargetDir" -ForegroundColor Green
            }
        }
        "6" {
            $outDir = Join-Path $scriptDir "sorted_course"
            $customOut = (Read-Host "Папка назначения [Enter = $outDir]").Trim('" ')
            if (-not [string]::IsNullOrWhiteSpace($customOut)) { $outDir = $customOut }

            $argsList = @("--dir", $TargetDir, "--out", $outDir)
            $if (Ask-YesNo "Копировать ТОЛЬКО документы (без дублирования видео)?" $true) {
                $argsList += "--docs-only"
            }
            $if (Ask-YesNo "Сложить в плоску папку (без подпапок модулей)? $false") {
                $argsList += "--flat"
            }
            Invoke-PyScript "split-materials.py" $argsList | Out-Null

        }
        "0" {
            Write-Host "Выход." -ForegroundColor Gray
            break
        }
        default {
            Write-Host "Неизвестный пункт. Введи число от 0 до 5." -ForegroundColor Yellow
        }
    }

    if ($choice -eq "0") { break }
}
