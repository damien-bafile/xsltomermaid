# Add (or remove) a Start menu entry for xsltomermaid.
#
# The shortcut points at the built executable when there is one, and otherwise
# at the virtualenv's pythonw.exe running the package from source, so it works
# straight after `uv sync` without a PyInstaller build.
#
#     powershell -ExecutionPolicy Bypass -File scripts/install-start-menu.ps1
#     powershell -ExecutionPolicy Bypass -File scripts/install-start-menu.ps1 -Uninstall
#
# `just shortcut` and `just uninstall-shortcut` wrap the same calls.

[CmdletBinding()]
param(
    # Remove the Start menu entry instead of creating it.
    [switch] $Uninstall,

    # Optional path to an xsltomermaid executable to link to.
    [string] $Target
)

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$startMenuPrograms = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
$shortcutPath = Join-Path $startMenuPrograms "xsltomermaid.lnk"

if ($Uninstall) {
    if (Test-Path -LiteralPath $shortcutPath) {
        Remove-Item -LiteralPath $shortcutPath
        Write-Host "Removed Start menu entry: $shortcutPath"
    }
    else {
        Write-Host "No Start menu entry to remove ($shortcutPath)."
    }
    return
}

# Prefer a frozen build; fall back to the virtualenv.
$targetPath = $null
$arguments = ""
if ($Target) {
    if (-not (Test-Path -LiteralPath $Target)) {
        throw "Target not found: $Target"
    }
    $targetPath = (Resolve-Path -LiteralPath $Target).Path
}
else {
    $builtExe = @(
        (Join-Path $repoRoot "dist\xsltomermaid.exe"),
        (Join-Path $repoRoot "dist\xsltomermaid\xsltomermaid.exe")
    ) | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1

    if ($builtExe) {
        $targetPath = $builtExe
    }
    else {
        $pythonw = Join-Path $repoRoot ".venv\Scripts\pythonw.exe"
        if (-not (Test-Path -LiteralPath $pythonw)) {
            throw "No built exe in dist\ and no virtualenv at .venv\. Run 'uv sync' or 'just build' first."
        }
        $targetPath = $pythonw
        $arguments = "-m xsltomermaid"
    }
}

$iconPath = Join-Path $repoRoot "src\xsltomermaid\assets\app_icon.ico"
$iconLocation = if (Test-Path -LiteralPath $iconPath) { "$iconPath,0" } else { "$targetPath,0" }

if (-not (Test-Path -LiteralPath $startMenuPrograms)) {
    New-Item -ItemType Directory -Path $startMenuPrograms -Force | Out-Null
}

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $targetPath
$shortcut.Arguments = $arguments
$shortcut.WorkingDirectory = $repoRoot
$shortcut.IconLocation = $iconLocation
$shortcut.Description = "Excel schema to Mermaid ER diagram"
$shortcut.Save()

Write-Host "Created Start menu entry: $shortcutPath"
Write-Host "  target: $targetPath $arguments"
