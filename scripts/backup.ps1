<#
Резервная копия CiVion (Windows): копия SQLite или pg_dump, файлы DuckDB, зашифрованные загрузки; хранение по сроку.
Запуск из корня проекта:  powershell -ExecutionPolicy Bypass -File scripts\backup.ps1
Параметры: -BackupDir (по умолчанию .\backups), -RetentionDays (по умолчанию 14).
DATABASE_URL берётся из окружения или .env. Ключи UPLOAD_KEY и SECRET_KEY в копию не входят: храните их отдельно.
#>
param([string]$BackupDir = ".\backups", [int]$RetentionDays = 14)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

if (Test-Path .env) {
  Get-Content .env | Where-Object { $_ -match '^\s*([A-Z_]+)=(.*)$' } | ForEach-Object {
    $k, $v = $Matches[1], $Matches[2]; if (-not (Test-Path "env:$k")) { Set-Item "env:$k" $v }
  }
}
$url = if ($env:DATABASE_URL) { $env:DATABASE_URL } else { "sqlite:///data/civion.sqlite" }
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$work = Join-Path ([IO.Path]::GetTempPath()) "civion-backup-$stamp"
$pack = Join-Path $work "pack"
New-Item -ItemType Directory -Force $pack, $BackupDir | Out-Null
try {
  if ($url -like "postgres*") {
    if (-not (Get-Command pg_dump -ErrorAction SilentlyContinue)) { throw "pg_dump не найден: установите клиент PostgreSQL" }
    $pgUrl = $url -replace '^postgresql\+psycopg:', 'postgresql:'
    & pg_dump --format=custom --no-owner --file="$pack\civion.pgdump" $pgUrl
    if ($LASTEXITCODE -ne 0) { throw "pg_dump завершился с ошибкой" }
  } elseif ($url -like "sqlite*") {
    $db = $url -replace '^sqlite:///', ''
    if (Test-Path $db) { Copy-Item $db "$pack\civion.sqlite" } else { Write-Warning "SQLite: файл $db не найден" }
  }
  New-Item -ItemType Directory -Force "$pack\data" | Out-Null
  Get-ChildItem data -Filter *.duckdb -ErrorAction SilentlyContinue | Copy-Item -Destination "$pack\data"
  if (Test-Path uploads) { Copy-Item uploads "$pack\uploads" -Recurse }
  if (Test-Path reports\business) { New-Item -ItemType Directory -Force "$pack\reports" | Out-Null; Copy-Item reports\business "$pack\reports\business" -Recurse }
  $archive = Join-Path $BackupDir "civion-$stamp.zip"
  Compress-Archive -Path "$pack\*" -DestinationPath $archive -Force
  Write-Host "Готово: $archive"
  Get-ChildItem $BackupDir -Filter "civion-*.zip" | Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$RetentionDays) } | ForEach-Object { Write-Host "Удаляю старую копию $($_.Name)"; Remove-Item $_.FullName }
} finally {
  if (Test-Path $work) { Remove-Item $work -Recurse -Force }
}
