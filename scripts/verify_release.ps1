<#
.SYNOPSIS
    VeriDeck v5.1.0 one-command local release verification.

.DESCRIPTION
    Runs the full pre-release regression in order: Python byte-compile, Node syntax checks,
    CMake Release rebuild, 7 CTest suites, full C++ unit binary (54 suites), Direction E
    top-up unit tests, SDK / protocol / template consistency checks, doctor runs, example
    adapters, self-tests, and (unless -Quick) the slow canonical benchmarks.

    Every step's output is written to <LogDir>/<step>.log; a summary table is printed at
    the end and any failure makes the script exit with code 1. The script never commits,
    tags or pushes.

    Requirements (see docs/NEXT_STEPS.md):
      - Windows + PowerShell 7 (pwsh), Python 3.10+ (tested 3.13.16), Node.js (tested v22)
      - CMake/CTest (auto-detected on PATH, or pass -CMake / -CTest; CLion bundled path is
        used as fallback on this machine)
      - `python -m pip install -r python/requirements.txt`
      - Optional (needed for the Essence-Wars steps): `python -m pip install "essence-wars==0.12.0"`
        Pass -SkipEssenceWars to skip those steps on machines without the pinned engine.

.PARAMETER Quick
    Skip the slow full benchmarks (regression bench, ablation, LoCM case study, live drill,
    historical replay full, Essence-Wars case study full, full workbench self-test).

.PARAMETER SkipCanonical
    In full mode, run slow benchmarks into build/release_verify/ instead of overwriting the
    committed canonical reports under benchmarks/.

.PARAMETER Reconfigure
    Force a fresh CMake configure (default: configure only when build/CMakeCache.txt is missing).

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
    [string]$CMake = "",
    [string]$CTest = "",
    [string]$LogDir = ""
)

$ErrorActionPreference = "Stop"
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)

if (-not $LogDir) { $LogDir = Join-Path (Get-Location) "build/release_verify" }
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Resolve-Tool {
    param([string]$Name, [string]$Explicit, [string[]]$Fallbacks = @())
    if ($Explicit) { return $Explicit }
    $envVar = if ($Name -eq "cmake") { $env:VERIDECK_CMAKE } else { $env:VERIDECK_CTEST }
    if ($envVar -and (Test-Path -LiteralPath $envVar)) { return $envVar }
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidates = @() + $Fallbacks + @(
        ("{0}\CMake\bin\{1}.exe" -f $env:ProgramFiles, $Name),
        ("{0}\Microsoft Visual Studio\2022\Community\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\{1}.exe" -f ${env:ProgramFiles(x86)}, $Name),
        ("{0}\Microsoft Visual Studio\2022\BuildTools\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\{1}.exe" -f ${env:ProgramFiles(x86)}, $Name),
        "D:\programs\CLion\bin\cmake\win\x64\bin\$Name.exe"
    )
    foreach ($fb in $candidates) {
        if ($fb -and (Test-Path -LiteralPath $fb)) { return $fb }
    }
    return $null
}

$Python = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $Python) { Write-Host "FATAL: python not found on PATH" -ForegroundColor Red; exit 2 }
$Node = (Get-Command node -ErrorAction SilentlyContinue).Source
$CmakeExe = Resolve-Tool -Name "cmake" -Explicit $CMake
$CtestExe = Resolve-Tool -Name "ctest" -Explicit $CTest
if (-not $CmakeExe) { Write-Host "FATAL: cmake not found (pass -CMake or set VERIDECK_CMAKE)" -ForegroundColor Red; exit 2 }

$script:Results = New-Object System.Collections.Generic.List[object]
$script:Failed = 0
$script:Skipped = 0

function Invoke-Step {
    param(
        [string]$Name,
        [scriptblock]$Action,
        [switch]$Optional,
        [switch]$AllowSkip
    )
    $log = Join-Path $LogDir ("{0}.log" -f ($Name -replace '[^A-Za-z0-9_.-]', '_'))
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $code = 0
    $oldEap = $ErrorActionPreference
    try {
        # Native tools may write warnings to stderr; never let that abort the step in pwsh 7.
        $ErrorActionPreference = "Continue"
        $global:LASTEXITCODE = 0
        $output = & $Action 2>&1 | Out-String
        $code = $LASTEXITCODE
        if ($null -eq $code) { $code = 0 }
        $text = $output
    } catch {
        $code = 1
        $text = ($_ | Out-String)
    } finally {
        $ErrorActionPreference = $oldEap
    }
    $sw.Stop()
    Set-Content -LiteralPath $log -Value $text -Encoding utf8
    $status = if ($code -eq 0) { "PASS" } else { "FAIL" }
    if ($code -eq 0) {
        Write-Host ("[PASS] {0} ({1:N1}s)" -f $Name, $sw.Elapsed.TotalSeconds) -ForegroundColor Green
    } elseif ($AllowSkip) {
        $status = "SKIP"
        $script:Skipped++
        Write-Host ("[SKIP] {0} ({1:N1}s) -> see {2}" -f $Name, $sw.Elapsed.TotalSeconds, $log) -ForegroundColor Yellow
    } elseif ($Optional) {
        $status = "WARN"
        Write-Host ("[WARN] {0} (optional, rc={1}, {2:N1}s) -> see {3}" -f $Name, $code, $sw.Elapsed.TotalSeconds, $log) -ForegroundColor Yellow
    } else {
        $script:Failed++
        Write-Host ("[FAIL] {0} (rc={1}, {2:N1}s) -> see {3}" -f $Name, $code, $sw.Elapsed.TotalSeconds, $log) -ForegroundColor Red
    }
    $script:Results.Add([pscustomobject]@{ Step = $Name; Status = $status; Seconds = [math]::Round($sw.Elapsed.TotalSeconds, 1); Log = $log })
}

