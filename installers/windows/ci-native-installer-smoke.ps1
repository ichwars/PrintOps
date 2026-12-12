$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true' -or -not $IsWindows -or -not $env:RUNNER_TEMP) {
    throw 'This smoke test requires an isolated GitHub Windows runner'
}
if ((Get-Service PrintOps -ErrorAction SilentlyContinue) -or
    (Test-Path (Join-Path $env:ProgramData 'PrintOps')) -or
    (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue)) {
    throw 'Unexpected pre-existing service, application data or port listener'
}
$stage = Join-Path $env:RUNNER_TEMP ('printops-smoke-' + [guid]::NewGuid().ToString('N'))
$directory = Join-Path $stage 'app'
$iconPath = Join-Path $directory 'printops.ico'
$programData = Join-Path $env:ProgramData 'PrintOps'
$marker = Join-Path $programData 'data\installer-ci-only.txt'
$uninstallKey = 'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'
$appKeyPrefix = '{8C9C9E1A-7C5A-4F2A-9F1B-PRINTOPS00001'
$shortcutFolder = Join-Path ([Environment]::GetFolderPath('CommonPrograms')) 'PrintOps'
New-Item -ItemType Directory -Force $stage | Out-Null
$installer = @(Get-ChildItem (Join-Path $PSScriptRoot 'build\output') -Filter '*.exe' -File)
if ($installer.Count -ne 1) { throw 'Expected one freshly built test installer' }

function Invoke-TestProcess {
    param([string] $File, [string[]] $Arguments, [string] $Operation)
    $process = Start-Process -FilePath $File -ArgumentList $Arguments -PassThru
    if (-not $process.WaitForExit(360000)) {
        Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
        throw "$Operation timed out"
    }
    if ($process.ExitCode -ne 0) { throw "$Operation returned $($process.ExitCode)" }
}

function Assert-ServiceReady {
    $deadline = (Get-Date).AddSeconds(120)
    do {
        $service = Get-Service PrintOps -ErrorAction SilentlyContinue
        if ($service.Status -eq 'Running') {
            try {
                $health = Invoke-RestMethod 'http://127.0.0.1:8000/health' -NoProxy -TimeoutSec 5
                if ($health.status -eq 'healthy') { return }
            } catch {
                # Service registration may precede the HTTP listener.
            }
        }
        Start-Sleep -Seconds 2
    } while ((Get-Date) -lt $deadline)
    throw 'PrintOps service or loopback health did not become ready'
}

function Get-PrintOpsAppListEntry {
    foreach ($view in @([Microsoft.Win32.RegistryView]::Registry64, [Microsoft.Win32.RegistryView]::Registry32)) {
        $base = [Microsoft.Win32.RegistryKey]::OpenBaseKey([Microsoft.Win32.RegistryHive]::LocalMachine, $view)
        try {
            $entries = $base.OpenSubKey($uninstallKey)
            if ($null -eq $entries) { continue }
            try {
                foreach ($name in $entries.GetSubKeyNames()) {
                    if (-not $name.StartsWith($appKeyPrefix, [StringComparison]::OrdinalIgnoreCase)) { continue }
                    $app = $entries.OpenSubKey($name)
                    try {
                        [pscustomobject]@{
                            View = $view
                            Name = $app.GetValue('DisplayName')
                            Version = $app.GetValue('DisplayVersion')
                            Icon = $app.GetValue('DisplayIcon')
                        }
                    } finally {
                        $app.Dispose()
                    }
                }
            } finally {
                $entries.Dispose()
            }
        } finally {
            $base.Dispose()
        }
    }
}

