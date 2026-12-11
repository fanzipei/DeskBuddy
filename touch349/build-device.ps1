param([switch]$Flash, [string]$Port = 'COM7', [string]$EspRoot = (Join-Path $env:USERPROFILE 'esp'))
$ErrorActionPreference = 'Stop'
$env:IDF_PATH = Join-Path $EspRoot 'esp-idf'
$env:IDF_TOOLS_PATH = Join-Path $EspRoot 'tools'
$env:IDF_PYTHON_ENV_PATH = Join-Path $EspRoot 'tools\python_env\idf5.3_py3.12_env'
$env:IDF_PYTHON_CHECK_CONSTRAINTS = 'no'
$env:IDF_SKIP_CHECK_SUBMODULES = '1'
$env:PYTHONUTF8 = '1'
$env:Path = "$env:IDF_PYTHON_ENV_PATH\Scripts;$EspRoot\tools\tools\cmake\3.30.2\bin;$EspRoot\tools\tools\ninja\1.12.1;$EspRoot\tools\tools\xtensa-esp-elf\esp-13.2.0_20240530\xtensa-esp-elf\bin;$env:Path"
$taskPython = Join-Path $env:IDF_PYTHON_ENV_PATH 'Scripts\python.exe'
# Use ASCII paths for both sources and output: ESP-IDF's generated Ninja files
# otherwise corrupt non-ASCII paths on some Windows Python/locale combinations.
$taskSource = Join-Path $env:TEMP 'touch349-idf-source'
$taskBuild = Join-Path $env:TEMP 'touch349-idf-build'
New-Item -ItemType Directory -Force -Path $taskSource | Out-Null
Copy-Item -Path (Join-Path $PSScriptRoot 'device\*') -Destination $taskSource -Recurse -Force
Push-Location $taskSource
try {
    & $taskPython "$env:IDF_PATH\tools\idf.py" -B $taskBuild build
    if ($LASTEXITCODE -ne 0) { throw 'Touch349 firmware build failed.' }
    $taskDist = Join-Path $PSScriptRoot 'dist'
    New-Item -ItemType Directory -Force -Path $taskDist | Out-Null
    Copy-Item -LiteralPath "$taskBuild\touch349_buttons.bin" -Destination $taskDist
    Copy-Item -LiteralPath "$taskBuild\bootloader\bootloader.bin" -Destination $taskDist
    Copy-Item -LiteralPath "$taskBuild\partition_table\partition-table.bin" -Destination $taskDist
    Copy-Item -LiteralPath "$taskBuild\flasher_args.json" -Destination $taskDist
    if ($Flash) {
        & $taskPython "$env:IDF_PATH\tools\idf.py" -B $taskBuild -p $Port flash
        if ($LASTEXITCODE -ne 0) { throw 'Touch349 flash failed.' }
    }
} finally { Pop-Location }
