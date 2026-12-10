[CmdletBinding()]
param(
    [ValidateSet('Start','Stop','SaveKey','ForgetKey','TunnelCleanup')][string]$Action = 'Start',
    [ValidateSet('backend')][string]$Mode = 'backend',
    [switch]$InteractiveStop
)
$ErrorActionPreference = 'Stop'
if ($InteractiveStop -and $Action -ne 'Stop') { throw 'InteractiveStop is only allowed for Stop.' }
$base = Split-Path -Parent $MyInvocation.MyCommand.Path
$config = Get-Content (Join-Path $base 'config.json') -Raw | ConvertFrom-Json
$sshHostName = [string]$config.SshHost
$remoteRoot = [string]$config.RemoteRoot
$localPort = [int]$config.LocalPort
if ($sshHostName -notmatch '^[A-Za-z0-9_][A-Za-z0-9_.@-]*$' -or $remoteRoot -notmatch '^/[A-Za-z0-9_./-]+$' -or $localPort -lt 1024 -or $localPort -gt 65535) { throw 'Invalid config.json values.' }
$ssh = (Get-Command ssh.exe -ErrorAction Stop).Source
$remoteLauncher = "$remoteRoot/tools/camera_launcher.py"
$keyPath = Join-Path $base "credential-$Mode.clixml"
$runtimePath = Join-Path $base 'runtime.json'
$keyIdentity = "${sshHostName}|${remoteRoot}|${Mode}"
$sshOptions = @('-T','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=10','-o','ServerAliveCountMax=3','-o','TCPKeepAlive=yes')


