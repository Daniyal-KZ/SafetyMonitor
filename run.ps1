param(
    [ValidateSet('run', 'prepare', 'train', 'test', 'setup', 'setup-rfdetr', 'setup-training', 'setup-ocr', 'setup-gpu', 'check-gpu')]
    [string]$Action = 'run',
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ExtraArgs
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:PYTHONUTF8 = '1'
$pythonExe = $null
foreach ($relative in @('.venv-local\Scripts\python.exe', '.venv\Scripts\python.exe')) {
    $candidate = Join-Path $PSScriptRoot $relative
    if (Test-Path -LiteralPath $candidate) {
        # A copied virtual environment can exist while its base Python is gone.
        try { & $candidate -c 'import sys' *> $null } catch { continue }
        if ($LASTEXITCODE -eq 0) {
            $pythonExe = $candidate
            break
        }
    }
}
if ($Action -eq 'setup') {
    if (-not $pythonExe) {
        & py -3.12 -m venv .venv-local
        if ($LASTEXITCODE -ne 0) { throw 'Install Python 3.12, then retry setup.' }
        $pythonExe = Join-Path $PSScriptRoot '.venv-local\Scripts\python.exe'
    }
    & $pythonExe -m pip install -r requirements.txt
    exit $LASTEXITCODE
}
if (-not $pythonExe) {
    throw 'Run: powershell -ExecutionPolicy Bypass -File .\run.ps1 setup'
}
switch ($Action) {
    'run'     { & $pythonExe main.py @ExtraArgs }
    'prepare' { & $pythonExe models.py --download --prepare-only @ExtraArgs }
    'train'   { & $pythonExe train_weights.py @ExtraArgs }
    'setup-rfdetr' { & $pythonExe -m pip install -r requirements-rfdetr.txt }
    'setup-training' { & $pythonExe -m pip install -r requirements-rfdetr-training.txt }
    'setup-ocr' {
        & $pythonExe -m pip install -r requirements-ocr.txt --cache-dir .cache/pip
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        & $pythonExe -c 'from safety_monitor.identity import prepare_ocr; reader = prepare_ocr(); print(reader.name, reader.device)'
    }
    'setup-gpu' {
        & $pythonExe -m pip install torch==2.14.1+cu126 torchvision==0.29.1+cu126 --index-url https://download.pytorch.org/whl/cu126 --cache-dir .cache/pip
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        & $pythonExe -m pip install -r requirements-rfdetr.txt -r requirements-ocr.txt --cache-dir .cache/pip
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        & $pythonExe -c 'from safety_monitor.identity import prepare_ocr; reader = prepare_ocr(); print(reader.name, reader.device)'
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
        & $pythonExe check_gpu.py @ExtraArgs
    }
    'check-gpu' { & $pythonExe check_gpu.py @ExtraArgs }
    'test'    { & $pythonExe -m unittest discover -s tests -v }
}
exit $LASTEXITCODE
