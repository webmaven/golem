Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$RepoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $RepoRoot
try {
    $Candidates = @(
        '.venv\Scripts\python.exe',
        '.venv/bin/python3',
        'venv\Scripts\python.exe',
        'venv/bin/python3',
        '..\asciidoctrine\venv\Scripts\python.exe',
        '../asciidoctrine/venv/bin/python3'
    )
    $Python = $Candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $Python) {
        throw 'No virtual environment found (.venv, venv, or ../asciidoctrine/venv).'
    }

    function Invoke-Step {
        param([string]$Label, [string[]]$Arguments)
        Write-Host "==> $Label" -ForegroundColor Cyan
        & $Python @Arguments
        if ($LASTEXITCODE -ne 0) {
            throw "$Label failed (exit $LASTEXITCODE)."
        }
    }

    Write-Host '==> LF line-ending check' -ForegroundColor Cyan
    $wCrlf = @(git ls-files --eol | Where-Object { $_ -match 'eol=lf\s+' -and $_ -match '\bw/crlf\b' } | ForEach-Object { ($_ -split "`t", 2)[1] })
    if ($wCrlf.Count -gt 0) {
        Write-Host "Auto-normalizing $($wCrlf.Count) working-tree file(s) to LF:" -ForegroundColor Yellow
        $wCrlf | ForEach-Object { Write-Host "  $_" -ForegroundColor Yellow }
        @'
import pathlib, sys
for arg in sys.argv[1:]:
    p = pathlib.Path(arg)
    p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n"))
'@ | & $Python - @wCrlf
        if ($LASTEXITCODE -ne 0) { throw 'Failed to normalize CRLF files to LF.' }
    }
    $iCrlf = @(git ls-files --eol | Where-Object { $_ -match '\bi/crlf\b' })
    if ($iCrlf.Count -gt 0) {
        $iCrlf | Select-Object -First 20 | ForEach-Object { Write-Host "  $_" -ForegroundColor Red }
        throw "CRLF detected in $($iCrlf.Count) indexed file(s). Run 'git add --renormalize .' to fix the index."
    }

    $prevPythonPath = $env:PYTHONPATH
    if (Test-Path (Join-Path $RepoRoot 'src')) {
        $srcDir = Join-Path $RepoRoot 'src'
        $env:PYTHONPATH = if ($prevPythonPath) { "$srcDir;$prevPythonPath" } else { $srcDir }
    }
    try {
        Invoke-Step 'ruff format --check' @('-m', 'ruff', 'format', '--check', '.')
        Invoke-Step 'ruff check' @('-m', 'ruff', 'check', '.')
        Invoke-Step 'mypy' @('-m', 'mypy', 'src/golem')
        Invoke-Step 'pytest' @('-m', 'pytest', '-q', '--tb=short')
    } finally {
        if ($null -eq $prevPythonPath) {
            Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
        } else {
            $env:PYTHONPATH = $prevPythonPath
        }
    }

    Write-Host 'All verification checks passed.' -ForegroundColor Green
} finally {
    Pop-Location
}