$stopPath = Join-Path $base 'stop-request.json'
$logPath = Join-Path $base 'connection.log'
$instance = [guid]::NewGuid().ToString()
$secure = $null
# One reconnect manager per host/path, across backend shortcuts.
$hash = [Security.Cryptography.SHA256]::Create()
try { $name = ([BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes("$sshHostName|$remoteRoot")))).Replace('-','') }
finally { $hash.Dispose() }
$tunnelTag = "SetEnv=LIBRO_TUNNEL=$name"
function Write-ConnectionLog([string]$message) {
    try {
        if ((Test-Path $logPath) -and (Get-Item $logPath).Length -gt 1MB) {
            Move-Item -Force $logPath "$logPath.1"
        }
        Add-Content -LiteralPath $logPath -Value ("{0:o} {1}" -f (Get-Date), $message) -Encoding UTF8
    } catch { }
}
function New-SshProcess([string[]]$arguments) {
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.FileName = $ssh
    $info.Arguments = ($arguments | ForEach-Object { '"' + $_ + '"' }) -join ' '
    $info.UseShellExecute = $false
    $info.RedirectStandardInput = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.CreateNoWindow = $true
    $p = New-Object System.Diagnostics.Process
    $p.StartInfo = $info
    [void]$p.Start()
    return $p
}
function Initialize-ApiKey {
    if ($script:secure) { return }
    if (Test-Path $keyPath) {
        try { $credential = Import-Clixml -LiteralPath $keyPath }
        catch {
            Write-ConnectionLog 'CREDENTIAL_LOAD_FAILED: saved key could not be decrypted for this Windows user'
            throw 'Cannot read saved API key. Use this installation with the original Windows user, or explicitly save the key again with -Action SaveKey -Mode backend.'
        }
        if ($credential.UserName -ne $keyIdentity) {
            Write-ConnectionLog 'CREDENTIAL_IDENTITY_MISMATCH: host/path/mode differ'
            throw 'Saved key belongs to another host/path/mode. Check config.json before using SaveKey.'
        }
        $script:secure = $credential.Password
        Write-ConnectionLog "CREDENTIAL_SOURCE saved mode=$Mode"
    } else {
        Write-ConnectionLog "CREDENTIAL_SOURCE prompt mode=$Mode; no saved key found in this installation"
        $script:secure = Read-Host "API key for $Mode (hidden; not saved)" -AsSecureString
    }
    if (-not $script:secure -or $script:secure.Length -eq 0) { throw 'Empty API key.' }
}
function Invoke-Remote([string]$command, [bool]$sendKey = $false) {
    # Finish interactive input BEFORE starting SSH: typing time must not consume
    # the remote startup deadline. Enter is never a shutdown command.
    if ($sendKey) { Initialize-ApiKey }
    if ($InteractiveStop) {
        # Native SSH owns the console password/passphrase prompt; never capture secrets.
        $ErrorActionPreference = 'Continue'
        & $ssh -T -o BatchMode=no -o StrictHostKeyChecking=yes -o ConnectTimeout=10 -o ServerAliveInterval=10 -o ServerAliveCountMax=3 -o TCPKeepAlive=yes $sshHostName "python3 $remoteLauncher $command"
        if ($LASTEXITCODE -ne 0) { throw 'Interactive SSH Stop failed. Pi shutdown was not requested.' }
        return
    }
    $p = New-SshProcess ($sshOptions + @($sshHostName, "python3 $remoteLauncher $command"))
    $outTask = $p.StandardOutput.ReadToEndAsync()
    $errTask = $p.StandardError.ReadToEndAsync()
    try {
        if ($sendKey) {
            $pointer = [IntPtr]::Zero
            try {
                $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($script:secure)
                $plainKey = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer)
                if ($plainKey -notmatch '^[\x20-\x7e]{1,4096}$') { throw 'Invalid API key.' }
                $p.StandardInput.WriteLine($plainKey)
            } finally {
                $plainKey = $null
                if ($pointer -ne [IntPtr]::Zero) { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer) }
            }
        }
        $p.StandardInput.Close()
        if (-not $p.WaitForExit(45000)) { $p.Kill(); $p.WaitForExit(); throw 'SSH control request timed out.' }
        $outputText = $outTask.GetAwaiter().GetResult()
        $errorText = $errTask.GetAwaiter().GetResult()
        if ($p.ExitCode -ne 0) {
            Write-ConnectionLog "CONTROL_FAILED exit=$($p.ExitCode) stderr=$errorText stdout=$outputText"
            throw 'SSH control request failed. See connection.log and Pi server.log.'
        }
        return $outputText
    } finally {
        if (-not $p.HasExited) { $p.Kill(); $p.WaitForExit() }
        $p.Dispose()
    }
}
function Get-RemoteState {
    return ((Invoke-Remote 'status') | ConvertFrom-Json)
}
function Stop-RecordedTunnel($run) {
    if (-not $run -or -not $run.Pid -or -not $run.StartTicks) { return }
    $tunnel = Get-Process -Id $run.Pid -ErrorAction SilentlyContinue
    if ($tunnel -and $tunnel.ProcessName -eq 'ssh' -and $tunnel.StartTime.ToUniversalTime().Ticks.ToString() -eq [string]$run.StartTicks) {
        Stop-Process -Id $tunnel.Id -ErrorAction Stop
        if (-not $tunnel.WaitForExit(5000)) { throw 'The recorded tunnel has not released its port yet.' }
        Write-ConnectionLog "TUNNEL_CLEANUP recorded_pid=$($tunnel.Id)"
    }
}
function Get-CurrentUserSid { return [Security.Principal.WindowsIdentity]::GetCurrent().User.Value }
function Remove-OrphanTunnels {
    # Marker + Windows owner + creation time prove this is our tunnel, not VS Code.
    if (-not (Get-Command Get-CimInstance -ErrorAction SilentlyContinue)) { return }
    $sid = Get-CurrentUserSid
    foreach ($entry in @(Get-CimInstance Win32_Process -Filter "Name='ssh.exe'")) {
        if (-not $entry.CommandLine -or -not $entry.CommandLine.Contains($tunnelTag)) { continue }
        $ownership = Invoke-CimMethod -InputObject $entry -MethodName GetOwnerSid
        if ($ownership.ReturnValue -ne 0 -or $ownership.Sid -ne $sid) { continue }
        $p = Get-Process -Id $entry.ProcessId -ErrorAction SilentlyContinue
        if (-not $p -or $p.ProcessName -ne 'ssh') { continue }
        $created = ([datetime]$entry.CreationDate).ToUniversalTime()
        if ([Math]::Abs(($p.StartTime.ToUniversalTime() - $created).TotalMilliseconds) -ge 1) { continue }
        Stop-Process -Id $p.Id -ErrorAction Stop
        if (-not $p.WaitForExit(5000)) { throw 'An orphan LIBRO tunnel is still releasing its port.' }
        Write-ConnectionLog "TUNNEL_CLEANUP tagged_pid=$($p.Id)"
    }
}
function Read-Runtime {
    if (-not (Test-Path $runtimePath)) { return $null }
    try { return (Get-Content $runtimePath -Raw | ConvertFrom-Json) }
    catch { Write-ConnectionLog 'RUNTIME_INVALID: using tagged tunnel ownership instead'; return $null }
}
function Test-StopRequested {
    if (Test-Path $stopPath) {
        try { return ((Get-Content $stopPath -Raw | ConvertFrom-Json).Instance -eq $instance) } catch { }
    }
    return $false
}
if ($Action -eq 'SaveKey') {
    $secure = Read-Host "API key for $Mode (hidden; encrypted for this Windows user only)" -AsSecureString
    if ($secure.Length -eq 0) { throw 'Empty key.' }
    $credential = New-Object System.Management.Automation.PSCredential($keyIdentity, $secure)
    $credential | Export-Clixml -LiteralPath $keyPath
    Write-Host 'Key encrypted with Windows DPAPI. It is not copied to the Pi or source files.'
    return
}
if ($Action -eq 'ForgetKey') {
    if (Test-Path $keyPath) { Remove-Item -LiteralPath $keyPath }
    Write-Host 'Saved key removed.'
    return
}

