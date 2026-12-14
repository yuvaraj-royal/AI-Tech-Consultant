[CmdletBinding()]
param([string]$Python = 'python', [switch]$BuildIndex, [ValidateRange(0, 10000)][int]$FetchArticles = 0)
$ErrorActionPreference = 'Stop'
function Invoke-SetupCommand {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe failed (exit $LASTEXITCODE)." }
}

$base = & $Python -c "import sys; assert sys.version_info[:2]==(3,12) and sys.maxsize>2**32, 'Use 64-bit Python 3.12'; print(sys._base_executable)"
if ($LASTEXITCODE -ne 0) { throw 'Supply -Python with the path to 64-bit Python 3.12.' }
Invoke-SetupCommand node @('-e', 'if (+process.versions.node.split(''.'')[0] < 22) process.exit(1)')
foreach ($folder in 'task1-knowledge-brain','task2-inbox-agent','task3-meeting-to-scope') {
    Push-Location (Join-Path $PSScriptRoot $folder)
    try {
        $py = '.\.venv\Scripts\python.exe'
        if (!(Test-Path $py)) { Invoke-SetupCommand $base @('-m','venv','.venv') }
        Write-Host "Installing $folder dependencies..."
        Invoke-SetupCommand $py @('-m','pip','install','--disable-pip-version-check','--timeout','60','-q','-r','requirements.txt','-c','constraints-win-py312.txt')
        Invoke-SetupCommand $py @('-m','pip','check')
        if (!(Test-Path .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
    } finally { Pop-Location }
}
Push-Location (Join-Path $PSScriptRoot 'frontend')
try { Invoke-SetupCommand npm.cmd @('ci','--no-audit','--no-fund') }
finally { Pop-Location }

Push-Location (Join-Path $PSScriptRoot 'task1-knowledge-brain')
try {
    if (Test-Path data\chroma\chroma.sqlite3) { Write-Host 'Keeping existing index.' }
    elseif ($BuildIndex -or $FetchArticles) {
        if ($FetchArticles) { Invoke-SetupCommand $py @('scraper.py','--limit',"$FetchArticles") }
        if (!(Test-Path data\articles.json)) { throw 'Restore data\articles.json or use -FetchArticles 5.' }
        Invoke-SetupCommand $py @('-c',"import json; assert json.load(open('data/articles.json',encoding='utf8')), 'Empty snapshot'")
        Invoke-SetupCommand $py @('vector_store.py','index')
    } else { Write-Warning 'Dependencies ready. Restore data\chroma or see README for index setup.' }
} finally { Pop-Location }
