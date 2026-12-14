# Vytvorí ikonu LaVide na ploche a v ponuke Štart. Spúšťa app.pyw cez pythonw.exe (bez čierneho okna).
# Volá ju gui.bat; ručne: powershell -ExecutionPolicy Bypass -File tools\zastupca.ps1
$root = Split-Path -Parent $PSScriptRoot
$pyw = Join-Path $root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $pyw)) { Write-Host "Chyba .venv, najprv spusti gui.bat"; exit 1 }
$shell = New-Object -ComObject WScript.Shell
$miesta = @(
  [Environment]::GetFolderPath("Desktop"),
  (Join-Path ([Environment]::GetFolderPath("StartMenu")) "Programs")
)
foreach ($m in $miesta) {
  if (-not (Test-Path $m)) { continue }
  $lnk = $shell.CreateShortcut((Join-Path $m "LaVide.lnk"))
  $lnk.TargetPath = $pyw
  $lnk.Arguments = '"' + (Join-Path $root "app.pyw") + '"'
  $lnk.WorkingDirectory = $root
  $lnk.IconLocation = (Join-Path $root "assets\lavide.ico") + ",0"
  $lnk.Description = "LaVide - ovladaci panel"
  $lnk.Save()
  Write-Host "Ikona LaVide: $m"
}
