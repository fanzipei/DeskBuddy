param([switch]$BuildNative)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (!(Test-Path -LiteralPath '.venv\Scripts\python.exe')) { & python -m venv .venv }
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'PC dependency installation failed.' }
if ($BuildNative) { & "$PSScriptRoot\tools\build-native.ps1" }
& "$PSScriptRoot\tools\create-deskbuddy-shortcuts.ps1"
Write-Output 'Ready. Launch DeskBuddy from the desktop or the Start menu.'
