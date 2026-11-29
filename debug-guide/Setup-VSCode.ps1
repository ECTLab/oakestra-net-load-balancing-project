[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'

function Find-Code {
    $found = Get-Command code -ErrorAction SilentlyContinue
    if ($found) { return $found.Source }
    foreach ($candidate in @("$env:ProgramFiles\Microsoft VS Code\bin\code.cmd", "$env:LOCALAPPDATA\Programs\Microsoft VS Code\bin\code.cmd")) {
        if (Test-Path -LiteralPath $candidate) { return $candidate }
    }
    throw 'Install Visual Studio Code, then run this script again.'
}

function Read-Settings([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return [pscustomobject]@{} }
    $text = [IO.File]::ReadAllText($Path)
    # Remove JSONC comments/trailing commas while leaving quoted strings intact.
    $text = [regex]::Replace($text, '"(?:\\.|[^"\\])*"|/\*[\s\S]*?\*/|//[^\r\n]*', {
        param($match)
        if ($match.Value.StartsWith('"')) { return $match.Value }
        return ' '
    })
    $text = [regex]::Replace($text, '"(?:\\.|[^"\\])*"|,(?=\s*[}\]])', {
        param($match)
        if ($match.Value.StartsWith('"')) { return $match.Value }
        return ''
    })
    if (-not $text.Trim()) { return [pscustomobject]@{} }
    $result = ConvertFrom-Json -InputObject $text
    if (-not ($result -is [pscustomobject])) { throw 'VS Code settings must be a JSON object.' }
    return $result
}

function Set-Value($Object, [string]$Name, $Value) {
    $Object | Add-Member -MemberType NoteProperty -Name $Name -Value $Value -Force
}

function Write-IfChanged([string]$Path, [string]$Content) {
    if ((Test-Path -LiteralPath $Path) -and [IO.File]::ReadAllText($Path) -eq $Content) { return }
    if (Test-Path -LiteralPath $Path) {
        $backup = Join-Path $env:LOCALAPPDATA ('Oakestra\EditorBackups\' + [guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $backup -Force | Out-Null
        Copy-Item -LiteralPath $Path -Destination (Join-Path $backup ([IO.Path]::GetFileName($Path)))
    }
    New-Item -ItemType Directory -Path ([IO.Path]::GetDirectoryName($Path)) -Force | Out-Null
    [IO.File]::WriteAllText($Path, $Content, [Text.UTF8Encoding]::new($false))
}

$codePath = Find-Code
$ssh = Get-Command ssh -ErrorAction SilentlyContinue
if (-not $ssh) { throw 'Install the Windows OpenSSH Client optional feature, then run again.' }
$settingsPath = Join-Path $env:APPDATA 'Code\User\settings.json'
$settings = Read-Settings $settingsPath
$extensions = @('ms-vscode-remote.remote-ssh','golang.go','ms-python.python','ms-python.debugpy','ms-python.vscode-pylance')
$installed = @(& $codePath --list-extensions)
if ($LASTEXITCODE -ne 0) { throw 'Could not list VS Code extensions.' }
foreach ($extension in $extensions) {
    if ($extension -notin $installed) {
        & $codePath --install-extension $extension | Out-Host
        if ($LASTEXITCODE -ne 0) { throw "Could not install $extension" }
    }
}

$platforms = $settings.'remote.SSH.remotePlatform'
if (-not $platforms) { $platforms = [pscustomobject]@{} }
$servers = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'servers.json') -Raw | ConvertFrom-Json
foreach ($server in $servers) { Set-Value $platforms $server.alias 'linux' }
Set-Value $settings 'remote.SSH.remotePlatform' $platforms
$remoteExtensions = @($settings.'remote.SSH.defaultExtensions') + $extensions[1..4]
Set-Value $settings 'remote.SSH.defaultExtensions' @($remoteExtensions | Where-Object { $_ } | Select-Object -Unique)
Set-Value $settings 'remote.SSH.showLoginTerminal' $true

$sshDirectory = Join-Path $env:USERPROFILE '.ssh'
$sshConfig = $settings.'remote.SSH.configFile'
if (-not $sshConfig) { $sshConfig = Join-Path $sshDirectory 'config' }
elseif ($sshConfig.StartsWith('~/') -or $sshConfig.StartsWith('~\')) { $sshConfig = Join-Path $env:USERPROFILE $sshConfig.Substring(2) }
else { $sshConfig = [Environment]::ExpandEnvironmentVariables($sshConfig) }
$sshConfig = [IO.Path]::GetFullPath($sshConfig)
$hostsPath = Join-Path $sshDirectory 'oakestra-hosts.conf'
$hostsText = "# Managed by Oakestra debug-guide/Setup-VSCode.ps1. Password authentication only.`n"
foreach ($server in $servers) {
    $hostsText += "`nHost $($server.alias)`n    HostName $($server.ip)`n    User root`n    Port 22`n    PreferredAuthentications password,keyboard-interactive`n    PubkeyAuthentication no`n    ServerAliveInterval 30`n    ServerAliveCountMax 3`n"
}
$configText = if (Test-Path -LiteralPath $sshConfig) { [IO.File]::ReadAllText($sshConfig) } else { '' }
# Put this include first: OpenSSH uses the first matching value for an option.
$includePattern = '(?im)^\s*Include\s+"?(?:~[/\\]\.ssh[/\\]oakestra-hosts\.conf|' + [regex]::Escape($hostsPath.Replace('\','/')) + ')"?\s*\r?\n?'
$configText = [regex]::Replace($configText, $includePattern, '')
$configText = 'Include "' + $hostsPath.Replace('\','/') + '"' + "`n" + $configText

# Validate pinned host keys before changing any SSH/editor configuration.
if (Test-Path -LiteralPath $sshConfig) {
    foreach ($server in $servers) {
        $keys = @(& $ssh.Source -F $sshConfig -G $server.alias 2>$null)
        if ($LASTEXITCODE -ne 0) { throw "Could not parse SSH configuration: $sshConfig" }
    }
}
$knownPath = Join-Path $sshDirectory 'known_hosts'
$knownText = if (Test-Path -LiteralPath $knownPath) { [IO.File]::ReadAllText($knownPath) } else { '' }
$keygen = Join-Path ([IO.Path]::GetDirectoryName($ssh.Source)) 'ssh-keygen.exe'
if (-not (Test-Path -LiteralPath $keygen)) { throw 'ssh-keygen.exe was not found beside ssh.exe.' }
foreach ($line in Get-Content -LiteralPath (Join-Path $PSScriptRoot 'known_hosts')) {
    if (-not $line.Trim() -or $line.StartsWith('#')) { continue }
    $parts = $line.Trim() -split '\s+'
    $saved = if (Test-Path -LiteralPath $knownPath) { @(& $keygen -F $parts[0] -f $knownPath 2>$null) } else { @() }
    foreach ($entry in $saved) {
        if ($entry.StartsWith('#')) { continue }
        $old = $entry -split '\s+'
        if ($old.Count -ge 3 -and $old[1] -eq $parts[1] -and $old[2] -ne $parts[2]) {
            throw "Saved SSH host key differs for $($parts[0]). Verify the server fingerprint before updating known_hosts."
        }
    }
    $same = @($saved | Where-Object { -not $_.StartsWith('#') -and ($_ -split '\s+')[1] -eq $parts[1] -and ($_ -split '\s+')[2] -eq $parts[2] })
    if (-not $same.Count) { $knownText = $knownText.TrimEnd() + "`n" + $line.Trim() + "`n" }
}
Write-IfChanged $hostsPath $hostsText
Write-IfChanged $sshConfig $configText
Write-IfChanged $knownPath $knownText
Write-IfChanged $settingsPath (($settings | ConvertTo-Json -Depth 100) + "`n")
Write-Host 'VS Code, password SSH aliases and pinned host keys are ready.' -ForegroundColor Green
[pscustomobject]@{ CodePath=$codePath; SshPath=$ssh.Source; SshConfig=$sshConfig }
