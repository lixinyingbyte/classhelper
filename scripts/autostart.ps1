# 573Helper autostart manager (Windows PowerShell 5.1+)
#
# Creates/removes 573Helper.lnk in the CURRENT USER's Startup folder so the app
# starts automatically after the user logs in. No admin rights are required and
# nothing is written to the registry or to system-level Task Scheduler.
#
# Usage (normally invoked by autostart.bat in the project root):
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\autostart.ps1 -Action install
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\autostart.ps1 -Action install -Exe "D:\Apps\573Helper.exe"
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\autostart.ps1 -Action status
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\autostart.ps1 -Action uninstall
#
# IMPORTANT: keep this file pure ASCII. Windows PowerShell 5.1 reads BOM-less
# scripts using the system ANSI code page, and non-ASCII comments would corrupt
# the parsing (variables silently lost). Chinese prompts live in autostart.bat.

param(
    [ValidateSet('install', 'uninstall', 'status')]
    [string]$Action = 'install',

    [string]$Exe = ''
)

$ErrorActionPreference = 'Stop'

$shortcutName = '573Helper.lnk'
# The parent folder of scripts\ is the project root.
$root = Split-Path -Parent $PSScriptRoot
$startup = [Environment]::GetFolderPath('Startup')
$shortcutPath = Join-Path $startup $shortcutName

function Get-ShortcutObject {
    param([string]$Path)
    $shell = New-Object -ComObject WScript.Shell
    return $shell.CreateShortcut($Path)
}

function Resolve-LaunchSpec {
    # Decide what the shortcut should launch:
    #   1. an explicit exe passed by the caller;
    #   2. the bundled dist\573Helper.exe in this project (preferred, no Python needed);
    #   3. fallback: pythonw.exe running main.py (no console window).
    param([string]$RequestedExe)

    if ($RequestedExe -ne '') {
        if (-not (Test-Path -LiteralPath $RequestedExe -PathType Leaf)) {
            throw "Executable not found: $RequestedExe"
        }
        $full = (Resolve-Path -LiteralPath $RequestedExe).Path
        return @{
            Target    = $full
            Arguments = ''
            WorkDir   = (Split-Path -Parent $full)
            Icon      = "$full,0"
        }
    }

    $bundled = Join-Path $root 'dist\573Helper.exe'
    if (Test-Path -LiteralPath $bundled -PathType Leaf) {
        return @{
            Target    = $bundled
            Arguments = ''
            WorkDir   = (Split-Path -Parent $bundled)
            Icon      = "$bundled,0"
        }
    }

    $pythonw = $null
    $pythonwCommand = Get-Command pythonw.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -ne $pythonwCommand) {
        $pythonw = $pythonwCommand.Source
    } else {
        $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($null -ne $pythonCommand) {
            $candidate = Join-Path (Split-Path -Parent $pythonCommand.Source) 'pythonw.exe'
            if (Test-Path -LiteralPath $candidate -PathType Leaf) {
                $pythonw = $candidate
            }
        }
    }
    if ($null -eq $pythonw) {
        throw 'Neither dist\573Helper.exe nor pythonw.exe was found. Run build.bat first, or install Python and add it to PATH.'
    }

    $mainPy = Join-Path $root 'main.py'
    if (-not (Test-Path -LiteralPath $mainPy -PathType Leaf)) {
        throw "main.py not found under $root"
    }
    $iconFile = Join-Path $root 'assets\app.ico'
    if (Test-Path -LiteralPath $iconFile -PathType Leaf) {
        $iconSpec = "$iconFile,0"
    } else {
        $iconSpec = "$pythonw,0"
    }
    return @{
        Target    = $pythonw
        Arguments = '"' + $mainPy + '"'
        WorkDir   = $root
        Icon      = $iconSpec
    }
}

switch ($Action) {
    'status' {
        if (Test-Path -LiteralPath $shortcutPath -PathType Leaf) {
            $item = Get-ShortcutObject -Path $shortcutPath
            Write-Output 'STATUS: installed'
            Write-Output "SHORTCUT: $shortcutPath"
            Write-Output "TARGET: $($item.TargetPath)"
            Write-Output "ARGS: $($item.Arguments)"
            Write-Output "WORKDIR: $($item.WorkingDirectory)"
        } else {
            Write-Output 'STATUS: not-installed'
            Write-Output "SHORTCUT: $shortcutPath"
        }
    }

    'uninstall' {
        if (Test-Path -LiteralPath $shortcutPath -PathType Leaf) {
            Remove-Item -LiteralPath $shortcutPath -Force
            Write-Output "REMOVED: $shortcutPath"
        } else {
            Write-Output "NOT-INSTALLED: $shortcutPath"
        }
    }

    'install' {
        if (-not (Test-Path -LiteralPath $startup -PathType Container)) {
            New-Item -ItemType Directory -Path $startup -Force | Out-Null
        }
        $spec = Resolve-LaunchSpec -RequestedExe $Exe
        $item = Get-ShortcutObject -Path $shortcutPath
        $item.TargetPath = $spec.Target
        $item.Arguments = $spec.Arguments
        $item.WorkingDirectory = $spec.WorkDir
        $item.WindowStyle = 1
        $item.Description = '573Helper classroom assistant (autostart)'
        $item.IconLocation = $spec.Icon
        $item.Save()
        Write-Output "INSTALLED: $shortcutPath"
        Write-Output "TARGET: $($spec.Target)"
        if ($spec.Arguments -ne '') {
            Write-Output "ARGS: $($spec.Arguments)"
        }
        Write-Output "WORKDIR: $($spec.WorkDir)"
    }
}
