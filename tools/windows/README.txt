LIBRO camera launcher - Windows + Raspberry Pi 5 (VS Code Remote SSH)

Files on Pi (persistent across reboot)
  /home/pi/HW/tools/camera_launcher.py
  /home/pi/HW/tools/windows/LIBRO-Camera.ps1
  /home/pi/HW/tools/windows/Install-LIBRO.ps1

1. Windows prerequisites
  Use Windows PowerShell 5.1 and Windows OpenSSH Client (ssh.exe).
  Reuse the Host alias in the SSH config already used by VS Code Remote SSH.
  Example: libro-pi, or pi@192.168.x.x. No API key belongs in SSH config.
  In Windows terminal, first run: ssh libro-pi
  Verify/accept the Pi host fingerprint and confirm login works.
  The desktop launcher uses SSH public-key authentication (BatchMode=yes).
  If your setup only uses an SSH password, first configure SSH key login;
  encrypted private keys should be unlocked through Windows ssh-agent.
  Do not disable host key verification.

2. Copy scripts to Windows
  In VS Code Explorer open /home/pi/HW/tools/windows, select files and Download:
    Install-LIBRO.ps1, LIBRO-Camera.ps1, README.txt
  Save together, e.g. C:\Users\YOURNAME\Downloads\LIBRO
  Alternatively in Windows PowerShell (replace libro-pi with your SSH alias):
    scp -r libro-pi:/home/pi/HW/tools/windows "$env:USERPROFILE\Downloads\LIBRO"

3. Install desktop shortcuts
  Open Windows PowerShell in the downloaded folder and run:
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Install-LIBRO.ps1 -SshHost libro-pi
  Replace libro-pi with YOUR existing VS Code SSH Host alias.
  Scripts install to %LOCALAPPDATA%\LIBROCamera.
  Two desktop shortcuts are created:
    LIBRO Camera - Backend  original backend / outputs/openapi-preview
    LIBRO Camera - Stop     stops the managed Pi server and this launcher's tunnel
  No administrator access or machine-wide execution-policy change is needed.

4. Daily use
  Close an old manually started camera server first (Ctrl+C in its Pi terminal).
  VS Code keeps local port 8765. The desktop launcher uses a separate local port 8767.
  Double-click the shortcut for the correct server mode.
  Enter that server's API key at the hidden prompt. The key is NOT saved by default.
  SSH forwards Windows 127.0.0.1:8767 -> Pi 127.0.0.1:8765 automatically.
  Only after the remote launcher is ready AND the web page returns HTTP 200
  does the default browser open at http://127.0.0.1:8767/.
  Keep the launcher window open while using the camera.
  Use the blue capture-and-send button in the web page.
  Existing session/files/retry behavior is unchanged; do not recreate unknown sessions.
  A saved session is reused. If it is already ended, start a new session in the web UI.
  Finish the scan session in the web UI, then press Enter in the launcher to stop.
  The Stop shortcut is also available. Stopping the program does NOT report COMPLETED.
  Modes cannot run together; stop the first mode before selecting the other.

5. Optional Windows-only encrypted API key storage
  The default is hidden input on EVERY launch. To remember a mode's key:
    & "$env:LOCALAPPDATA\LIBROCamera\LIBRO-Camera.ps1" -Action SaveKey -Mode backend
  Only the backend key is used. Export-Clixml uses Windows DPAPI protection
  tied to this Windows user and machine; no plaintext API key file is written.
  The encrypted files live under %LOCALAPPDATA%\LIBROCamera, outside the HW repo.
  They cannot be copied to a different user/machine to decrypt there.
  On launch, the key travels only through encrypted SSH stdin, then Pi process memory
  and the server child's environment. It is not a command argument or Git file.
  To remove remembered keys:
    & "$env:LOCALAPPDATA\LIBROCamera\LIBRO-Camera.ps1" -Action ForgetKey -Mode backend
  If your execution policy blocks these commands, prefix with:
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File <full script path> ...