if ($Action -eq 'Stop') {
    $run=$null
    if (Test-Path $runtimePath) {
        $run = Read-Runtime
        @{Instance=$run.Instance} | ConvertTo-Json | Set-Content $stopPath -Encoding UTF8
        # Prevent the reconnect manager from starting the server again before remote stop.
        for ($i=0; $i -lt 250; $i++) {
            if (-not (Test-Path $runtimePath)) { break }
            $current=Get-Content $runtimePath -Raw | ConvertFrom-Json
            if ($current.Instance -ne $run.Instance) { break }
            $owner=$null
            if ($run.OwnerPid) { $owner=Get-Process -Id $run.OwnerPid -ErrorAction SilentlyContinue }
            if (-not $owner -or $owner.StartTime.ToUniversalTime().Ticks.ToString() -ne [string]$run.OwnerTicks) { break }
            Start-Sleep -Milliseconds 200
        }
        if ($i -ge 250) { throw 'Connection manager has not acknowledged Stop yet. Retry after its current SSH request finishes.' }
    }
    $stopMutex=New-Object System.Threading.Mutex($false, "Local\LIBROCamera-$name")
    $stopLocked=$false
    try {
        try { $stopLocked=$stopMutex.WaitOne(5000) } catch [System.Threading.AbandonedMutexException] { $stopLocked=$true }
        if (-not $stopLocked) { throw 'Connection manager is still active. Wait for its SSH request to finish, then retry the Stop shortcut.' }
        Stop-RecordedTunnel $run
        Remove-OrphanTunnels
        Write-Host (Invoke-Remote 'stop')
        Write-Host 'LIBRO stopped. Photos and session records are preserved.'
    } finally {
        if ($stopLocked) { $stopMutex.ReleaseMutex() }
        $stopMutex.Dispose()
    }
    return
}

