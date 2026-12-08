# Runs `python -m booknar <args>` with the Python that `settings.json` beside this script names,
# offline, with HF_HOME inside the repository. The working directory is left as it is, so relative
# paths given as arguments are the caller's. The environment variables it sets are restored afterward.
$file = Join-Path $PSScriptRoot 'settings.json'
if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
    [Console]::Error.WriteLine("run.ps1: ${file}: not found; it must name `"python`" (see settings.example.json)")
    exit 1
}
try {
    $python = (Get-Content -LiteralPath $file -Raw -Encoding utf8 | ConvertFrom-Json).python
}
catch {
    [Console]::Error.WriteLine("run.ps1: ${file}: not valid JSON; cannot read `"python`"")
    exit 1
}
if (-not ($python -is [string]) -or -not $python.Trim()) {
    [Console]::Error.WriteLine("run.ps1: ${file}: no `"python`" setting")
    exit 1
}
if (Split-Path -Path $python -Parent) {
    $python = [IO.Path]::GetFullPath([IO.Path]::Combine($PSScriptRoot, $python))
}

# Kills the `serve` that holds `<books>/serving.lock`, and its worker, so the new one can start. The
# worker's batch in progress is lost; a started queue stays started.
function Stop-RunningServer([string[]] $words) {
    $named = $file
    $i = 0
    while ($i -lt $words.Count -and $words[$i] -like '--*') {
        if ($words[$i] -like '--settings=*') { $named = $words[$i].Substring(11); $i += 1 }
        elseif ($words[$i] -eq '--settings') { $named = $words[$i + 1]; $i += 2 }
        else { return }
    }
    if ($words[$i] -cne 'serve' -or $words -contains '-h' -or $words -contains '--help') { return }

    $named = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($named)
    $books = 'books'
    if (Test-Path -LiteralPath $named -PathType Leaf) {
        try { $value = (Get-Content -LiteralPath $named -Raw -Encoding utf8 | ConvertFrom-Json).books }
        catch { return }  # `serve` reports the file
        if ($value) { $books = $value }
    }
    $lock = [IO.Path]::Combine((Split-Path -Path $named -Parent), $books, 'serving.lock')
    if (-not (Test-Path -LiteralPath $lock -PathType Leaf)) { return }
    try { $id = [int] (Get-Content -LiteralPath $lock -Raw | ConvertFrom-Json).pid }
    catch { return }

    # The lock file outlives its server, so the ID may by now be another program's.
    $all = @(Get-CimInstance -ClassName Win32_Process)
    $server = $all | Where-Object { $_.ProcessId -eq $id -and $_.CommandLine -match '-m booknar\b.*\bserve\b' }
    if (-not $server) { return }
    $ids = @($id)
    for ($n = 0; $n -lt $ids.Count; $n++) {
        $ids += @($all | Where-Object { $_.ParentProcessId -eq $ids[$n] -and $ids -notcontains $_.ProcessId } |
                ForEach-Object { [int] $_.ProcessId })
    }
    Write-Host "run.ps1: stopping the server already running (process $id)"
    $running = @(Get-Process -Id $ids -ErrorAction SilentlyContinue)
    $running | Stop-Process -Force -ErrorAction SilentlyContinue
    $running | Wait-Process -Timeout 30 -ErrorAction SilentlyContinue
}

Stop-RunningServer $args

$settings = [ordered]@{
    HF_HOME                 = Join-Path $PSScriptRoot '.hf-home'
    PYTHONDONTWRITEBYTECODE = '1'
    PYTHONUTF8              = '1'
    HF_HUB_OFFLINE          = '1'
    TRANSFORMERS_OFFLINE    = '1'
    PYTHONPATH              = if ($env:PYTHONPATH) { "$PSScriptRoot;$env:PYTHONPATH" } else { $PSScriptRoot }
}
$saved = @{}
foreach ($name in $settings.Keys) {
    $saved[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
    [Environment]::SetEnvironmentVariable($name, $settings[$name], 'Process')
}
try {
    & $python -B -m booknar @args
    $code = $LASTEXITCODE
}
finally {
    foreach ($name in $saved.Keys) {
        [Environment]::SetEnvironmentVariable($name, $saved[$name], 'Process')
    }
}
exit $code
