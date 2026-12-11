$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$shell = New-Object -ComObject WScript.Shell
$wscript = Join-Path ([Environment]::SystemDirectory) 'wscript.exe'
$launcher = Join-Path $root 'DeskBuddy.vbs'
$icon = Join-Path $root 'assets\deskbuddy.ico'
foreach ($folder in @('Desktop', 'Programs')) {
    $shortcutPath = Join-Path ($shell.SpecialFolders.Item($folder)) 'DeskBuddy.lnk'
    $shortcut = $shell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath = $wscript
    $shortcut.Arguments = '"' + $launcher + '"'
    $shortcut.WorkingDirectory = $root
    $shortcut.IconLocation = "$icon,0"
    $shortcut.Description = 'DeskBuddy'
    $shortcut.Save()
    Write-Output $shortcutPath
}
