<#
.SYNOPSIS
    Intune Remediation: install or upgrade winget packages in user scope.
.DESCRIPTION
    Installs the Microsoft.WinGet.Client module for the user if needed, then
    installs missing packages (-Scope User, no elevation needed for a standard
    user) and upgrades outdated ones. When an upgrade returns
    NoApplicableUpgrade / NoApplicableInstallers (typically a copy installed by
    another installer), the available version is recorded in $StateFile so
    detection stops retrying it until a newer version appears.
    Every other failure is written to $FailureFile, because Intune returns only
    the detection output: Detect.ps1 appends the reason to its next report. For
    a dependency failure the reason names the known dependencies that are not
    installed. The script does not install them itself, since a machine-scope
    dependency would raise an elevation prompt on every run.
    Run as the logged-on user (runAsAccount = user), 64-bit PowerShell.
    Keep $Packages, $StateFile and $FailureFile identical in Detect.ps1.
#>
$ErrorActionPreference = 'Stop'

$Packages = @('Git.Git', 'Anthropic.ClaudeCode', 'OpenAI.Codex', 'Obsidian.Obsidian')
$StateFile = Join-Path $env:LOCALAPPDATA 'MySetup\winget-skipped-upgrades.json'
$FailureFile = Join-Path $env:LOCALAPPDATA 'MySetup\winget-last-failures.json'
$DependencyError = '0x8A150110'  # APPINSTALLER_CLI_ERROR_INSTALL_DEPENDENCIES
# Dependencies declared in the winget manifests (x64). Diagnosis only.
$KnownDependencies = @{
    'OpenAI.Codex' = @('BurntSushi.ripgrep.MSVC', 'Microsoft.VCRedist.2015+.x64')
}
$NotApplicable = @('NoApplicableUpgrade', 'NoApplicableInstallers')

function Install-WinGetClientModule {
    if (Get-Module -ListAvailable -Name Microsoft.WinGet.Client) { return }
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    if (-not (Get-PackageProvider -ListAvailable -Name NuGet -ErrorAction SilentlyContinue |
              Where-Object { $_.Version -ge [version]'2.8.5.201' })) {
        Install-PackageProvider -Name NuGet -MinimumVersion 2.8.5.201 -Scope CurrentUser -Force | Out-Null
    }
    Install-Module -Name Microsoft.WinGet.Client -Repository PSGallery -Scope CurrentUser -Force -AllowClobber
}

function Save-SkippedUpgrade {
    param([string]$Id, [string]$Version)
    $state = @{}
    if (Test-Path $StateFile) {
        (Get-Content -Path $StateFile -Raw | ConvertFrom-Json).PSObject.Properties |
            ForEach-Object { $state[$_.Name] = [string]$_.Value }
    }
    $state[$Id] = $Version
    New-Item -ItemType Directory -Path (Split-Path $StateFile) -Force | Out-Null
    $state | ConvertTo-Json | Set-Content -Path $StateFile -Encoding UTF8
}

function Get-ErrorCodeText {
    # ExtendedErrorCode is an exception whose HResult carries the winget code.
    param($ErrorCode)
    if ($ErrorCode -is [Exception]) { return '0x{0:X8}' -f $ErrorCode.HResult }
    return [string]$ErrorCode
}

function Get-MissingDependency {
    param([string]$Id)
    foreach ($dependency in $KnownDependencies[$Id]) {
        if (-not (Get-WinGetPackage -Id $dependency -MatchOption Equals)) { $dependency }
    }
}

function Get-FailureReason {
    param([string]$Id, [string]$Action, $Result)
    $code = Get-ErrorCodeText -ErrorCode $Result.ExtendedErrorCode
    $reason = "$Action $($Result.Status) (installer $($Result.InstallerErrorCode), ext $code)"
    if ($code -ne $DependencyError) { return $reason }
    try {
        $missing = @(Get-MissingDependency -Id $Id)
    }
    catch {
        return "$reason; dependency check failed: $($_.Exception.Message)"
    }
    if ($missing.Count -gt 0) { return "$reason; missing dependencies: $($missing -join ', ')" }
    return "$reason; a dependency failed, none of the known ones is missing"
}

function Save-Failures {
    # Written on every run, so a reason never outlives the failure it describes.
    param([hashtable]$Failures)
    New-Item -ItemType Directory -Path (Split-Path $FailureFile) -Force | Out-Null
    $Failures | ConvertTo-Json | Set-Content -Path $FailureFile -Encoding UTF8
}

try {
    Install-WinGetClientModule
    Import-Module Microsoft.WinGet.Client
    $report = @()
    $failures = @{}
    foreach ($id in $Packages) {
        $pkg = Get-WinGetPackage -Id $id -MatchOption Equals | Select-Object -First 1
        if (-not $pkg) {
            $r = Install-WinGetPackage -Id $id -MatchOption Equals -Scope User -Mode Silent
            $action = 'install'
        }
        elseif ($pkg.IsUpdateAvailable) {
            $r = Update-WinGetPackage -Id $id -MatchOption Equals -Mode Silent
            $action = 'upgrade'
        }
        else {
            $report += "$id=current"
            continue
        }
        $status = [string]$r.Status
        if ($status -eq 'Ok') {
            $report += "$id=$action ok"
        }
        elseif ($action -eq 'upgrade' -and $status -in $NotApplicable) {
            Save-SkippedUpgrade -Id $id -Version ([string]($pkg.AvailableVersions | Select-Object -First 1))
            $report += "$id=upgrade $status (skipped until newer)"
        }
        else {
            $failures[$id] = Get-FailureReason -Id $id -Action $action -Result $r
            $report += "$id=$($failures[$id])"
        }
    }
    Save-Failures -Failures $failures
    Write-Output ($report -join '; ')
    if ($failures.Count -gt 0) { exit 1 }
    exit 0
}
catch {
    Write-Output "Remediation error: $($_.Exception.Message)"
    exit 1
}
