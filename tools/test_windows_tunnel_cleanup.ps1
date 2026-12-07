param([string]$Launcher=(Join-Path $PSScriptRoot 'windows/LIBRO-Camera.ps1'))
$ErrorActionPreference='Stop'
$e=$null;$t=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Launcher,[ref]$t,[ref]$e)
foreach($f in $ast.FindAll({param($n) $n -is [Management.Automation.Language.FunctionDefinitionAst]},$true)) {
 if($f.Name -in @('Stop-RecordedTunnel','Remove-OrphanTunnels')){Invoke-Expression $f.Extent.Text}
}
function Write-ConnectionLog {param($message)}
function Get-CurrentUserSid {return 'owner'}
$global:killed=@()
function Stop-Process {param($Id,$ErrorAction) $global:killed+= $Id}
$now=[datetime]::UtcNow
function Get-Process {param($Id,$ErrorAction)
 if($Id -eq 0){throw 'PID zero must not be inspected'}
 $name=if($Id -eq 5){'code'}else{'ssh'}
 $obj=[pscustomobject]@{Id=$Id;ProcessName=$name;StartTime=$now}
 $obj | Add-Member ScriptMethod WaitForExit {param($timeout) return $true}
 return $obj
}
$tunnelTag='SetEnv=LIBRO_TUNNEL=verified'
function Get-CimInstance {param($ClassName,$Filter)
 foreach($id in 1..6){
 $command=if($id -eq 2){'ssh -L 8765:127.0.0.1:8765 vscode'}else{"ssh -o $tunnelTag -N"}
 $created=if($id -eq 4){$now.AddSeconds(-1)}else{$now}
 [pscustomobject]@{ProcessId=$id;CommandLine=$command;CreationDate=$created}
 }
}
function Invoke-CimMethod {param($InputObject,$MethodName)
 return [pscustomobject]@{ReturnValue=0;Sid=$(if($InputObject.ProcessId -eq 3){'other-user'}else{'owner'})}
}
Remove-OrphanTunnels
if(($global:killed -join ',') -ne '1,6'){throw "Unsafe orphan cleanup: $global:killed"}
$global:killed=@()
Stop-RecordedTunnel ([pscustomobject]@{Pid=0;StartTicks='zero'})
Stop-RecordedTunnel ([pscustomobject]@{Pid=7;StartTicks='wrong'})
if($global:killed.Count){throw 'Stale record killed a process'}
Stop-RecordedTunnel ([pscustomobject]@{Pid=7;StartTicks=$now.ToUniversalTime().Ticks.ToString()})
if(($global:killed -join ',') -ne '7'){throw 'Valid recorded tunnel not cleaned'}
'PASS: orphan marker/owner/start time/process name; VS Code and unrelated processes retained; PID reuse rejected'
