# Run from any directory. Only fast-forward the installed checkout.
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$taskName = 'ANI-RSS Subtitle Sidecar'
$task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
$running = $task -and $task.State -eq 'Running'
if ($running -and ($task.Actions.WorkingDirectory -ne $PSScriptRoot -or $task.Actions.Arguments -ne 'sidecar.py serve')) {
    throw 'Scheduled task points to a different installation.'
}
$dirty = git status --porcelain --untracked-files=no
if ($LASTEXITCODE -ne 0 -or $dirty) { throw 'Check local Git changes before updating.' }
git pull --ff-only
if ($LASTEXITCODE -ne 0) { throw 'Git update failed.' }
$python = if ($task) { Join-Path (Split-Path -Parent $task.Actions.Execute) 'python.exe' } else { 'python.exe' }
& $python -m py_compile sidecar.py ass_fonts.py subtitle_language.py auto_update.py
if ($LASTEXITCODE -ne 0) { throw 'Python syntax check failed.' }
& $python -B sidecar.py prepare
if ($LASTEXITCODE -ne 0) { throw 'Could not generate the paired installer.' }
if ($running) {
    $children = Get-CimInstance Win32_Process -Filter "Name='ffmpeg.exe' OR Name='ffprobe.exe'"
    $processId = (Get-NetTCPConnection -State Listen -LocalPort 17790 -LocalAddress 127.0.0.1).OwningProcess
    if ($children | Where-Object ParentProcessId -eq $processId) {
        throw 'Extraction is active. Run update.ps1 again after it finishes.'
    }
    Stop-ScheduledTask -TaskName $taskName
    try {
        $previous = Get-Process -Id $processId -ErrorAction SilentlyContinue
        if ($previous -and !$previous.WaitForExit(8000)) { throw 'Worker did not exit.' }
    } finally {
        Start-ScheduledTask -TaskName $taskName
    }
    $ready = $false
    foreach ($attempt in 1..15) {
        try {
            $response = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:17790/ani-rss-subtitles.user.js' -TimeoutSec 2
            if ($response.StatusCode -eq 200) { $ready = $true; break }
        } catch {
            Start-Sleep -Milliseconds 400
        }
    }
    if (!$ready) { throw 'Updated service did not start. Check the scheduled task.' }
}
Write-Output 'Local update complete. Violentmonkey checks GitHub independently.'
