[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$state = Join-Path $PSScriptRoot '.runtime\services.json'
if (!(Test-Path $state)) { Write-Host 'No launcher-managed services.'; return }
$parsed = ConvertFrom-Json -InputObject (Get-Content -Raw -LiteralPath $state)
# Windows PowerShell 5.1 keeps a JSON root array nested as one pipeline object.
# Enumerate it explicitly so each PID is checked and stopped independently.
$services = foreach ($service in $parsed) { $service }
if ($services.Count -gt 0 -and $services[0].port -ge 8000 -and $services[0].port -le 58000) {
    $status = $null
    try {
        $status = Invoke-RestMethod -DisableKeepAlive -TimeoutSec 3 -Uri "http://127.0.0.1:$([int]$services[0].port)/ingestion/status"
    } catch { Write-Verbose 'Knowledge service not responding.' }
    if ($status.status -eq 'running') { throw 'Ingestion is running. Stop after it has finished.' }
}
$allowed = @((Get-Command node.exe).Source)
foreach ($folder in 'task1-knowledge-brain','task2-inbox-agent','task3-meeting-to-scope') {
    $allowed += Join-Path $PSScriptRoot "$folder\.venv\Scripts\python.exe"
}
[array]::Reverse($services)
foreach ($service in $services) {
    $process = Get-Process -Id $service.id -ErrorAction SilentlyContinue
    if (!$process) { continue }
    if ($allowed -notcontains $process.Path -or $process.Path -ne $service.exe -or
        "$($process.StartTime.ToUniversalTime().Ticks)" -ne $service.ticks) {
        Write-Warning "Skipping changed PID $($service.id)."
        continue
    }
    # The Windows venv launcher can own a separate interpreter process.
    if ($process.ProcessName -eq 'python') {
        $children = Get-CimInstance Win32_Process -Filter "ParentProcessId=$($process.Id) AND Name='python.exe'"
        foreach ($child in $children) {
            if ($child.CommandLine -match ('-m uvicorn api:app .*--port ' + [int]$service.port + '(\s|$)')) {
                $live = Get-Process -Id $child.ProcessId -ErrorAction SilentlyContinue
                if ($live -and $live.StartTime -ge $process.StartTime -and $live.Path -eq $child.ExecutablePath) {
                    Stop-Process -InputObject $live -ErrorAction SilentlyContinue
                }
            }
        }
    }
    $process.Refresh()
    if (!$process.HasExited) { Stop-Process -InputObject $process }
}
Remove-Item -LiteralPath $state
Write-Host 'Stopped launcher-managed services.'