6. Port conflicts / status / recovery
  The launcher refuses occupied ports rather than terminating unknown processes.
  VS Code: local 8765 -> Pi 8765. Desktop: local 8767 -> Pi 8765.
  Install and Update default to LocalPort=8767. Existing installations must run Update.
  Config: %LOCALAPPDATA%\LIBROCamera\config.json.
  The Pi continues to use 8765; browser opening follows the configured Windows port.
  The file has only SshHost, RemoteRoot, LocalPort; never put API keys in it.
  Pi terminal status: python3 /home/pi/HW/tools/camera_launcher.py status
  Pi terminal stop:   python3 /home/pi/HW/tools/camera_launcher.py stop
  Direct Pi start:    python3 /home/pi/HW/tools/camera_launcher.py start --mode backend
  Direct backend:     python3 /home/pi/HW/tools/camera_launcher.py start --mode backend
  A Pi lock prevents duplicate camera servers. A Windows host/path mutex prevents
  duplicate managers even when local ports differ. Stop validates PID and start time.
  Recorded orphans are stopped only after their PID/start time/process name match.
  Tagged orphans are stopped only after matching LIBRO identity, Windows owner and
  creation time. VS Code/unrelated SSH processes are never terminated by port number.
  An occupied port with no verified LIBRO owner is reported and left untouched.
  No force-kill, reset, merge, or deletion of photo/session/ledger is used.
  Backend health/auth failure is recorded but does not prevent local web startup.
  SSH, local web readiness and verified tunnel checks still gate browser opening.
  No backend session is created automatically on shortcut launch. Use the session controls when online.
  Use the local-save button offline, then explicitly send selected saved photos after recovery.
  Saved photos are never uploaded automatically. Green/yellow/red show backend status.
  The admin page (btnShoot) and legacy page (upload) are both recognized by browser readiness checks.
  Shortcut start uses --detach: SSH EOF, Wi-Fi loss and terminal closure no longer stop Pi.
  The tunnel uses ServerAliveInterval=10, ServerAliveCountMax=3 and TCPKeepAlive=yes.
  A lost tunnel reconnects automatically (1/2/4/8/15 second retry delay).
  Keep the launcher window open; laptop sleep suspends forwarding until Windows wakes.
  Only the Stop shortcut explicitly stops the Pi server; Enter never stops it.
  Key input completes before the SSH start process is launched, so typing time cannot exhaust its startup timeout.
  Reopening the shortcut reuses that server/session. It never retries saved uploads silently.
  Browser camera/session status recovers automatically when the same local port reconnects.
  Unexpected app exits are restarted by the independent Pi supervisor, with the same files.
  HTTP watchdog restarts a nonresponsive app after 3 failed checks, avoiding two camera owners.
  Windows log: %LOCALAPPDATA%\LIBROCamera\connection.log (rotated, no API key).
  Pi log: /home/pi/HW/outputs/launcher/server.log (rotated, credentials redacted).
  Stop requests gracefully release the camera. A blocked camera driver may take longer;
  the launcher will not force-kill it. Existing unmanaged servers are left untouched.
  Windows SSH options include keepalives to detect a lost Pi connection.
  The launcher does not auto-start on Pi boot; it remains installed for on-demand use.

7. Existing backend restoration
  Stop Backend mode and select the Backend shortcut, using the backend API key.
  Per-process environment overrides do not change your shell's existing settings.
  Future server-origin changes must follow client.py's existing approved-origin policy.

Validation
  Pi supervisor tests use a fake child and mock health, never the real camera/server.
  Windows scripts must be run on your Windows laptop for final SSH/DPAPI/browser checks.
  No API keys, camera files, or credentials are bundled with these scripts.

8. Update an existing Windows installation (preserve shortcuts/config/encrypted keys)
  In Windows PowerShell:
    $d=Join-Path $env:LOCALAPPDATA 'LIBROCamera'
    $c=Get-Content (Join-Path $d 'config.json') -Raw | ConvertFrom-Json
    scp "$($c.SshHost):$($c.RemoteRoot)/tools/windows/Update-LIBRO.ps1" "$env:TEMP\Update-LIBRO.ps1"
    if ($LASTEXITCODE -ne 0) { throw 'Download failed' }
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$env:TEMP\Update-LIBRO.ps1" -LocalPort 8767
  Download/parse happens before stopping the old launcher. Script/config are backed up.
  Update installs the latest launcher and changes only LocalPort to 8767 in config.
  Host/path/other settings and credential-*.clixml are preserved. Existing shortcuts stay.
  Close the old launcher window after Stop, then open the existing Backend shortcut.
  Browser URL: http://127.0.0.1:8767/ . Pi server remains on 8765.
  Stop does not finish the scan session. Existing photos, ledger and credentials stay intact.
  A desktop shortcut still pointing to the old installed script must receive this update.
  Windows real Wi-Fi/sleep/DPAPI validation requires the actual laptop.

