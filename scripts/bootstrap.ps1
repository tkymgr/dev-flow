# Standalone Windows entry point. No checkout, Python or Git required.
[CmdletBinding()]
param([switch]$CodexOnly, [string]$ApproveProject)
$ErrorActionPreference = 'Stop'
if (-not $env:CODEX_HOME) { $env:CODEX_HOME = Join-Path $HOME '.codex' }
$target = Join-Path $env:CODEX_HOME 'skills/dev-flow'
$checker = Join-Path $target 'scripts/install_global.py'
$existing = Get-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue
if ($existing -and (!(Test-Path -LiteralPath $checker -PathType Leaf) -or
    !((Get-Content -LiteralPath (Join-Path $target 'SKILL.md')) -contains 'name: dev-flow'))) {
    throw "Existing destination left unchanged: $target"
}
Write-Host "Platform: Windows $env:PROCESSOR_ARCHITECTURE"

function Invoke-Checked([string]$File, [string[]]$Arguments) {
    & $File @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$File failed with exit code $LASTEXITCODE" }
}
function Install-DevFlowPackage([string]$Id) {
    if (!(Get-Command winget.exe -ErrorAction SilentlyContinue)) {
        throw "Install Microsoft App Installer (winget) to install $Id and retry."
    }
    Invoke-Checked winget.exe @('install', '--exact', '--source', 'winget', '--id', $Id,
        '--silent', '--disable-interactivity')
    $env:Path = @($env:Path, [Environment]::GetEnvironmentVariable('Path', 'Machine'),
        [Environment]::GetEnvironmentVariable('Path', 'User')) -join ';'
}
function Find-DevFlowPython {
    foreach ($name in 'py.exe', 'python.exe', 'python3.exe') {
        foreach ($cmd in (Get-Command $name -All -CommandType Application -ErrorAction SilentlyContinue)) {
            if ($cmd.Source -like '*\Microsoft\WindowsApps\python*.exe') { continue }
            $options = @('-I', '-c', 'import sys; sys.exit(1) if sys.version_info < (3,11) else print(sys.executable)')
            if ($name -eq 'py.exe') { $options = @('-3') + $options }
            $path = & $cmd.Source @options 2>$null
            if ($LASTEXITCODE -eq 0 -and $path) { return $path }
        }
    }
}
$python = Find-DevFlowPython
if (!$python) {
    Install-DevFlowPackage 'Python.Python.3.13'
    $python = Find-DevFlowPython
    if (!$python) { throw 'Python 3.11+ missing after installation. Refresh PATH and retry.' }
}
Invoke-Checked $python @('--version')
if (!(Get-Command git.exe -ErrorAction SilentlyContinue)) { Install-DevFlowPackage 'Git.Git' }
if (!(Get-Command gh.exe -ErrorAction SilentlyContinue)) { Install-DevFlowPackage 'GitHub.cli' }
Invoke-Checked git.exe @('--version')
Invoke-Checked gh.exe @('--version')
$tools = @{codex = '@openai/codex'}
if (!$CodexOnly) { $tools['claude'] = '@anthropic-ai/claude-code' }
foreach ($name in $tools.Keys) {
    $command = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (!$command) {
        if (!(Get-Command npm.cmd -ErrorAction SilentlyContinue)) { Install-DevFlowPackage 'OpenJS.NodeJS.LTS' }
        Invoke-Checked npm.cmd @('install', '--global', $tools[$name])
        $prefix = & npm.cmd prefix --global
        if ($LASTEXITCODE -ne 0) { throw 'Could not locate npm executables' }
        $env:Path += ";$prefix"
        $command = Get-Command $name -CommandType Application | Select-Object -First 1
    }
    Invoke-Checked $command.Source @('--version')
}
$helper = Join-Path $env:CODEX_HOME 'skills/.system/skill-installer/scripts/install-skill-from-github.py'
if (!$existing) {
    if (Test-Path -LiteralPath $helper -PathType Leaf) {
        Invoke-Checked $python @('-B', $helper, '--repo', 'tkymgr/dev-flow', '--path', '.', '--name', 'dev-flow')
    } else {
        Invoke-Checked git.exe @('clone', '--depth', '1', 'https://github.com/tkymgr/dev-flow.git', $target)
    }
}
$checkArgs = @('-B', $checker, '--check')
if ($ApproveProject) {
    $checkArgs += @('--approve-project', (Resolve-Path -LiteralPath $ApproveProject).ProviderPath)
}
Invoke-Checked $python $checkArgs
if ($CodexOnly) { Write-Host "Use start --models `"$target/templates/models-codex.toml`"" }
