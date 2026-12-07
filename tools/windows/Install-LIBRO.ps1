[CmdletBinding()]
param([string]$SshHost,[string]$RemoteRoot='/home/pi/HW',[int]$LocalPort=8767)
$ErrorActionPreference='Stop'
if (-not $SshHost) { $SshHost=Read-Host 'VS Code SSH host alias (example: libro-pi)' }
if ($SshHost -notmatch '^[A-Za-z0-9_][A-Za-z0-9_.@-]*$' -or $RemoteRoot -notmatch '^/[A-Za-z0-9_./-]+$' -or $LocalPort -lt 1024 -or $LocalPort -gt 65535) { throw 'Invalid host, remote path or local port.' }
[void](Get-Command ssh.exe -ErrorAction Stop)
$source=Split-Path -Parent $MyInvocation.MyCommand.Path
$destination=Join-Path $env:LOCALAPPDATA 'LIBROCamera'
New-Item -ItemType Directory -Path $destination -Force | Out-Null
$script=Join-Path $destination 'LIBRO-Camera.ps1'
Copy-Item (Join-Path $source 'LIBRO-Camera.ps1') $script -Force
@{SshHost=$SshHost;RemoteRoot=$RemoteRoot;LocalPort=$LocalPort} | ConvertTo-Json | Set-Content (Join-Path $destination 'config.json') -Encoding UTF8
$desktop=[Environment]::GetFolderPath('Desktop')
Remove-Item (Join-Path $desktop 'LIBRO Camera - AI.lnk') -Force -ErrorAction SilentlyContinue
$shell=New-Object -ComObject WScript.Shell
foreach ($entry in @(@{Name='LIBRO Camera - Backend';Action='Start';Mode='backend'},@{Name='LIBRO Camera - Stop';Action='Stop';Mode='backend'})) {
    $shortcut=$shell.CreateShortcut((Join-Path $desktop ($entry.Name+'.lnk')))
    $shortcut.TargetPath="$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
    $shortcut.Arguments="-NoProfile -ExecutionPolicy Bypass -NoExit -File `"$script`" -Action $($entry.Action) -Mode $($entry.Mode)"
    $shortcut.WorkingDirectory=$destination
    $shortcut.Description='LIBRO camera via SSH; credentials never stored in source'
    $shortcut.Save()
}
Write-Host "Installed: $destination"
Write-Host 'Desktop shortcuts: Backend / Stop'
Write-Host 'First verify: ssh <your-alias> using your normal SSH key; accept the Pi host fingerprint there.'
