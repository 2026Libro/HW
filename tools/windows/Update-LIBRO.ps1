[CmdletBinding()]
param([ValidateRange(1024,65535)][int]$LocalPort=8767)
$ErrorActionPreference='Stop'
$destination=Join-Path $env:LOCALAPPDATA 'LIBROCamera'
$configPath=Join-Path $destination 'config.json'
$installed=Join-Path $destination 'LIBRO-Camera.ps1'
$config=Get-Content $configPath -Raw | ConvertFrom-Json
$hostName=[string]$config.SshHost
$root=[string]$config.RemoteRoot
if ($hostName -notmatch '^[A-Za-z0-9_][A-Za-z0-9_.@-]*$' -or $root -notmatch '^/[A-Za-z0-9_./-]+$') { throw 'Invalid existing config.' }
if (-not (Test-Path $installed)) { throw 'Existing LIBRO installation not found.' }
$staging=Join-Path $destination ('update-'+[guid]::NewGuid().ToString()+'.ps1')
# Download and parse before disturbing a running launcher.
& scp.exe "${hostName}:$root/tools/windows/LIBRO-Camera.ps1" $staging
if ($LASTEXITCODE -ne 0) { throw 'Download failed; installed script/config have not changed.' }
$tokens=$null; $errors=$null
[void][Management.Automation.Language.Parser]::ParseFile($staging,[ref]$tokens,[ref]$errors)
if ($errors.Count) { throw 'Downloaded script has syntax errors; installed files have not changed.' }
$stamp=Get-Date -Format 'yyyyMMdd-HHmmss-ffff'
$scriptBackup=$installed+'.backup-'+$stamp
$configBackup=$configPath+'.backup-'+$stamp
Copy-Item $installed $scriptBackup
Copy-Item $configPath $configBackup
# Old versions can stop their manager only via Stop; this preserves session/photos/ledger.
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $installed -Action Stop
if ($LASTEXITCODE -ne 0) { throw 'Stop failed. Update not installed; retry after the current launcher stops.' }
# Staging is beside config.json, so it can safely clean both old recorded tunnels and new tagged orphans.
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $staging -Action TunnelCleanup
if ($LASTEXITCODE -ne 0) { throw 'Tunnel cleanup failed. Installed files have not changed.' }
$hash=[Security.Cryptography.SHA256]::Create()
try { $name=([BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes("$hostName|$root")))).Replace('-','') }
finally { $hash.Dispose() }
$mutex=New-Object System.Threading.Mutex($false,"Local\LIBROCamera-$name")
$locked=$false
$configStage=Join-Path $destination ('config-'+[guid]::NewGuid().ToString()+'.tmp')
try {
    try { $locked=$mutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $locked=$true }
    if (-not $locked) { throw 'A launcher started during update. Stop it and retry. Installed files have not changed.' }
    # Keep host/path/other config fields: encrypted credential identity excludes local port.
    $config | Add-Member -NotePropertyName LocalPort -NotePropertyValue $LocalPort -Force
    $config | ConvertTo-Json -Depth 20 | Set-Content $configStage -Encoding UTF8
    try {
        [IO.File]::Replace($staging,$installed,[NullString]::Value)
        [IO.File]::Replace($configStage,$configPath,[NullString]::Value)
    } catch {
        Copy-Item -Force $scriptBackup $installed
        Copy-Item -Force $configBackup $configPath
        throw
    }
} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
Write-Host "Updated: Windows 127.0.0.1:$LocalPort -> Pi 127.0.0.1:8765"
Write-Host 'VS Code forwarding on 8765 is unchanged. Existing AI/Backend/Stop shortcuts and encrypted API keys are preserved.'
Write-Host "Backups: $scriptBackup | $configBackup"
Write-Host "Open the existing LIBRO Camera - Backend shortcut. Browser: http://127.0.0.1:$LocalPort/"
Write-Host 'Close old launcher windows that are left at a PowerShell prompt.'

Write-Host 'Key input fix installed: Enter never shuts down LIBRO. Use the existing Stop shortcut.'