$mutex = New-Object System.Threading.Mutex($false, "Local\LIBROCamera-$name")
$locked = $false
$process = $null
$explicitStop = $false
try {
    try { $locked = $mutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $locked = $true }
    if (-not $locked) { Write-Host 'LIBRO is already connecting/running. Use the existing window or Stop shortcut.'; return }
    if (Test-Path $runtimePath) {
        Stop-RecordedTunnel (Read-Runtime)
    }
    Remove-OrphanTunnels
    if ($Action -eq 'TunnelCleanup') {
        if (Test-Path $runtimePath) { Remove-Item $runtimePath }
        Write-Host 'Managed local tunnels cleaned. Pi server and scan session unchanged.'
        return
    }
    $listener = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $localPort)
    try { $listener.Start() } catch { throw "Local port $localPort is occupied. The process is not a verified LIBRO orphan and was left untouched. VS Code should use 8765; the desktop launcher should use 8767." }
    finally { $listener.Stop() }
    $owner = Get-Process -Id $PID
    function Save-Runtime {
        $tunnelId = 0; $ticks = ''
        if ($script:process -and -not $script:process.HasExited) { $tunnelId=$script:process.Id; $ticks=$script:process.StartTime.ToUniversalTime().Ticks.ToString() }
        $record=@{Pid=$tunnelId;StartTicks=$ticks;Mode=$Mode;Instance=$instance;OwnerPid=$PID;OwnerTicks=$owner.StartTime.ToUniversalTime().Ticks.ToString();LocalPort=$localPort;RemotePort=8765;TunnelTag=$tunnelTag}
        $temporary=Join-Path $base ("runtime-$instance.tmp")
        $record | ConvertTo-Json | Set-Content $temporary -Encoding UTF8
        if (Test-Path $runtimePath) { [IO.File]::Replace($temporary,$runtimePath,[NullString]::Value) }
        else { [IO.File]::Move($temporary,$runtimePath) }
    }
    Save-Runtime
    $url = "http://127.0.0.1:$localPort/"
    $browserOpened = $false
    $retryAt = Get-Date
    $checkAt = Get-Date
    $delay = 1
    Write-Host 'LIBRO connects automatically. Network failures do not stop the Pi camera server.'
    Write-Host 'Use LIBRO Camera - Stop for an explicit shutdown. Enter does not stop the server. Keep this window open for forwarding.'
    Write-ConnectionLog "MANAGER_START mode=$Mode pid=$PID localPort=$localPort remotePort=8765 root=$remoteRoot"
    while ($true) {
        if (Test-StopRequested) { $explicitStop=$true; break }
        if ($process -and $process.HasExited) {
            Write-ConnectionLog "TUNNEL_EXIT code=$($process.ExitCode) stderr=$($stderr.GetAwaiter().GetResult())"
            $process.Dispose(); $process=$null
            Save-Runtime
            $retryAt=(Get-Date).AddSeconds($delay)
            $delay=[Math]::Min(15,$delay*2)
            Write-Host 'SSH tunnel disconnected. Reconnecting automatically; saved images/session are retained.'
        }
        if ((Get-Date) -ge $checkAt -and (Get-Date) -ge $retryAt) {
            try {
                $state = Get-RemoteState
                if ($state.pid -and $state.mode -ne $Mode) { throw "MODE_CONFLICT: Pi is running $($state.mode). Stop it before changing mode." }
                if (-not $state.pid) {
                    if (Test-StopRequested) { $explicitStop=$true; break }
                    [void](Invoke-Remote "start --mode $Mode --detach --key-stdin" $true)
                    $state=Get-RemoteState
                }
                if (-not $process) {
                    $process=New-SshProcess ($sshOptions + @('-o','ExitOnForwardFailure=yes','-o',$tunnelTag,'-N','-L',"127.0.0.1:${localPort}:127.0.0.1:8765",$sshHostName))
                    $stdout=$process.StandardOutput.ReadToEndAsync()
                    $stderr=$process.StandardError.ReadToEndAsync()
                    $process.StandardInput.Close()
                    Save-Runtime
                    Write-ConnectionLog "TUNNEL_START pid=$($process.Id)"
                }
                if ($state.ready) {
                    $page=Invoke-WebRequest -UseBasicParsing -Uri $url -TimeoutSec 2
                    if ($page.StatusCode -eq 200 -and $page.Content -match '(?i)LIBRO' -and $page.Content -match 'id="(upload|btnShoot)"') {
                        if (-not $browserOpened) { Start-Process $url; $browserOpened=$true; Write-Host "LIBRO ready: $url" }
                        $delay=1
                    }
                }
                $checkAt=(Get-Date).AddSeconds(15)
            } catch {
                if ($_.Exception.Message -like 'MODE_CONFLICT:*') { throw }
                Write-ConnectionLog "RECONNECT_PENDING $($_.Exception.Message)"
                $retryAt=(Get-Date).AddSeconds($delay)
                $checkAt=$retryAt
                $delay=[Math]::Min(15,$delay*2)
            }
        }
        Start-Sleep -Milliseconds 250
    }
} finally {
    if ($explicitStop) {
        try { Write-Host (Invoke-Remote 'stop') } catch { Write-Warning 'Pi is unreachable. The server may still be running. Use Stop again after reconnecting.' }
    }
    if ($process) {
        if (-not $process.HasExited) { $process.Kill(); $process.WaitForExit() }
        $process.Dispose()
    }
    if ($locked) {
        if (Test-Path $runtimePath) {
            try { if ((Get-Content $runtimePath -Raw | ConvertFrom-Json).Instance -eq $instance) { Remove-Item $runtimePath } } catch { }
        }
        $mutex.ReleaseMutex()
    }
    $mutex.Dispose()
    if ($secure) { $secure.Dispose() }
    Write-ConnectionLog "MANAGER_END explicitStop=$explicitStop; Pi survives unexpected terminal/network closure"
}