9. One-paste update command (Windows PowerShell, existing installation)
  & {
    $d = Join-Path $env:LOCALAPPDATA 'LIBROCamera'
    $c = Get-Content (Join-Path $d 'config.json') -Raw | ConvertFrom-Json
    $u = Join-Path $env:TEMP ('Update-LIBRO-' + [guid]::NewGuid().ToString() + '.ps1')
    & scp.exe "$($c.SshHost):$($c.RemoteRoot)/tools/windows/Update-LIBRO.ps1" $u
    if ($LASTEXITCODE -ne 0) { throw 'Update download failed; nothing installed.' }
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $u -LocalPort 8767
    if ($LASTEXITCODE -ne 0) { throw 'Update failed; read the error above.' }
  }
  This is one command block: paste it all once. No administrator access is required.
  Update gracefully stops the old camera program but does not finish/delete its session.
  Open the existing Backend shortcut after update; the saved session is reused.
  A new installation also defaults to 8767. No new API key registration is needed.

10. Key input / unexpected immediate shutdown fix (2026-12-04)
  The launcher no longer reads Console.ReadKey/KeyAvailable to interpret Enter as Stop.
  Use the existing LIBRO Camera - Stop shortcut to stop the server and tunnel.
  Read-Host / saved-key import completes before the SSH startup process is created.
  This removes console input overlap and avoids waiting for a key inside a running SSH request.
  The update command in section 9 installs this fix without replacing shortcuts or credentials.
  The credential-backend.clixml file in %LOCALAPPDATA%\LIBROCamera is preserved.
  A hidden 'not saved' prompt means that file was absent in the installation being launched.
  Saved-key decryption/identity failures produce an explicit error; existing credentials are never silently replaced.
  If no key was saved and you want automatic loading, explicitly run:
    & (Join-Path $env:LOCALAPPDATA 'LIBROCamera\LIBRO-Camera.ps1') -Action SaveKey -Mode backend
  Enter the key only in that hidden prompt, never in the command itself.
  New connection.log entries show CREDENTIAL_SOURCE saved/prompt or CREDENTIAL_LOAD_FAILED,
  plus manager localPort/remotePort and root; no key value is logged.
  Pi logs can confirm clean signal-15 shutdown versus Python startup exceptions.
  Actual Windows console / DPAPI / port 8767 verification still requires the laptop.

AI 직접 연결은 제거되었습니다. 설치기를 다시 실행해 Backend / Stop 바로가기를 갱신하세요. 기존 AI 바로가기는 사용하지 않습니다.