function Run-Py { param([string[]]$PyArgs) & $Python @PyArgs }

Write-Host "=== VeriDeck release verification ===" -ForegroundColor Cyan
Write-Host "root=$((Get-Location).Path) python=$Python node=$Node cmake=$CmakeExe quick=$Quick"

# ---------------------------------------------------------------- static checks
Invoke-Step "compileall" { & $Python -m compileall -q python sdk benchmarks examples }
if ($Node) {
    Invoke-Step "node-syntax" {
        & $Node --check sdk/node/verideck_sdk.mjs
        if ($LASTEXITCODE -ne 0) { return }
        & $Node --check examples/sdk_templates/node_stdio_server.mjs
    }
} else {
    Write-Host "[WARN] node not found on PATH; skipping Node checks" -ForegroundColor Yellow
}

# ---------------------------------------------------------------- build + C++
if (-not (Test-Path "build/CMakeCache.txt") -or $Reconfigure) {
    if (-not $CmakeExe) { Write-Host "FATAL: cmake not found (pass -CMake)" -ForegroundColor Red; exit 2 }
    Invoke-Step "cmake-configure" { & $CmakeExe -S . -B build -DCMAKE_BUILD_TYPE=Release -DVERIDECK_BUILD_TESTS=ON -DVERIDECK_BUILD_CAPI=ON }
    if ($script:Failed -gt 0) { Write-Host "FATAL: cmake configure failed" -ForegroundColor Red; exit 1 }
}
Invoke-Step "cmake-build-release" { & $CmakeExe --build build --config Release --parallel 4 }
if ($script:Failed -gt 0) { Write-Host "FATAL: build failed" -ForegroundColor Red; exit 1 }
if (-not $CtestExe) { $CtestExe = Join-Path (Split-Path $CmakeExe) "ctest.exe" }
if (Test-Path -LiteralPath $CtestExe) {
    Invoke-Step "ctest-7-suites" { & $CtestExe --test-dir build -C Release --output-on-failure --parallel 4 }
} else {
    Write-Host "[WARN] ctest not found; skipping ctest" -ForegroundColor Yellow
}
Invoke-Step "cpp-unit-all-54" {
    $exe = if (Test-Path "build/Release/verideck_tests.exe") { "build/Release/verideck_tests.exe" } else { "build/verideck_tests.exe" }
    $out = & $exe --suite all 2>&1 | Out-String
    Write-Output $out
    if ($out -notmatch "All 54 VeriDeck unit test suites passed") { $global:LASTEXITCODE = 1 }
}

# ---------------------------------------------------------------- core unit / protocol / templates
Invoke-Step "python-direction-e-topup-tests" { & $Python python/test_cross_version_topup.py }
Invoke-Step "python-sdk-selftest" { & $Python sdk/python/verideck_sdk.py --self-test }
if ($Node) {
    Invoke-Step "node-sdk-selftest" { & $Node sdk/node/verideck_sdk.mjs --self-test }
    Invoke-Step "node-template-doctor" { & $Python python/verideck_cli.py doctor --cmd "node examples/sdk_templates/node_stdio_server.mjs --demo" }
}
Invoke-Step "sim-protocol-selftest" { & $Python python/sim_protocol.py --self-test }
Invoke-Step "sim-protocol-check-templates" { & $Python python/sim_protocol.py --check-templates }
Invoke-Step "verideck-cli-version" { & $Python python/verideck_cli.py version }
Invoke-Step "verideck-py-capi-selftest" { & $Python python/verideck_py.py --self-test --rules rules/core_duel.card }
Invoke-Step "project-config-selftest" { & $Python python/project_config.py --self-test }
Invoke-Step "autobalance-selftest" { & $Python python/external_auto_balance.py --self-test --workers 2 }
Invoke-Step "table-patch-mapper-selftest" { & $Python python/table_patch_mapper.py --self-test }
Invoke-Step "pr-comment-selftest" { & $Python python/pr_comment.py --self-test }
Invoke-Step "workbench-generator-selftest" { & $Python python/workbench_generator.py --self-test --out build/release_verify/wb_selftest.html }
Invoke-Step "python-sdk-doctor-demo" { & $Python python/verideck_cli.py doctor --cmd "python sdk/python/verideck_sdk.py --demo" }
if ($Node) {
    Invoke-Step "node-sdk-doctor-demo" { & $Python python/verideck_cli.py doctor --cmd "node sdk/node/verideck_sdk.mjs --demo" }
}

