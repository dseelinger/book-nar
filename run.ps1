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
