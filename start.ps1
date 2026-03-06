$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$launcherPath = Join-Path $scriptDir "bot_launcher.py"
$condaEnvDir = if ($env:CONDA_ENV_DIR) { $env:CONDA_ENV_DIR } else { Join-Path $scriptDir ".conda" }

function Get-CondaCommand {
    if ($env:CONDA_EXE -and (Test-Path $env:CONDA_EXE)) {
        return $env:CONDA_EXE
    }

    $command = Get-Command conda -ErrorAction SilentlyContinue
    if ($command) {
        return $command.Name
    }

    throw "Error: conda command not found. Open a shell where conda is available or set CONDA_EXE."
}

if (-not (Test-Path $launcherPath)) {
    throw "Error: launcher not found: $launcherPath"
}

$condaMetaDir = Join-Path $condaEnvDir "conda-meta"
if (-not (Test-Path $condaMetaDir)) {
    Write-Error "Error: Conda environment not found: $condaEnvDir"
    Write-Host "Create it with:"
    Write-Host "  conda create -y -p `"$condaEnvDir`" python=3.11"
    Write-Host "Install dependencies with:"
    Write-Host "  conda run -p `"$condaEnvDir`" python -m pip install -r `"$scriptDir\requirements.txt`""
    exit 1
}

$condaCommand = Get-CondaCommand
& $condaCommand run --no-capture-output -p $condaEnvDir python $launcherPath @args
exit $LASTEXITCODE
