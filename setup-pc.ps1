param([switch]$BuildNative, [switch]$SkipNative)
if ($BuildNative -and $SkipNative) { throw 'Choose either -BuildNative or -SkipNative.' }
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
if (!(Test-Path -LiteralPath '.venv\Scripts\python.exe')) { & python -m venv .venv }
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'PC dependency installation failed.' }
$hasRust = (Get-Command cargo -ErrorAction SilentlyContinue) -or (Test-Path -LiteralPath '.cache\cargo\bin\cargo.exe')
if ($BuildNative -or ($hasRust -and !$SkipNative)) {
    try {
        & "$PSScriptRoot\tools\build-native.ps1"
    } catch {
        if ($BuildNative) { throw }
        Write-Warning "Native build unavailable. DeskBuddy can still use Python. $($_.Exception.Message)"
    }
} elseif (!$SkipNative) {
    Write-Output 'No Rust toolchain detected. Installing the Python version.'
}
& "$PSScriptRoot\tools\create-deskbuddy-shortcuts.ps1"
Write-Output 'Ready. Launch DeskBuddy from the desktop or the Start menu.'