11. LIBRO Shutdown (add-only installer, existing Windows installation)
  Download Install-LIBRO-Shutdown.ps1, LIBRO-Shutdown.ps1 and LIBRO-Camera.ps1 together.
  Run powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Install-LIBRO-Shutdown.ps1
  Only LIBRO-Shutdown.ps1, LIBRO-Shutdown-Stop.ps1 and LIBRO Shutdown.lnk are updated.
  The private Stop helper uses the launcher Stop lifecycle (manager signal, ownership
  checks and mutex) with optional interactive SSH. Installed LIBRO-Camera.ps1 and
  Backend / AI / Stop shortcuts are untouched, as are config, API keys and Pi data.
  Do NOT rerun Install-LIBRO.ps1: that older installer removes the legacy AI link.
  Installation never runs Stop or shutdown. Cancel at confirmation does nothing.
  Existing config.json SshHost is reused verbatim, with the same resolved ssh.exe,
  user SSH config, IdentityFile and agent; no IP, user or key is hardcoded.
  Backend uses BatchMode=yes, ConnectTimeout=10 and SSH-config host verification.
  Old Shutdown used BatchMode=yes, ConnectTimeout=5 and StrictHostKeyChecking=yes.
  Direct ssh -o ConnectTimeout=10 pi@172.20.10.10 allows interactive authentication;
  its success does not establish that the configured SshHost/key works in batch mode.
  New Shutdown first tries batch authentication with Backend's timeout/keepalives,
  then permits OpenSSH console password/key-passphrase prompts if needed. It prints
  the actual target and SSH errors. Stop uses the same authentication selection.
  StrictHostKeyChecking=yes remains enforced: unknown/changed host keys fail closed.
  Check in Windows (read-only, no shutdown):
    $c=Get-Content "$env:LOCALAPPDATA\LIBROCamera\config.json" -Raw | ConvertFrom-Json
    ssh -G $c.SshHost
    ssh -G pi@172.20.10.10
  Compare hostname, user, port, identityfile, identitiesonly, proxyjump and batchmode.
  If config uses an alias, inspect that alias's user SSH config rather than silently
  replacing it with an IP or changing config.json (saved API identity depends on it).
  After confirmation/preflight/Stop/mutex, SSH allocates a terminal and runs
  /usr/bin/sudo -v followed by /usr/bin/sudo -n /usr/sbin/shutdown -h now. SSH/sudo own visible console prompts; scripts
  never read/store passwords or send them in arguments, files, logs or via sudo -S.
  sudo may use its normal timestamp policy. No sudoers changes are needed or made.
  An SSH exit other than 0 never confirms acceptance, even after a disconnect.
  The script then observes 3 failed batch SSH probes within a 90-second window.
  Offline SSH alone cannot prove physical poweroff. The final dialog explicitly
  asks you to wait and verify stopped activity / Pi 5 standby LED before unplugging.
  LED references: https://www.raspberrypi.com/documentation/computers/configuration.html
  Dismiss the final status/error dialog and the execution window closes automatically
  (the shortcut intentionally has no -NoExit). No further console input is needed.

  One-line installation in Windows PowerShell, using the current repository branch:
  & { $ErrorActionPreference='Stop'; $d=Join-Path $env:TEMP ('LIBRO-Shutdown-'+[guid]::NewGuid()); New-Item -ItemType Directory $d | Out-Null; $u='https://raw.githubusercontent.com/2026Libro/HW/feature/8-demo-ui/tools/windows'; foreach($f in @('Install-LIBRO-Shutdown.ps1','LIBRO-Shutdown.ps1','LIBRO-Camera.ps1')) { Invoke-WebRequest -UseBasicParsing "$u/$f" -OutFile (Join-Path $d $f) }; & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $d 'Install-LIBRO-Shutdown.ps1'); if($LASTEXITCODE -ne 0) { throw 'Installation failed' } }

  Validation for this addition:
  Static control-flow/preservation checks and git diff whitespace checks on Linux.
  Windows PowerShell parsing/runtime, desktop COM shortcut, real SSH/agent/sudo,
  actual poweroff/LED timing and network failure scenarios require the Windows/Pi
  acceptance test. Actual shutdown is never run during automated validation.

12. Shutdown PATH preflight fix (2026-12-11)
  Preflight tests -x /usr/bin/sudo and -x /usr/sbin/shutdown, so a noninteractive
  SSH PATH without /usr/sbin is supported. Neither executable is invoked by the check.
  Exit 41/42 means sudo/shutdown is missing or not executable; exit 255 means SSH
  connection/authentication failed and permits the existing interactive retry.
  Command-check failures do not trigger authentication retry or Stop.
  Read-only Windows verification using the installed config and same SSH options:
    & (Join-Path $env:LOCALAPPDATA 'LIBROCamera\LIBRO-Shutdown.ps1') -PreflightOnly
  This returns before Stop/mutex/shutdown. It never asks to approve shutdown.
  Use the section 11 one-line installer to update only Shutdown and its private helper.
  Linux validation: exact preflight shell command passed with the reported PATH;
  missing-executable cases returned 41/42 with the expected diagnostic markers.
  Windows PowerShell/OpenSSH execution must be verified on the Windows laptop.
  No actual shutdown was executed during validation.
