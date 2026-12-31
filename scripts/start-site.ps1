$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)

function Get-Python312 {
    $paths = @(
        (Join-Path $PWD '.runtime\python\python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe')
    )
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher -and $launcher.Source -notlike '*\WindowsApps\*') {
        $paths += & $launcher.Source -3.12 -c 'import sys; print(sys.executable)' 2>$null
    }
    $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($pythonCommand -and $pythonCommand.Source -notlike '*\WindowsApps\*') {
        $paths += $pythonCommand.Source
    }
    foreach ($candidate in $paths) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            & $candidate -c 'import sys, sqlite3; sys.exit(sys.version_info[:2] != (3, 12))' 2>$null
            if ($LASTEXITCODE -eq 0) { return $candidate }
        }
    }
}

function Install-Python312 {
    $winget = Get-Command winget.exe -ErrorAction SilentlyContinue
    if ($winget) {
        try {
            & $winget.Source install --id Python.Python.3.12 --exact --source winget --scope user --silent --accept-package-agreements --accept-source-agreements --disable-interactivity | Out-Host
        } catch {
            Write-Host 'WinGet could not start. Trying the official Python installer.'
        }
        $installed = Get-Python312
        if ($installed) { return $installed }
    }

    $runtime = [IO.Path]::GetFullPath('.runtime')
    [void][IO.Directory]::CreateDirectory($runtime)
    $target = Join-Path $runtime 'python'
    $installer = Join-Path $runtime 'python-3.12.10-install.exe'
    $architecture = $env:PROCESSOR_ARCHITEW6432
    if (-not $architecture) { $architecture = $env:PROCESSOR_ARCHITECTURE }
    $suffix = switch ($architecture.ToUpperInvariant()) {
        'AMD64' { '-amd64' }
        'ARM64' { '-arm64' }
        'X86' { '' }
        default { throw "Unsupported Windows architecture $architecture." }
    }
    Write-Host 'Downloading the official Python 3.12 installer.'
    $ProgressPreference = 'SilentlyContinue'
    try {
        Invoke-WebRequest -UseBasicParsing -Uri "https://www.python.org/ftp/python/3.12.10/python-3.12.10$suffix.exe" -OutFile $installer
        $signature = Get-AuthenticodeSignature -LiteralPath $installer
        if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'Python Software Foundation') {
            throw 'The downloaded Python installer signature could not be verified.'
        }
        $arguments = @('/quiet', 'InstallAllUsers=0', ('TargetDir="' + $target + '"'),
            'PrependPath=0', 'Include_launcher=0', 'Include_test=0', 'Include_doc=0', 'Shortcuts=0')
        $process = Start-Process -FilePath $installer -ArgumentList $arguments -Wait -PassThru -WindowStyle Hidden
        if ($process.ExitCode -notin @(0, 3010)) {
            throw "Python installer returned exit code $($process.ExitCode)."
        }
    } finally {
        if (Test-Path -LiteralPath $installer) { Remove-Item -LiteralPath $installer }
    }
    return Get-Python312
}

try {
    $port = 8001
    if ($env:CHEPPALS_PORT -and (-not [int]::TryParse($env:CHEPPALS_PORT, [ref]$port) -or $port -lt 1 -or $port -gt 65535)) {
        throw 'Use a port from 1 to 65535. For example, start-site.bat 8127.'
    }
    $venvPython = [IO.Path]::GetFullPath('.venv\Scripts\python.exe')
    if (-not (Test-Path -LiteralPath $venvPython)) {
        $python = Get-Python312
        if (-not $python) {
            Write-Host 'Installing Python 3.12.'
            $python = Install-Python312
        }
        if (-not $python) { throw 'Python 3.12 could not be located after installation.' }
        & $python -m venv .venv
        if ($LASTEXITCODE) { throw 'Could not create the Python virtual environment.' }
    }

    & $venvPython scripts/check_requirements.py
    if ($LASTEXITCODE -ne 0) {
        Write-Host 'Installing the Python dependencies.'
        & $venvPython -m pip install --disable-pip-version-check -r requirements.txt
        if ($LASTEXITCODE) { throw 'Dependency installation failed. Check your internet connection and retry.' }
    }

    $env:CHEPPALS_LOCAL = '1'
    & $venvPython scripts/start_site.py $port
    exit $LASTEXITCODE
} catch {
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
}
