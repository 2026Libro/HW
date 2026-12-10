[CmdletBinding()]
param()
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Windows.Forms
$base=$PSScriptRoot
$mutex=$null
$locked=$false
function Show-Notice([string]$message, [string]$icon='Information') {
    [void][System.Windows.Forms.MessageBox]::Show($message,'LIBRO Shutdown','OK',$icon)
}
function Invoke-ShutdownSsh([string]$command, [switch]$Interactive) {
    # Inherit the user's SSH config, keys/agent and host-key verification.
    $ErrorActionPreference='Continue'
    if ($Interactive) {
        # Inherit console handles so even prompts without newlines remain visible.
        $arguments=@('-tt','-o','BatchMode=no','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=10','-o','ServerAliveCountMax=3','-o','TCPKeepAlive=yes',$sshHostName,('"'+$command+'"'))
        $process=Start-Process -FilePath $ssh -ArgumentList $arguments -NoNewWindow -Wait -PassThru
        try { return [pscustomobject]@{Code=$process.ExitCode;Text='See SSH console output above.'} }
        finally { $process.Dispose() }
    }
    $terminal='-T'; $batch='BatchMode=yes'
    $result=& $ssh $terminal -o $batch -o StrictHostKeyChecking=yes -o ConnectTimeout=10 -o ServerAliveInterval=10 -o ServerAliveCountMax=3 -o TCPKeepAlive=yes $sshHostName $command 2>&1
    $code=$LASTEXITCODE
    return [pscustomobject]@{Code=$code;Text=($result -join "`n")}
}
try {
    $answer=[System.Windows.Forms.MessageBox]::Show('Stop LIBRO camera and SSH forwarding, then shut down the Raspberry Pi? Unsaved work in other Pi applications should be saved first.','LIBRO Shutdown','OKCancel','Question')
    if ($answer -ne 'OK') { return }
    $config=Get-Content (Join-Path $base 'config.json') -Raw | ConvertFrom-Json
    $sshHostName=[string]$config.SshHost
    $remoteRoot=[string]$config.RemoteRoot
    if ($sshHostName -notmatch '^[A-Za-z0-9_][A-Za-z0-9_.@-]*$' -or $remoteRoot -notmatch '^/[A-Za-z0-9_./-]+$') { throw 'Invalid existing SSH configuration.' }
    $ssh=(Get-Command ssh.exe -ErrorAction Stop).Source
    Write-Host "Using existing config: $sshHostName via $ssh (SSH config, keys and agent inherited)."
    # Preflight before stopping the camera. SSH itself handles interactive secrets.
    $preflight=Invoke-ShutdownSsh 'command -v sudo >/dev/null && command -v shutdown >/dev/null && printf LIBRO_SSH_READY'
    $interactiveStop=$false
    if ($preflight.Code -ne 0 -or $preflight.Text -notmatch 'LIBRO_SSH_READY') {
        Write-Host $preflight.Text
        Write-Host 'Retrying with OpenSSH console authentication. Enter SSH password/key passphrase here if requested. Ctrl+C cancels.'
        $preflight=Invoke-ShutdownSsh 'command -v sudo >/dev/null && command -v shutdown >/dev/null && printf LIBRO_SSH_READY' -Interactive
        $interactiveStop=$true
    }
    if ($preflight.Code -ne 0 -or (-not $interactiveStop -and $preflight.Text -notmatch 'LIBRO_SSH_READY')) { throw "SSH preflight failed for $sshHostName (exit $($preflight.Code)). $($preflight.Text)`nCheck config.json SshHost and ssh -G for this exact host. No shutdown requested." }
    $stopArguments=@('-NoProfile','-ExecutionPolicy','Bypass','-File',(Join-Path $base 'LIBRO-Shutdown-Stop.ps1'),'-Action','Stop')
    if ($interactiveStop) { $stopArguments+='-InteractiveStop' }
    & powershell.exe @stopArguments
    if ($LASTEXITCODE -ne 0) { throw 'LIBRO Stop failed. Pi shutdown was not requested. Review the Stop error and retry.' }
    $hash=[Security.Cryptography.SHA256]::Create()
    try { $name=([BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes("$sshHostName|$remoteRoot")))).Replace('-','') }
    finally { $hash.Dispose() }
    $mutex=New-Object System.Threading.Mutex($false,"Local\LIBROCamera-$name")
    try { $locked=$mutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $locked=$true }
    if (-not $locked) { throw 'LIBRO restarted during shutdown. Stop it and retry.' }
    # Do not infer success from SSH exit 255, even if poweroff caused the disconnect.
    Write-Host 'Sending safe shutdown through SSH...'
    $result=Invoke-ShutdownSsh 'sudo -v && sudo -n shutdown -h now && printf LIBRO_SHUTDOWN_ACCEPTED' -Interactive
    if ($result.Code -ne 0) {
        Write-Host $result.Text
        throw 'Shutdown was NOT confirmed. SSH may have disconnected, or sudo requires authorization. Do not unplug based on this result. Check the Pi. No sudo permission changes were made.'
    }
    Write-Host 'Pi accepted shutdown. Waiting for SSH to become unavailable...'
    $offline=0
    $deadline=(Get-Date).AddSeconds(90)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 3
        $probe=Invoke-ShutdownSsh 'true'
        if ($probe.Code -ne 0) { $offline++ } else { $offline=0 }
        if ($offline -ge 3) { break }
    }
    if ($offline -lt 3) { throw 'Shutdown command was accepted but SSH remains available. Shutdown completion is unverified. Do not unplug; inspect the Pi.' }
    Show-Notice 'The Pi accepted shutdown and SSH is now unavailable. Network loss alone cannot prove poweroff. Wait at least 30 seconds and check the Pi 5 power LED has changed from green to steady red and activity has stopped before disconnecting the power adapter. If the LED stays green or keeps flashing, do not unplug. This window closes after OK.'
} catch {
    Show-Notice ($_.Exception.Message) 'Error'
    exit 1
} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    if ($mutex) { $mutex.Dispose() }
}
