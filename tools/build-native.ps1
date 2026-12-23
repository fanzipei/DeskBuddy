$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
if (!(Get-Command cargo -ErrorAction SilentlyContinue)) {
    $localCargo = Join-Path $root '.cache\cargo'
    if (!(Test-Path (Join-Path $localCargo 'bin\cargo.exe'))) {
        throw 'Install Rust stable (MSVC) and Visual Studio C++ Build Tools first.'
    }
    $env:CARGO_HOME = $localCargo
    $env:RUSTUP_HOME = Join-Path $root '.cache\rustup'
    $env:Path = "$localCargo\bin;$env:Path"
}
$env:PYO3_PYTHON = Join-Path $root '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $env:PYO3_PYTHON)) {
    $env:PYO3_PYTHON = (Get-Command python).Source
}
$manifest = Join-Path $root 'native\Cargo.toml'
$target = Join-Path $root 'native\target'
& cargo build --locked --release --manifest-path $manifest --target-dir $target
if ($LASTEXITCODE -ne 0) { throw 'DeskBuddy native build failed.' }
$destination = Join-Path $root 'deskbuddy\_native.pyd'
Copy-Item -LiteralPath (Join-Path $target 'release\_native.dll') -Destination $destination -Force
$helper = Join-Path $root 'deskbuddy\deskbuddy-clipboard.exe'
Copy-Item -LiteralPath (Join-Path $target 'release\deskbuddy-clipboard.exe') -Destination $helper -Force
$version = & $helper --version | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $version.protocol -ne 1) { throw 'Clipboard helper check failed.' }
Push-Location $root
try {
    & $env:PYO3_PYTHON -c "from deskbuddy.backend import native; print('Rust engine:', native.__file__)"
    if ($LASTEXITCODE -ne 0) { throw 'DeskBuddy native import failed.' }
} finally {
    Pop-Location
}
