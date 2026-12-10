[CmdletBinding()]
param()
$ErrorActionPreference='Stop'
$destination=Join-Path $env:LOCALAPPDATA 'LIBROCamera'
if (-not (Test-Path (Join-Path $destination 'config.json')) -or -not (Test-Path (Join-Path $destination 'LIBRO-Camera.ps1'))) { throw 'Existing LIBRO installation is required.' }
$source=Join-Path $PSScriptRoot 'LIBRO-Shutdown.ps1'
$tokens=$null; $errors=$null
[void][Management.Automation.Language.Parser]::ParseFile($source,[ref]$tokens,[ref]$errors)
if ($errors.Count) { throw 'Shutdown script has syntax errors. Nothing installed.' }
$installed=Join-Path $destination 'LIBRO-Shutdown.ps1'
Copy-Item -LiteralPath $source -Destination $installed -Force
$shell=New-Object -ComObject WScript.Shell
$link=$shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'LIBRO Shutdown.lnk'))
$link.TargetPath="$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$link.Arguments="-NoProfile -ExecutionPolicy Bypass -File `"$installed`""
$link.WorkingDirectory=$destination
$link.IconLocation="$env:SystemRoot\System32\shell32.dll,27"
$link.Description='Safely stop LIBRO and shut down Raspberry Pi via existing SSH configuration'
$link.Save()
Write-Host 'Installed LIBRO Shutdown. Existing shortcuts, config and credentials preserved. No shutdown was executed.'
