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
function Set-Value($Object, [string]$Name, $Value) {
    $Object | Add-Member -MemberType NoteProperty -Name $Name -Value $Value -Force
}
function Read-Settings([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return [pscustomobject]@{} }
    $text = [IO.File]::ReadAllText($Path)
    $text = [regex]::Replace($text, '"(?:\\.|[^"\\])*"|/\*[\s\S]*?\*/|//[^\r\n]*', {
        param($m)
        if ($m.Value.StartsWith('"')) { return $m.Value }
        return ' '
    })
    $text = [regex]::Replace($text, '"(?:\\.|[^"\\])*"|,(?=\s*[}\]])', {
        param($m)
        if ($m.Value.StartsWith('"')) { return $m.Value }
        return ''
    })
    if (-not $text.Trim()) { return [pscustomobject]@{} }
    $result = ConvertFrom-Json -InputObject $text
    if (-not ($result -is [pscustomobject])) { throw 'Isolated editor settings must be a JSON object.' }
    return $result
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
$editorRoot = Join-Path $env:LOCALAPPDATA 'Oakestra\VSCode'
$userDataPath = Join-Path $editorRoot 'UserData'
$extensionsPath = Join-Path $editorRoot 'Extensions'
$sshDirectory = Join-Path $editorRoot 'SSH'
$sshConfig = Join-Path $sshDirectory 'config'
$knownPath = Join-Path $sshDirectory 'known_hosts'
$settingsPath = Join-Path $userDataPath 'User\settings.json'
$codeArguments = @('--user-data-dir',$userDataPath,'--extensions-dir',$extensionsPath)
$extensions = @('ms-vscode-remote.remote-ssh','golang.go','ms-python.python','ms-python.debugpy','ms-python.vscode-pylance')
New-Item -ItemType Directory -Path $extensionsPath -Force | Out-Null
# Reuse already-installed extension payloads when available; no network is needed
# for those copies. This happens only during initial setup/explicit repair.
$seedExtensions = $extensions + @('ms-vscode-remote.remote-ssh-edit','ms-vscode.remote-explorer','ms-python.vscode-python-envs')
$existingExtensions = Join-Path $env:USERPROFILE '.vscode\extensions'
if (Test-Path -LiteralPath $existingExtensions) {
    foreach ($extension in $seedExtensions) {
        $source = Get-ChildItem -LiteralPath $existingExtensions -Directory | Where-Object { $_.Name.StartsWith($extension+'-') } | Sort-Object Name -Descending | Select-Object -First 1
        if ($source -and -not (Test-Path -LiteralPath (Join-Path $extensionsPath $source.Name))) {
            Copy-Item -LiteralPath $source.FullName -Destination $extensionsPath -Recurse
        }
    }
}
$installed = @(& $codePath @codeArguments --list-extensions)
if ($LASTEXITCODE -ne 0) { throw 'Could not list isolated VS Code extensions.' }
foreach ($extension in $extensions) {
    if ($extension -notin $installed) {
        & $codePath @codeArguments --install-extension $extension | Out-Host
        if ($LASTEXITCODE -ne 0) { throw "Could not install $extension in the isolated editor" }
    }
}

$servers = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'servers.json') -Raw | ConvertFrom-Json
$settings = Read-Settings $settingsPath
$platforms = [pscustomobject]@{}
foreach ($server in $servers) { Set-Value $platforms $server.alias 'linux' }
Set-Value $settings 'remote.SSH.remotePlatform' $platforms
Set-Value $settings 'remote.SSH.defaultExtensions' $extensions[1..4]
Set-Value $settings 'remote.SSH.showLoginTerminal' $true
Set-Value $settings 'remote.SSH.localServerDownload' 'always'
Set-Value $settings 'remote.SSH.configFile' $sshConfig
Set-Value $settings 'extensions.autoUpdate' $false
$config = "# Oakestra projects only. Not included in the user's normal SSH configuration.`n"
foreach ($server in $servers) {
    $config += "`nHost $($server.alias)`n    HostName $($server.ip)`n    User root`n    Port 22`n    PreferredAuthentications password,keyboard-interactive`n    PubkeyAuthentication no`n    UserKnownHostsFile `"$($knownPath.Replace('\','/'))`"`n    StrictHostKeyChecking yes`n    ServerAliveInterval 30`n    ServerAliveCountMax 3`n"
}
$keygen = Join-Path ([IO.Path]::GetDirectoryName($ssh.Source)) 'ssh-keygen.exe'
if (-not (Test-Path -LiteralPath $keygen)) { throw 'ssh-keygen.exe was not found beside ssh.exe.' }
$knownText = if (Test-Path -LiteralPath $knownPath) { [IO.File]::ReadAllText($knownPath) } else { '' }
foreach ($line in Get-Content -LiteralPath (Join-Path $PSScriptRoot 'known_hosts')) {
    if (-not $line.Trim() -or $line.StartsWith('#')) { continue }
    $parts = $line.Trim() -split '\s+'
    $saved = if (Test-Path -LiteralPath $knownPath) { @(& $keygen -F $parts[0] -f $knownPath 2>$null) } else { @() }
    foreach ($entry in $saved) {
        if ($entry.StartsWith('#')) { continue }
        $old = $entry -split '\s+'
        if ($old.Count -ge 3 -and $old[1] -eq $parts[1] -and $old[2] -ne $parts[2]) { throw "Isolated SSH host key differs for $($parts[0]); verify its fingerprint before updating." }
    }
    $same = @($saved | Where-Object { -not $_.StartsWith('#') -and ($_ -split '\s+')[1] -eq $parts[1] -and ($_ -split '\s+')[2] -eq $parts[2] })
    if (-not $same.Count) { $knownText = $knownText.TrimEnd() + "`n" + $line.Trim() + "`n" }
}
Write-IfChanged $sshConfig $config
Write-IfChanged $knownPath $knownText
Write-IfChanged $settingsPath (($settings | ConvertTo-Json -Depth 100) + "`n")
$state = [pscustomobject]@{ Version=2; SetupHash=(Get-FileHash -LiteralPath $PSCommandPath -Algorithm SHA256).Hash; CodePath=$codePath; SshPath=$ssh.Source; SshConfig=$sshConfig; UserDataPath=$userDataPath; ExtensionsPath=$extensionsPath }
Write-IfChanged (Join-Path $editorRoot 'setup.json') (($state | ConvertTo-Json) + "`n")
Write-Host 'Oakestra-only VS Code and password SSH are ready. Normal VS Code settings are unchanged.' -ForegroundColor Green
$state
