# Runs `python -m booknar <args>` with the voices venv's Python, offline, with HF_HOME inside the
# repository. The working directory is left as it is, so relative paths are the caller's. The
# environment variables it sets are restored afterward.
$python = 'C:\dev\the-heavens-declare\data\spikes\voices\venv\Scripts\python.exe'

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
