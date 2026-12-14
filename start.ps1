[CmdletBinding()]
param([ValidateRange(0,50000)][int]$PortOffset=0)
$ErrorActionPreference = 'Stop'
$runtime = Join-Path $PSScriptRoot '.runtime'
$state = Join-Path $runtime 'services.json'
if (Test-Path $state) { throw 'Run .\stop.ps1 before starting again.' }
$names = 'task1-knowledge-brain','task2-inbox-agent','task3-meeting-to-scope','frontend'
$ports = 8000,8001,8002,5173 | ForEach-Object { $_ + $PortOffset }
$active = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port
foreach ($port in $ports) {
    if ($active -contains $port) { throw "Port $port is occupied. Existing services were left alone." }
}
$node = (Get-Command node.exe).Source
if (!(Test-Path "$PSScriptRoot\frontend\node_modules\vite\bin\vite.js")) { throw 'Run .\setup.ps1 first.' }
New-Item -ItemType Directory -Force -Path $runtime | Out-Null
$services = @()
$oldOffset = $env:AI_TECH_PORT_OFFSET
$oldUrl = $env:TASK1_URL
$oldTelemetry = $env:ANONYMIZED_TELEMETRY
try {
    $env:ANONYMIZED_TELEMETRY = 'False'
    $env:AI_TECH_PORT_OFFSET = "$PortOffset"
    if ($PortOffset) { $env:TASK1_URL = "http://127.0.0.1:$($ports[0])" }
    for ($i=0; $i -lt 4; $i++) {
        $dir = Join-Path $PSScriptRoot $names[$i]
        $port = $ports[$i]
        if ($i -lt 3) {
            $exe = Join-Path $dir '.venv\Scripts\python.exe'
            if (!(Test-Path $exe) -or !(Test-Path "$dir\.env")) { throw "Run setup.ps1 for $dir." }
            $arguments = '-m','uvicorn','api:app','--host','127.0.0.1','--port',"$port",'--env-file','.env'
        } else {
            $exe = $node
            $arguments = 'node_modules\vite\bin\vite.js','--host','127.0.0.1','--port',"$port",'--strictPort'
        }
        $process = Start-Process -FilePath $exe -ArgumentList $arguments -WorkingDirectory $dir -PassThru -WindowStyle Hidden -RedirectStandardOutput "$runtime\$port.out.log" -RedirectStandardError "$runtime\$port.err.log"
        $services += [pscustomobject]@{id=$process.Id; ticks="$($process.StartTime.ToUniversalTime().Ticks)"; exe=$exe; port=$port}
        ConvertTo-Json -InputObject $services | Set-Content -Encoding UTF8 -LiteralPath $state
    }
    foreach ($service in $services) {
        $url = "http://127.0.0.1:$($service.port)"
        if ($service.port -ne $ports[3]) { $url += '/health' }
        $deadline = (Get-Date).AddSeconds(120)
        do {
            $process = Get-Process -Id $service.id -ErrorAction SilentlyContinue
            if (!$process -or (Get-Date) -gt $deadline) { throw "Startup failed at $url. See $runtime." }
            try {
                $null = Invoke-WebRequest -UseBasicParsing -DisableKeepAlive -Uri $url -TimeoutSec 3
                break
            } catch {
                if ($service.port -eq $ports[0] -and $_.Exception.Response.StatusCode -eq 503) {
                    Write-Warning 'Knowledge retrieval unavailable. See README for index restoration and check .runtime logs.'
                    break
                }
                Start-Sleep -Milliseconds 500
            }
        } while ($true)
    }
    Write-Host "Dashboard http://127.0.0.1:$($ports[3])"
} catch {
    if (Test-Path $state) { & "$PSScriptRoot\stop.ps1" }
    throw
} finally {
    $env:AI_TECH_PORT_OFFSET = $oldOffset
    $env:TASK1_URL = $oldUrl
    $env:ANONYMIZED_TELEMETRY = $oldTelemetry
}
