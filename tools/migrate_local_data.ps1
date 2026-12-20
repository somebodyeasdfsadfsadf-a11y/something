$ErrorActionPreference = 'Stop'
$target = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
Write-Host ''
Write-Host 'LaVide - bezpecny prenos lokalnych dat' -ForegroundColor Cyan
Write-Host 'Tento nastroj kopiruje iba nastavenia a pouzivatelske data, nie stary zdrojovy kod.'
Write-Host 'Prenesie .env, config.yaml (ak existuje), songs, strategy, footage, output a stav-beh.'
Write-Host ''
$raw = Read-Host 'Zadaj plnu cestu k STARÉMU priecinku something-main'
$raw = $raw.Trim().Trim('"')
if ([string]::IsNullOrWhiteSpace($raw)) { throw 'Nebola zadana cesta.' }
$source = (Resolve-Path -LiteralPath $raw).Path
if (-not (Test-Path -LiteralPath (Join-Path $source 'gui.py'))) {
    throw 'Vybrany priecinok nevyzera ako LaVide projekt (chyba gui.py). Vyber priecinok something-main.'
}
if ([string]::Equals($source, $target, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw 'Zdrojovy a cielovy priecinok su rovnake.'
}
if ($target.StartsWith($source + [IO.Path]::DirectorySeparatorChar, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw 'Cielovy priecinok je vnutri stareho projektu. Rozbal novy balik do samostatneho priecinka.'
}
Write-Host "Zdroj: $source"
Write-Host "Ciel:  $target"
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backup = Join-Path $target "migration-backup-$stamp"
$copied = 0
$backed = 0

function Copy-DataFile([string]$from, [string]$to, [string]$relative) {
    if (Test-Path -LiteralPath $to) {
        $same = $false
        try {
            $a = (Get-FileHash -LiteralPath $from -Algorithm SHA256).Hash
            $b = (Get-FileHash -LiteralPath $to -Algorithm SHA256).Hash
            $same = ($a -eq $b)
        } catch { $same = $false }
        if ($same) { return }
        $backupPath = Join-Path $backup $relative
        $backupDir = Split-Path -Parent $backupPath
        New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
        Copy-Item -LiteralPath $to -Destination $backupPath -Force
        $script:backed++
    }
    $toDir = Split-Path -Parent $to
    New-Item -ItemType Directory -Force -Path $toDir | Out-Null
    Copy-Item -LiteralPath $from -Destination $to -Force
    $script:copied++
}

# Data directories are merged file-by-file. Source files win on conflicts;
# overwritten destination files are saved in migration-backup-<timestamp>.
$folders = @('songs', 'strategy', 'footage', 'output', 'stav-beh', 'content/drafts')
foreach ($folder in $folders) {
    $srcDir = Join-Path $source $folder
    if (-not (Test-Path -LiteralPath $srcDir -PathType Container)) { continue }
    Get-ChildItem -LiteralPath $srcDir -File -Recurse -Force | ForEach-Object {
        $tail = ($_.FullName.Substring($srcDir.Length)).TrimStart([char[]]@('\','/'))
        $relative = Join-Path $folder $tail
        $destination = Join-Path $target $relative
        Copy-DataFile $_.FullName $destination $relative
    }
}

# Local secrets and configuration are copied only from the user's old project.
$rootFiles = @('.env', 'config.yaml', 'fronta-nastavenie.json', 'automat-stav.json', 'cistenie-stav.json', 'publishing-events.jsonl')
foreach ($name in $rootFiles) {
    $from = Join-Path $source $name
    if (Test-Path -LiteralPath $from -PathType Leaf) {
        Copy-DataFile $from (Join-Path $target $name) $name
    }
}

Write-Host ''
Write-Host "Prenesene subory: $copied" -ForegroundColor Green
Write-Host "Zalohovane konflikty: $backed" -ForegroundColor Yellow
if ($backed -gt 0) { Write-Host "Zaloha povodneho cieloveho obsahu: $backup" }
Write-Host 'Povodny projekt sa nemenil. Teraz mozes spustit gui.bat v novom priecinku.' -ForegroundColor Green