# ---------------------------------------------------------------- example adapters
function Step-ThenAnalyze {
    param([string[]]$First, [string]$Json, [string]$Html)
    & $Python @First
    if ($LASTEXITCODE -ne 0) { return }
    & $Python python/analyze_report.py $Json --html $Html
}
Invoke-Step "mock-stdio-selftest" { Step-ThenAnalyze @("examples/mock_stdio_combat_server.py", "--self-test", "--out-json", "build/release_verify/mock_stdio_gate.json") "build/release_verify/mock_stdio_gate.json" "build/release_verify/mock_stdio_diff.html" }
Invoke-Step "locm-stdio-selftest" { Step-ThenAnalyze @("examples/locm_stdio_server.py", "--self-test", "--out-json", "build/release_verify/locm_stdio_gate.json") "build/release_verify/locm_stdio_gate.json" "build/release_verify/locm_stdio_diff.html" }
Invoke-Step "custom-autobattler-adapter" { Step-ThenAnalyze @("examples/custom_autobattler_adapter.py", "--out-json", "build/release_verify/autobattler_gate.json") "build/release_verify/autobattler_gate.json" "build/release_verify/autobattler_diff.html" }
Invoke-Step "historical-replay-selftest" { & $Python benchmarks/run_historical_patch_replay.py --self-test }

if (-not $SkipEssenceWars) {
    Invoke-Step "essence-wars-adapter-selftest" { & $Python examples/essence_wars_stdio_server.py --self-test }
    Invoke-Step "essence-wars-doctor" { & $Python python/verideck_cli.py doctor --cmd "python examples/essence_wars_stdio_server.py --serve" }
    Invoke-Step "essence-wars-case-study-selftest" { & $Python benchmarks/run_essence_wars_case_study.py --self-test }
}

if (-not $Quick) {
    Invoke-Step "workbench-live-selftest" {
        $cli = if (Test-Path "build/Release/verideck_cli.exe") { "build/Release/verideck_cli.exe" } else { "build/verideck_cli.exe" }
        & $Python python/workbench.py --cli $cli --self-test
    }
    $regOut = if ($SkipCanonical) { "build/release_verify/regression_bench.md" } else { "benchmarks/REGRESSION_BENCHMARK_REPORT.md" }
    Invoke-Step "regression-bench-8-scenarios" { & $Python benchmarks/run_regression_bench.py --out $regOut }
    $ablOut = if ($SkipCanonical) { "build/release_verify/gate_ablation.md" } else { "build/release_verify/gate_ablation_check.md" }
    Invoke-Step "gate-ablation-fpr-seeds5" { & $Python benchmarks/run_gate_ablation_bench.py --seeds 5 --workers 2 --out $ablOut }
    $locmOut = if ($SkipCanonical) { "build/release_verify/locm_case_study.md" } else { "benchmarks/LOCM_CASE_STUDY_REPORT.md" }
    Invoke-Step "locm-case-study" { & $Python benchmarks/run_locm_case_study.py --workers 2 --out $locmOut }
    $liveOut = if ($SkipCanonical) { "build/release_verify/live_combat_drill.md" } else { "benchmarks/LIVE_COMBAT_DRILL_REPORT.md" }
    Invoke-Step "live-combat-drill" { & $Python benchmarks/run_live_combat_drill.py --workers 2 --out $liveOut }
    $histOut = if ($SkipCanonical) { "build/release_verify/historical_replay.md" } else { "" }
    Invoke-Step "historical-replay-full" {
        if ($histOut) { & $Python benchmarks/run_historical_patch_replay.py --workers 2 --report-out $histOut }
        else { & $Python benchmarks/run_historical_patch_replay.py --workers 2 }
    }
    if (-not $SkipEssenceWars) {
        $casOut = if ($SkipCanonical) { "build/release_verify/essence_wars_case_study.md" } else { "" }
        Invoke-Step "essence-wars-case-study-full" {
            if ($casOut) { & $Python benchmarks/run_essence_wars_case_study.py --workers 2 --out $casOut }
            else { & $Python benchmarks/run_essence_wars_case_study.py --workers 2 }
        }
    }
}

# ---------------------------------------------------------------- summary
Write-Host ""
Write-Host "=== Summary ===" -ForegroundColor Cyan
$script:Results | Format-Table -AutoSize | Out-String | Write-Host
$summaryPath = Join-Path $LogDir "summary.json"
$script:Results | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $summaryPath -Encoding utf8
Write-Host ("logs: {0}" -f (Resolve-Path $LogDir))
if ($script:Failed -gt 0) {
    Write-Host ("RESULT: FAIL ({0} step(s) failed, {1} skipped)" -f $script:Failed, $script:Skipped) -ForegroundColor Red
    exit 1
}
Write-Host ("RESULT: PASS (all steps green, {0} skipped)" -f $script:Skipped) -ForegroundColor Green
exit 0