function Assert-Branding {
    $icon = Get-FileHash $iconPath -Algorithm SHA256
    $sourceIcon = Get-FileHash (Join-Path $PSScriptRoot 'printops.ico') -Algorithm SHA256
    if ($icon.Hash -ne $sourceIcon.Hash) { throw 'Installed PrintOps icon differs from the build source' }
    $version = (Get-Content (Join-Path $directory 'VERSION') -Raw).Trim()
    $entry = @(Get-PrintOpsAppListEntry)
    if ($entry.Count -ne 1) {
        throw "Expected one Windows App list entry for the PrintOps AppId, found $($entry.Count)"
    }
    Write-Host "Windows App list: $($entry[0].Name), version $($entry[0].Version), registry view $($entry[0].View)"
    if ($entry[0].Name -notmatch '^PrintOps(?:\s|$)' -or $entry[0].Version -ne $version) {
        throw "The Windows App list name or version does not match the installed PrintOps $version"
    }
    if ($entry[0].Icon -notlike "*$iconPath*") {
        throw "The Windows App list icon does not match the installed PrintOps icon"
    }
    $shortcut = @(Get-ChildItem $shortcutFolder -File |
        Where-Object { $_.BaseName -eq 'Open PrintOps Dashboard' })
    if ($shortcut.Count -ne 1) { throw 'Expected one PrintOps Start menu dashboard shortcut' }
    if ($shortcut[0].Extension -eq '.url') {
        $content = Get-Content $shortcut[0].FullName
        if (-not ($content -match '^URL=http://localhost:8000/?$') -or "IconFile=$iconPath" -notin $content) {
            throw 'Start menu URL or icon differs from the installer configuration'
        }
    } else {
        $shell = New-Object -ComObject WScript.Shell
        $link = $shell.CreateShortcut($shortcut[0].FullName)
        if ($link.IconLocation -notlike "*$iconPath*") { throw 'Start menu icon differs from the installer configuration' }
    }
}

try {
    foreach ($mode in @('VERYSILENT', 'SILENT')) {
        $log = Join-Path $stage "$mode.log"
        $arguments = @("/$mode", '/SUPPRESSMSGBOXES', '/NORESTART', "/DIR=`"$directory`"", '/TASKS=desktopicon', "/LOG=`"$log`"")
        Invoke-TestProcess $installer[0].FullName $arguments "$mode setup"
        Assert-ServiceReady
        Assert-Branding
        if (Select-String -Quiet -Path $log -Pattern 'Parameters:.*dashboard_launcher\.py') {
            throw "$mode unexpectedly invoked the dashboard launcher"
        }
        if ($mode -eq 'VERYSILENT') {
            'clean install marker' | Set-Content $marker
        } elseif ((Get-Content $marker -Raw).Trim() -ne 'clean install marker') {
            throw 'Reinstallation did not preserve the synthetic application data'
        }
        Write-Host "$mode passed with an active service, healthy HTTP, PrintOps branding and no dashboard invocation"
    }

    $uninstaller = @(Get-ChildItem $directory -Filter 'unins*.exe' -File)
    if ($uninstaller.Count -ne 1) { throw 'Expected one PrintOps uninstaller' }
    Invoke-TestProcess $uninstaller[0].FullName @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART') 'Uninstall'
    $deadline = (Get-Date).AddSeconds(30)
    do {
        if (-not (Get-Service PrintOps -ErrorAction SilentlyContinue) -and -not (Test-Path $iconPath)) { break }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $deadline)
    if ((Get-Service PrintOps -ErrorAction SilentlyContinue) -or (Test-Path $iconPath) -or
        (Get-ChildItem $shortcutFolder -File -ErrorAction SilentlyContinue) -or -not (Test-Path $marker)) {
        throw 'Uninstall did not remove the service, shortcut and branding while preserving the data'
    }
    if (Get-PrintOpsAppListEntry) {
        throw 'Uninstall left the PrintOps App list entry'
    }
    Write-Host 'Uninstall removed the service, app and shortcuts and preserved synthetic application data'
} catch {
    Get-ChildItem $stage -Filter '*.log' -File | ForEach-Object {
        Write-Host "Last setup events in $($_.Name)"
        Get-Content $_.FullName -Tail 30
    }
    throw
}
