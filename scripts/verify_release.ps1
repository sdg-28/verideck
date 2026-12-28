<#
.SYNOPSIS
    VeriDeck v5.2.0 one-command local release verification (thin PowerShell wrapper).

.DESCRIPTION
    Legacy-compatible wrapper around the cross-platform execution graph
    `scripts/verify_release.py` (same steps as local Windows/Linux and GitHub Actions CI).
    All parameters are translated to the Python CLI; logs go to <LogDir>/<step>.log and
    <LogDir>/summary.json. The script never commits, tags or pushes.

    Requirements: Python 3.10+ on PATH (or -Python), Node.js (optional), CMake/CTest
    (PATH, VERIDECK_CMAKE / VERIDECK_CTEST, -CMake / -CTest, or Visual Studio / CLion
    bundled fallbacks). Optional Essence-Wars steps need `essence-wars==0.12.0`
    (-SkipEssenceWars to skip).

.PARAMETER Quick
    Skip the slow canonical benchmarks (same as `--quick`).

.PARAMETER SkipCanonical
    In full mode, run slow benchmarks into the log directory instead of overwriting the
    committed canonical reports under benchmarks/.

.PARAMETER SkipEssenceWars
    Skip Essence-Wars engine steps.

.PARAMETER Reconfigure
    Force a fresh CMake configure.

.PARAMETER CMake / CTest
    Explicit cmake / ctest executable paths.

.PARAMETER LogDir
    Log directory (default build/release_verify).

.PARAMETER BuildDir
    CMake build directory (default build; forwarded as --build-dir).

.PARAMETER Parallel
    Parallelism for cmake build and ctest (default 0 = Python default 4; forwarded as --parallel).

.PARAMETER List
    Print the planned step names / conditional steps as JSON and exit (forwarded as --list).

.PARAMETER Python
    Python interpreter to run verify_release.py and child steps (default: python on PATH;
    forwarded as --python so child steps use the same interpreter).

.EXAMPLE
    pwsh scripts/verify_release.ps1 -Quick
.EXAMPLE
    pwsh scripts/verify_release.ps1
#>
param(
    [switch]$Quick,
    [switch]$SkipCanonical,
    [switch]$SkipEssenceWars,
    [switch]$Reconfigure,
    [switch]$List,
    [string]$CMake = "",
    [string]$CTest = "",
    [string]$LogDir = "",
    [string]$BuildDir = "",
    [int]$Parallel = 0,
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)

if (-not $Python) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $cmd) { Write-Host "FATAL: python not found on PATH (or pass -Python)" -ForegroundColor Red; exit 2 }
    $Python = $cmd.Source
}

$forward = @("scripts/verify_release.py")
if ($Quick) { $forward += "--quick" }
if ($SkipCanonical) { $forward += "--skip-canonical" }
if ($SkipEssenceWars) { $forward += "--skip-essence-wars" }
if ($Reconfigure) { $forward += "--reconfigure" }
if ($List) { $forward += "--list" }
if ($CMake) { $forward += @("--cmake", $CMake) }
if ($CTest) { $forward += @("--ctest", $CTest) }
if ($LogDir) { $forward += @("--log-dir", $LogDir) }
if ($BuildDir) { $forward += @("--build-dir", $BuildDir) }
if ($Parallel -gt 0) { $forward += @("--parallel", "$Parallel") }
if ($Python) { $forward += @("--python", $Python) }

& $Python @forward
exit $LASTEXITCODE