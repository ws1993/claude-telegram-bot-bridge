$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$installerPath = Join-Path $scriptDir "setup_installer.py"

function Get-CondaCommand {
    if ($env:CONDA_EXE -and (Test-Path $env:CONDA_EXE)) {
        return $env:CONDA_EXE
    }

    $command = Get-Command conda -ErrorAction SilentlyContinue
    if ($command) {
        return $command.Name
    }

    throw "Error: conda command not found. Install Miniconda or Anaconda and ensure conda is available."
}

if (-not (Test-Path $installerPath)) {
    throw "Error: installer not found: $installerPath"
}

$condaCommand = Get-CondaCommand
& $condaCommand run --no-capture-output -n base python $installerPath @args
exit $LASTEXITCODE
