LIBRO camera launcher - Windows + Raspberry Pi 5 (VS Code Remote SSH)

Files on Pi (persistent across reboot)
  /home/pi/HW/tools/camera_launcher.py
  /home/pi/HW/tools/libro_ai_demo_start.py
  /home/pi/HW/tools/libro_ai_demo_start.original.py  (original /tmp script, unchanged)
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
  Three desktop shortcuts are created:
    LIBRO Camera - AI       temporary AI server / outputs/ai-demo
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
    & "$env:LOCALAPPDATA\LIBROCamera\LIBRO-Camera.ps1" -Action SaveKey -Mode ai
    & "$env:LOCALAPPDATA\LIBROCamera\LIBRO-Camera.ps1" -Action SaveKey -Mode backend
  Keys are separate for AI and backend. Export-Clixml uses Windows DPAPI protection
  tied to this Windows user and machine; no plaintext API key file is written.
  The encrypted files live under %LOCALAPPDATA%\LIBROCamera, outside the HW repo.
  They cannot be copied to a different user/machine to decrypt there.
  On launch, the key travels only through encrypted SSH stdin, then Pi process memory
  and the server child's environment. It is not a command argument or Git file.
  To remove remembered keys:
    & "$env:LOCALAPPDATA\LIBROCamera\LIBRO-Camera.ps1" -Action ForgetKey -Mode ai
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
  Direct Pi start:    python3 /home/pi/HW/tools/camera_launcher.py start --mode ai
  Direct backend:     python3 /home/pi/HW/tools/camera_launcher.py start --mode backend
  Compatible AI:      python3 /home/pi/HW/tools/libro_ai_demo_start.py
  A Pi lock prevents duplicate camera servers. A Windows host/path mutex prevents
  duplicate managers even when local ports differ. Stop validates PID and start time.
  Recorded orphans are stopped only after their PID/start time/process name match.
  Tagged orphans are stopped only after matching LIBRO identity, Windows owner and
  creation time. VS Code/unrelated SSH processes are never terminated by port number.
  An occupied port with no verified LIBRO owner is reported and left untouched.
  No force-kill, reset, merge, or deletion of photo/session/ledger is used.
  If health/auth/camera startup fails, the browser does not open automatically.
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
  Stop AI mode and select the Backend shortcut, using the backend API key.
  Server origins come from APPROVED_ORIGIN / AI_DEMO_ORIGIN in upload/client.py.
  AI mode uses HW_AI_DEMO=1 (no unsupported lookup calls); backend mode uses 0.
  Per-process environment overrides do not change your shell's existing settings.
  Each mode has a separate output directory; never migrate AI session IDs/ledger to BE.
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
  Close the old launcher window after Stop, then open the existing AI shortcut.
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
  Open the existing AI or Backend shortcut after update; the saved session is reused.
  A new installation also defaults to 8767. No new API key registration is needed.

10. Key input / unexpected immediate shutdown fix (2026-12-04)
  The launcher no longer reads Console.ReadKey/KeyAvailable to interpret Enter as Stop.
  Use the existing LIBRO Camera - Stop shortcut to stop the server and tunnel.
  Read-Host / saved-key import completes before the SSH startup process is created.
  This removes console input overlap and avoids waiting for a key inside a running SSH request.
  The update command in section 9 installs this fix without replacing shortcuts or credentials.
  The credential-ai.clixml file in %LOCALAPPDATA%\LIBROCamera is preserved.
  A hidden 'not saved' prompt means that file was absent in the installation being launched.
  Saved-key decryption/identity failures produce an explicit error; existing credentials are never silently replaced.
  If no key was saved and you want automatic loading, explicitly run:
    & (Join-Path $env:LOCALAPPDATA 'LIBROCamera\LIBRO-Camera.ps1') -Action SaveKey -Mode ai
  Enter the key only in that hidden prompt, never in the command itself.
  New connection.log entries show CREDENTIAL_SOURCE saved/prompt or CREDENTIAL_LOAD_FAILED,
  plus manager localPort/remotePort and root; no key value is logged.
  Pi logs can confirm clean signal-15 shutdown versus Python startup exceptions.
  Actual Windows console / DPAPI / port 8767 verification still requires the laptop.
