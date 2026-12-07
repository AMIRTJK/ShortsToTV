# Сборка ShortsToTV.exe (Windows)
# Требуется: Python 3.9+ и ffmpeg.exe
#
#   powershell -ExecutionPolicy Bypass -File build.ps1
#
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

python -m pip install --upgrade pyinstaller
python tools/make_icon.py

$ico = Join-Path $root "docs\icon.ico"
python -m PyInstaller --noconfirm --clean --windowed `
    --name ShortsToTV `
    --icon "$ico" --add-data "$ico;." `
    --distpath dist --workpath build/work --specpath build `
    shorts_to_tv.py

# кладём ffmpeg.exe рядом с программой, чтобы сборка была самодостаточной
$ff = (Get-Command ffmpeg -ErrorAction SilentlyContinue).Source
if ($ff) {
    Copy-Item $ff "dist\ShortsToTV\" -Force
    Write-Host "ffmpeg.exe скопирован в dist\ShortsToTV"
} else {
    Write-Warning "ffmpeg.exe не найден на PATH - положите его в dist\ShortsToTV вручную"
}
Write-Host "Готово: dist\ShortsToTV"
