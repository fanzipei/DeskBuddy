param([switch]$Flash, [string]$Port='COM7', [string]$EspRoot=(Join-Path $env:USERPROFILE 'esp'))
$ErrorActionPreference='Stop'
$taskRoot=Split-Path $PSScriptRoot -Parent
$env:IDF_PATH=Join-Path $EspRoot 'esp-idf'
$env:IDF_TOOLS_PATH=Join-Path $EspRoot 'tools'
$env:IDF_PYTHON_ENV_PATH=Join-Path $EspRoot 'tools\python_env\idf5.3_py3.12_env'
$env:IDF_PYTHON_CHECK_CONSTRAINTS='no'
$env:IDF_SKIP_CHECK_SUBMODULES='1'
$env:PYTHONUTF8='1'
$env:Path="$env:IDF_PYTHON_ENV_PATH\Scripts;$EspRoot\tools\tools\cmake\3.30.2\bin;$EspRoot\tools\tools\ninja\1.12.1;$EspRoot\tools\tools\xtensa-esp-elf\esp-13.2.0_20240530\xtensa-esp-elf\bin;$env:Path"
$taskPython=Join-Path $env:IDF_PYTHON_ENV_PATH 'Scripts\python.exe'
$taskStage=Join-Path $env:TEMP 'desk-touch349-source'
$taskBuild=Join-Path $env:TEMP 'desk-touch349-build'
foreach($taskRelative in @('device349','device\main','device\components\u8g2','touch349\device\components')) {
    $taskDestination=Join-Path $taskStage $taskRelative
    New-Item -ItemType Directory -Force -Path $taskDestination | Out-Null
    Copy-Item -Path (Join-Path $taskRoot "$taskRelative\*") -Destination $taskDestination -Recurse -Force
}
New-Item -ItemType Directory -Force -Path (Join-Path $taskStage 'touch349\device\main') | Out-Null
Copy-Item -LiteralPath (Join-Path $taskRoot 'touch349\device\main\user_config.h') -Destination (Join-Path $taskStage 'touch349\device\main')
Push-Location (Join-Path $taskStage 'device349')
try {
    & $taskPython "$env:IDF_PATH\tools\idf.py" -B $taskBuild build
    if($LASTEXITCODE -ne 0) { throw 'Touch companion build failed.' }
    $taskDist=Join-Path $taskRoot 'device349\dist'
    New-Item -ItemType Directory -Force -Path $taskDist | Out-Null
    foreach($taskFile in @('desk_companion_touch349.bin','bootloader\bootloader.bin','partition_table\partition-table.bin','flasher_args.json')) {
        Copy-Item -LiteralPath (Join-Path $taskBuild $taskFile) -Destination $taskDist
    }
    if($Flash) {
        & $taskPython "$env:IDF_PATH\tools\idf.py" -B $taskBuild -p $Port flash
        if($LASTEXITCODE -ne 0) { throw 'Touch companion flash failed.' }
    }
} finally { Pop-Location }
