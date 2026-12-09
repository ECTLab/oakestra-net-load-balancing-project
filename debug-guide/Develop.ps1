<#
.SYNOPSIS
Open this project's remote coding environment or manage a bounded Tsung run.
.DESCRIPTION
With no arguments, show menus with visible defaults. Enter accepts the default;
invalid choices are retried before SSH. Explicit valid arguments skip their menus.
.PARAMETER Interactive
Show the guided questions for options not supplied on the command line.
.PARAMETER NonInteractive
Use defaults without prompts. Invalid input, required missing values or missing
saved passwords fail with a message. This switch never accepts a new SSH host key.
.PARAMETER NewWindow
Open a separate project-only VS Code window for this host/component.
.EXAMPLE
powershell -NoProfile -ExecutionPolicy Bypass -File .\debug-guide\Develop.ps1
.EXAMPLE
powershell -NoProfile -ExecutionPolicy Bypass -File .\debug-guide\Develop.ps1 -Action Check -Interactive
#>
[CmdletBinding()]
param(
    [ValidateSet('Configure','TrustHost','Prepare','Open','Check','Provision','LoadNew','LoadRun','LoadStatus','LoadStop','LoadFetch')]
    [string]$Action = 'Open',
    [string]$HostAlias,
    [ValidateSet('Debug','Release')][string]$Mode = 'Debug',
    [string]$Component,
    [string]$InventoryPath = (Join-Path $env:LOCALAPPDATA 'Oakestra\Lab\inventory.json'),
    [string]$WorkloadFile,
    [string]$TargetUrl,
    [ValidateRange(0.01,1000000)][double]$ArrivalRate = 5,
    [ValidateRange(1,86400)][int]$DurationSeconds = 60,
    [ValidateRange(1,1000000)][int]$MaxUsers = 1000,
    [string]$RunId,
    [switch]$NoOpen,
    [switch]$NewWindow,
    [switch]$ForceSetup,
    [switch]$Edit,
    [switch]$Interactive,
    [switch]$NonInteractive
)
$ErrorActionPreference = 'Stop'
$guide = $PSScriptRoot
$repo = Split-Path $guide -Parent
if ($PSVersionTable.PSEdition -ne 'Desktop') { throw 'Run this Windows launcher with powershell.exe (Windows PowerShell 5.1).' }
$core = Test-Path -LiteralPath (Join-Path $repo 'go_node_engine')
$projectKey = if ($core) { 'core' } else { 'net' }
$profileRoot = Join-Path $env:LOCALAPPDATA 'Oakestra\VSCode'
$provided = @{}; foreach ($key in $PSBoundParameters.Keys) { $provided[$key] = $true }
$guided = $Interactive -or (-not $provided.Action -and -not $HostAlias -and -not $Component -and -not $NoOpen -and -not $NonInteractive)

function Read-OakChoice([string]$Title, [string[]]$Options, [string]$Default, [string]$Value, [hashtable]$Descriptions = @{}) {
    if (-not $Options.Count -or $Default -notin $Options) { throw "No valid default is configured for $Title." }
    if ($Value) {
        $match = @($Options | Where-Object { $_ -eq $Value.Trim() })
        if ($match.Count -eq 1) { return $match[0] }
        if ($NonInteractive) { throw "Invalid $Title. Valid choices: $($Options -join ', ')." }
        Write-Host "Invalid $Title '$Value'. Choose from the list below." -ForegroundColor Yellow
    } elseif ($NonInteractive) { return $Default }
    Write-Host "`n$Title (Enter = $Default; Ctrl+C cancels)"
    for ($i=0; $i -lt $Options.Count; $i++) {
        $label = $Options[$i]; $suffix = if ($label -eq $Default) { ' [default]' } else { '' }
        if ($Descriptions.ContainsKey($label)) { $suffix += ' - ' + $Descriptions[$label] }
        Write-Host ('{0}. {1}{2}' -f ($i+1),$label,$suffix)
    }
    while ($true) {
        $answer = (Read-Host "Choose a number or name [$Default]").Trim()
        if (-not $answer) { return $Default }
        if ('Yes' -in $Options -and 'No' -in $Options -and $answer -in @('y','n')) { if ($answer -eq 'y') { return 'Yes' } else { return 'No' } }
        $match = @($Options | Where-Object { $_ -eq $answer })
        if ($match.Count -eq 1) { return $match[0] }
        $number = 0
        if ([int]::TryParse($answer,[ref]$number) -and $number -ge 1 -and $number -le $Options.Count) { return $Options[$number-1] }
        Write-Host 'Choose a listed number/name, or press Enter for the default.' -ForegroundColor Yellow
    }
}

function Read-OakNumber([string]$Title, [double]$Default, [double]$Minimum, [double]$Maximum, [switch]$WholeNumber) {
    if ($NonInteractive) { return $Default }
    $culture = [Globalization.CultureInfo]::InvariantCulture
    while ($true) {
        $answer = (Read-Host ("$Title [{0}] ($Minimum..$Maximum; Enter keeps default)" -f $Default.ToString($culture))).Trim()
        if (-not $answer) { return $Default }
        $value = 0.0
        if ([double]::TryParse($answer,[Globalization.NumberStyles]::Float,$culture,[ref]$value) -and
            -not [double]::IsNaN($value) -and -not [double]::IsInfinity($value) -and
            $value -ge $Minimum -and $value -le $Maximum -and (-not $WholeNumber -or $value -eq [Math]::Truncate($value))) { return $value }
        $kind = if ($WholeNumber) { 'whole number' } else { 'number (use . for decimals)' }
        Write-Host "Enter a $kind between $Minimum and $Maximum." -ForegroundColor Yellow
    }
}

function Read-OakComponents {
    $owned = @{}
    foreach ($file in @('components.json','worker-components.json')) {
        $manifest = Get-Content -LiteralPath (Join-Path $guide "config\$file") -Raw | ConvertFrom-Json
        foreach ($item in $manifest.PSObject.Properties) { $owned[$item.Name] = $item.Value }
    }
    return $owned
}

function Select-OakComponent($Server) {
    if ($Server.role -eq 'loadgen') { return Read-OakChoice 'Component' @('loadgen') 'loadgen' $Component @{loadgen='Editor and tmux load tools only'} }
    $owned = Read-OakComponents
    $choices = @($owned.Keys | Where-Object { $owned[$_].role -eq $Server.role } | Sort-Object)
    $defaults = if ($core) { @{root='system_manager';cluster='cluster_manager';worker='nodeengined'} } else { @{root='root_service_manager';cluster='cluster_service_manager';worker='NetManager'} }
    $default = if ($defaults[$Server.role] -in $choices) { $defaults[$Server.role] } else { $choices | Select-Object -First 1 }
    return Read-OakChoice "Component for $($Server.alias) ($($Server.role), $projectKey project)" $choices $default $Component
}

function Read-OakInventory {
    if (-not (Test-Path -LiteralPath $InventoryPath)) {
        New-Item -ItemType Directory -Path (Split-Path $InventoryPath -Parent) -Force | Out-Null
        Copy-Item -LiteralPath (Join-Path $guide 'config\inventory.example.json') -Destination $InventoryPath
        throw "Fill the private inventory first: $InventoryPath. No credentials belong in the Git checkout."
    }
    $data = Get-Content -LiteralPath $InventoryPath -Raw | ConvertFrom-Json
    if (-not $data.servers.Count) { throw 'Private inventory has no servers.' }
    $aliases = @(); $names = @(); $addresses = @()
    foreach ($entry in $data.servers) {
        if ($entry.alias -notmatch '^[A-Za-z0-9][A-Za-z0-9_-]*$' -or $entry.hostname -notmatch '^[A-Za-z0-9][A-Za-z0-9_.-]*$' -or $entry.role -notin @('root','cluster','worker','loadgen')) { throw 'Check inventory aliases, hostnames and roles.' }
        if ($entry.ip -match '_ADDRESS$' -or $entry.ip -notmatch '^[A-Za-z0-9][A-Za-z0-9.:-]*$') { throw 'Replace every address placeholder in the private inventory.' }
        if ($entry.alias -in $aliases -or $entry.hostname.ToLowerInvariant() -in $names -or $entry.ip -in $addresses) { throw 'Each server needs a unique alias, hostname and address.' }
        $aliases += $entry.alias; $names += $entry.hostname.ToLowerInvariant(); $addresses += $entry.ip
    }
    if (@($data.servers | Where-Object role -eq root).Count -ne 1) { throw 'Exactly one root controller is required.' }
    if ($data.remoteRoot -notmatch '^/[A-Za-z0-9_./-]+$' -or $data.remoteRoot -match '/\.\.') { throw 'remoteRoot must be a safe absolute Linux path.' }
    foreach ($kind in @('core','net')) {
        $item = $data.repositories.$kind
        if ($item.directory -notmatch '^[A-Za-z0-9][A-Za-z0-9_.-]*$' -or $item.url -notmatch '^https://[^\s]+$' -or $item.branch -notmatch '^[A-Za-z0-9_][A-Za-z0-9_./-]*$' -or ([Uri]$item.url).UserInfo) { throw 'Check the two repository definitions in the private inventory.' }
    }
    return $data
}

function Quote-OakShell([string]$Text) { $q = [string][char]39; $escaped = $q + [char]34 + $q + [char]34 + $q; return $q + $Text.Replace($q, $escaped) + $q }

function Select-OakHost($Inventory, [switch]$LoadOnly, [string]$Role) {
    $choices = @($Inventory.servers | Where-Object { (-not $LoadOnly -or $_.role -eq 'loadgen') -and (-not $Role -or $_.role -eq $Role) })
    if (-not $choices.Count) { throw 'No matching host is configured.' }
    if ($LoadOnly -and $choices.Count -eq 1 -and -not $HostAlias -and -not $guided) { return $choices[0] }
    $descriptions = @{}; foreach ($entry in $choices) { $descriptions[$entry.alias] = $entry.role }
    $alias = Read-OakChoice 'Server' @($choices.alias) $choices[0].alias $HostAlias $descriptions
    return @($choices | Where-Object alias -eq $alias)[0]
}

function Invoke-OakSsh($Server, [string]$Command) {
    & (Get-OakSshPath $authPath) -T -F $setup.SshConfig -o StrictHostKeyChecking=yes -o NumberOfPasswordPrompts=1 -o ConnectTimeout=12 $Server.alias $Command
    if ($LASTEXITCODE -ne 0) { throw "SSH command failed for $($Server.alias) (exit $LASTEXITCODE). Check that the host is running and reachable; if its password changed, launch again and answer N. The command was not automatically retried; inspect its state before rerunning deployment/load actions." }
}

function Copy-OakRemote($Server, [string]$LocalFile, [string]$RemoteFile) {
    & (Join-Path (Split-Path (Get-OakSshPath $authPath) -Parent) 'scp.exe') -F $setup.SshConfig $LocalFile "$($Server.alias):$RemoteFile"
    if ($LASTEXITCODE -ne 0) { throw "File transfer failed for $($Server.alias)." }
}

function Send-OakPrivateConfig($Server) {
    $stampFile = Join-Path $profileRoot ('inventory-sent-' + $Server.alias + '.json')
    $fingerprint = (Get-FileHash -LiteralPath $InventoryPath).Hash + (Get-FileHash -LiteralPath (Join-Path (Split-Path $InventoryPath -Parent) 'known_hosts')).Hash
    if ($Action -ne 'Provision' -and (Test-Path -LiteralPath $stampFile) -and [IO.File]::ReadAllText($stampFile) -eq $fingerprint) { return }
    Invoke-OakSsh $Server 'umask 077; mkdir -p /root/.config/oakestra-debug'
    Copy-OakRemote $Server $InventoryPath '/root/.config/oakestra-debug/inventory.json'
    Copy-OakRemote $Server (Join-Path (Split-Path $InventoryPath -Parent) 'known_hosts') '/root/.config/oakestra-debug/known_hosts'
    Invoke-OakSsh $Server 'chmod 700 /root/.config/oakestra-debug; chmod 600 /root/.config/oakestra-debug/inventory.json /root/.config/oakestra-debug/known_hosts'
    [IO.File]::WriteAllText($stampFile, $fingerprint)
}


function Get-OakCredentialKey([string]$Address) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try { return -join ($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Address)) | ForEach-Object { $_.ToString('x2') }) } finally { $sha.Dispose() }
}

function Use-OakEditorSetupLock([scriptblock]$Configure) {
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    $mutex = [Threading.Mutex]::new($false, ('Local\OakestraEditorSetup-' + $sid))
    $held = $false
    try {
        try { $held = $mutex.WaitOne([TimeSpan]::FromMinutes(3)) }
        catch [Threading.AbandonedMutexException] { $held = $true }
        if (-not $held) { throw 'The Oakestra editor setup is busy. Wait for the other launcher to finish.' }
        & $Configure
    } finally {
        if ($held) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}

function Write-OakAuthMetadata([string]$Path, [string]$Content) {
    if ([IO.File]::Exists($Path) -and [IO.File]::ReadAllText($Path) -ceq $Content) { return }
    $temporary = $Path + '.' + [guid]::NewGuid().ToString('N') + '.tmp'
    try {
        [IO.File]::WriteAllText($temporary, $Content, [Text.UTF8Encoding]::new($false))
        if ([IO.File]::Exists($Path)) { [IO.File]::Replace($temporary, $Path, [NullString]::Value) }
        else { [IO.File]::Move($temporary, $Path) }
    } finally {
        if ([IO.File]::Exists($temporary)) { [IO.File]::Delete($temporary) }
    }
}

function Initialize-OakPasswordStore([string]$Guide, $Inventory) {
    Add-Type -AssemblyName System.Security
    $auth = Join-Path $env:LOCALAPPDATA 'Oakestra\VSCode\Auth'
    New-Item -ItemType Directory -Path $auth -Force | Out-Null
    $acl = [IO.Directory]::GetAccessControl($auth, [Security.AccessControl.AccessControlSections]::Access)
    $acl.SetAccessRuleProtection($true, $false)
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User
    foreach ($rule in @($acl.Access)) { $acl.RemoveAccessRuleSpecific($rule) }
    $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($sid, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow'))
    $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new([Security.Principal.SecurityIdentifier]::new('S-1-5-18'), 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow'))
    [IO.Directory]::SetAccessControl($auth, $acl)
    $hosts = [ordered]@{}
    foreach ($hostEntry in $Inventory.servers) { $hosts[$hostEntry.alias] = $hostEntry.ip }
    Write-OakAuthMetadata (Join-Path $auth 'hosts.json') ($hosts | ConvertTo-Json)
    foreach ($entry in $Inventory.servers) {
        $old = Join-Path $auth "root_$($entry.ip).dpapi"
        $new = Join-Path $auth ("root_" + (Get-OakCredentialKey $entry.ip) + '.dpapi')
        if ((Test-Path -LiteralPath $old) -and -not (Test-Path -LiteralPath $new)) { Copy-Item -LiteralPath $old -Destination $new }
    }
    $source = Join-Path $Guide 'helpers\windows\OakestraSsh.cs'
    $hash = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash
    $binary = Join-Path $auth ('bin-' + $hash.Substring(0,16))
    $transport = Join-Path $binary 'ssh.exe'
    if (-not (Test-Path -LiteralPath $transport)) {
        New-Item -ItemType Directory -Path $binary -Force | Out-Null
        $build = Join-Path $binary 'build.exe'
        Add-Type -Path $source -ReferencedAssemblies System.dll,System.Core.dll,System.Security.dll,System.Web.Extensions.dll -OutputAssembly $build -OutputType ConsoleApplication
        foreach ($name in @('ssh.exe','scp.exe','Oakestra-AskPass.exe')) { Copy-Item -LiteralPath $build -Destination (Join-Path $binary $name) }
        Remove-Item -LiteralPath $build
    }
    Write-OakAuthMetadata (Join-Path $auth 'transport.json') (@{ssh=$transport} | ConvertTo-Json)
    return $auth
}

function Install-OakCredentialExtension([string]$Guide, [string]$AuthPath, [string]$CodePath, [string]$UserDataPath, [string]$ExtensionsPath) {
    $installed = Join-Path $ExtensionsPath 'oakestra.saved-passwords-1.1.2'
    $extensionSource = Join-Path $Guide 'helpers\windows\editor-extension'
    $same = $true
    foreach ($name in @('extension.js')) {
        $file = Join-Path $installed $name
        if (-not (Test-Path -LiteralPath $file) -or (Get-FileHash -LiteralPath $file).Hash -ne (Get-FileHash -LiteralPath (Join-Path $extensionSource $name)).Hash) { $same = $false }
    }
    $manifestFile = Join-Path $installed 'package.json'
    if (-not (Test-Path -LiteralPath $manifestFile)) { $same = $false }
    else {
        $wanted = Get-Content -LiteralPath (Join-Path $extensionSource 'package.json') -Raw | ConvertFrom-Json
        $actual = Get-Content -LiteralPath $manifestFile -Raw | ConvertFrom-Json
        foreach ($property in $wanted.PSObject.Properties) {
            if (($property.Value | ConvertTo-Json -Depth 20 -Compress) -ne ($actual.($property.Name) | ConvertTo-Json -Depth 20 -Compress)) { $same = $false }
        }
        if ($actual.PSObject.Properties['activationEvents'] -and -not $wanted.PSObject.Properties['activationEvents']) { $same = $false }
    }
    if ($same) { return }
    Add-Type -AssemblyName System.IO.Compression,System.IO.Compression.FileSystem
    $source = Join-Path $Guide 'helpers\windows\editor-extension'
    $vsix = Join-Path $AuthPath ('saved-passwords-' + [guid]::NewGuid().ToString('N') + '.vsix')
    $archive = [IO.Compression.ZipFile]::Open($vsix, [IO.Compression.ZipArchiveMode]::Create)
    try {
        $files = @{
            '[Content_Types].xml' = '<?xml version="1.0" encoding="utf-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="json" ContentType="application/json"/><Default Extension="js" ContentType="application/javascript"/><Default Extension="vsixmanifest" ContentType="text/xml"/></Types>'
            'extension.vsixmanifest' = '<?xml version="1.0" encoding="utf-8"?><PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011"><Metadata><Identity Language="en-US" Id="saved-passwords" Publisher="oakestra" Version="1.1.2"/><DisplayName>Oakestra Development Controls</DisplayName><Description xml:space="preserve">Windows-protected per-IP lab credentials.</Description><Properties><Property Id="Microsoft.VisualStudio.Code.Engine" Value="^1.85.0"/><Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value="ui"/></Properties></Metadata><Installation><InstallationTarget Id="Microsoft.VisualStudio.Code"/></Installation><Dependencies/><Assets><Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true"/></Assets></PackageManifest>'
            'extension/package.json' = [IO.File]::ReadAllText((Join-Path $source 'package.json'))
            'extension/extension.js' = [IO.File]::ReadAllText((Join-Path $source 'extension.js'))
        }
        foreach ($name in $files.Keys) {
            $entry = $archive.CreateEntry($name)
            $writer = [IO.StreamWriter]::new($entry.Open(), [Text.UTF8Encoding]::new($false))
            try { $writer.Write($files[$name]) } finally { $writer.Dispose() }
        }
    } finally { $archive.Dispose() }
    try {
        & $CodePath --user-data-dir $UserDataPath --extensions-dir $ExtensionsPath --install-extension $vsix --force | Out-Host
        if ($LASTEXITCODE -ne 0) { throw 'Could not install the project-only saved-password command.' }
    } finally { Remove-Item -LiteralPath $vsix }
}

function Save-OakPassword([string]$AuthPath, [string]$IpAddress, [Security.SecureString]$Password) {
    $known = Get-Content -LiteralPath (Join-Path $AuthPath 'hosts.json') -Raw | ConvertFrom-Json
    if ($IpAddress -notin @($known.PSObject.Properties.Value)) { throw 'Address is outside the private lab inventory.' }
    $pointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($Password)
    $bytes = $null
    try {
        $bytes = [Text.Encoding]::UTF8.GetBytes([Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer))
        if (-not $bytes.Length -or $bytes -contains 10 -or $bytes -contains 13) { throw 'Enter a nonempty, single-line SSH password.' }
        $encrypted = [Security.Cryptography.ProtectedData]::Protect($bytes, [Text.Encoding]::UTF8.GetBytes('Oakestra password SSH v1'), [Security.Cryptography.DataProtectionScope]::CurrentUser)
        $encoded = [Convert]::ToBase64String($encrypted)
        [IO.File]::WriteAllText((Join-Path $AuthPath ("root_" + (Get-OakCredentialKey $IpAddress) + ".dpapi")), $encoded)
        if ($IpAddress -match '^[A-Za-z0-9.-]+$') { [IO.File]::WriteAllText((Join-Path $AuthPath "root_$IpAddress.dpapi"), $encoded) }
    } finally {
        if ($bytes) { [Array]::Clear($bytes, 0, $bytes.Length) }
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer)
    }
}

function Select-OakPassword([string]$AuthPath, $Server, [switch]$AskReuse) {
    $file = Join-Path $AuthPath ("root_" + (Get-OakCredentialKey $Server.ip) + ".dpapi")
    $saved = $false
    if (Test-Path -LiteralPath $file) {
        & (Get-OakSshPath $AuthPath) --has-password $Server.ip 2>$null
        $saved = $LASTEXITCODE -eq 0
    }
    if ($saved -and $AskReuse) {
        do { $answer = (Read-Host "Use saved root password for $($Server.alias) [$($Server.ip)]? [Y/n]").Trim() } while ($answer -and $answer -notmatch '^(?i:y|yes|n|no)$')
        $saved = -not ($answer -match '^(?i:n|no)$')
    }
    if (-not $saved) {
        if ($NonInteractive) { throw "No usable saved password for $($Server.alias). Run without -NonInteractive once to save it." }
        $password = Read-Host "SSH root password for $($Server.alias) [$($Server.ip)] (saved encrypted for this Windows user)" -AsSecureString
        try { Save-OakPassword $AuthPath $Server.ip $password } finally { $password.Dispose() }
    }
}


function Get-OakSshPath([string]$AuthPath) { return (Get-Content -LiteralPath (Join-Path $AuthPath 'transport.json') -Raw | ConvertFrom-Json).ssh }

function Setup-OakEditor($Inventory, [string]$authPath) {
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

$servers = $Inventory.servers
$settings = Read-Settings $settingsPath
Install-OakCredentialExtension $PSScriptRoot $authPath $codePath $userDataPath $extensionsPath
$platforms = [pscustomobject]@{}
foreach ($server in $servers) { Set-Value $platforms $server.alias 'linux' }
Set-Value $settings 'remote.SSH.remotePlatform' $platforms
Set-Value $settings 'remote.SSH.defaultExtensions' $extensions[1..4]
Set-Value $settings 'remote.SSH.path' (Get-OakSshPath $authPath)
# Pipe-based SSH startup avoids the editor's terminal bootstrap path.
Set-Value $settings 'remote.SSH.useLocalServer' $true
Set-Value $settings 'remote.SSH.showLoginTerminal' $false
Set-Value $settings 'remote.SSH.localServerDownload' 'always'
Set-Value $settings 'remote.SSH.configFile' $sshConfig
Set-Value $settings 'extensions.autoUpdate' 'off'
$config = "# Oakestra projects only. Not included in the user's normal SSH configuration.`n"
foreach ($server in $servers) {
    $config += "`nHost $($server.alias)`n    HostName $($server.ip)`n    User root`n    Port 22`n    PreferredAuthentications password,keyboard-interactive`n    PubkeyAuthentication no`n    UserKnownHostsFile `"$($knownPath.Replace('\','/'))`"`n    StrictHostKeyChecking yes`n    ServerAliveInterval 30`n    ServerAliveCountMax 3`n"
}
$knownText = [IO.File]::ReadAllText((Join-Path (Split-Path $InventoryPath -Parent) 'known_hosts'))
Write-IfChanged $sshConfig $config
Write-IfChanged $knownPath $knownText
Write-IfChanged $settingsPath (($settings | ConvertTo-Json -Depth 100) + "`n")
$state = [pscustomobject]@{ Version=3; InventoryHash=(Get-FileHash -LiteralPath $InventoryPath).Hash; KnownKeysHash=(Get-FileHash -LiteralPath (Join-Path (Split-Path $InventoryPath -Parent) 'known_hosts')).Hash; SetupHash=(Get-FileHash -LiteralPath $PSCommandPath -Algorithm SHA256).Hash; CredentialAdapterPath=(Get-OakSshPath $authPath); CodePath=$codePath; SshPath=$ssh.Source; SshConfig=$sshConfig; UserDataPath=$userDataPath; ExtensionsPath=$extensionsPath }
Write-IfChanged (Join-Path $editorRoot 'setup.json') (($state | ConvertTo-Json) + "`n")
Write-Host 'Oakestra-only VS Code and password SSH are ready. Normal VS Code settings are unchanged.' -ForegroundColor Green
$state

}

function Resolve-OakWorkloadPath([string]$Value, [switch]$Existing) {
    while ($true) {
        try {
            if (-not $Value) { throw 'An XML file path is required.' }
            $path = [IO.Path]::GetFullPath($Value.Trim().Trim('"'))
            $prefix = [IO.Path]::GetFullPath($repo).TrimEnd('\') + '\'
            if ($path.StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase) -and -not $path.StartsWith((Join-Path $guide '.runtime\'),[StringComparison]::OrdinalIgnoreCase)) { throw 'Keep workloads outside Git, or under ignored debug-guide\.runtime.' }
            if ([IO.Path]::GetExtension($path) -ne '.xml' -or (Test-Path -LiteralPath $path -PathType Container)) { throw 'Choose an XML file, not a directory.' }
            if ($Existing -and -not (Test-Path -LiteralPath $path -PathType Leaf)) { throw 'Workload XML file was not found.' }
            if (-not $Existing -and (Test-Path -LiteralPath $path)) {
                if ($NonInteractive) { throw 'The output file already exists; choose a new WorkloadFile.' }
                if ((Read-OakChoice 'Overwrite this existing workload file?' @('No','Yes') 'No' '') -eq 'No') { throw 'Choose a different output file.' }
            }
            return $path
        } catch {
            if ($NonInteractive) { throw }
            Write-Host $_.Exception.Message -ForegroundColor Yellow
            $Value = Read-Host 'XML file path (Ctrl+C cancels)'
        }
    }
}

function Test-OakTsungFile([string]$Path) {
    $settings = [Xml.XmlReaderSettings]::new(); $settings.DtdProcessing = [Xml.DtdProcessing]::Ignore; $settings.XmlResolver = $null
    $reader = $null
    try {
        $reader = [Xml.XmlReader]::Create($Path,$settings)
        $document = [Xml.XmlDocument]::new(); $document.XmlResolver = $null; $document.Load($reader)
        if ($document.DocumentElement.Name -ne 'tsung') { throw 'The XML root must be tsung.' }
        $clients = @($document.SelectNodes('/tsung/clients/client'))
        if (-not $clients.Count -or @($clients | Where-Object { $_.GetAttribute('host') -ne 'localhost' -or $_.GetAttribute('use_controller_vm') -ne 'true' }).Count) { throw 'Tsung clients must use host="localhost" and use_controller_vm="true".' }
    } catch { throw "Invalid Tsung workload: $($_.Exception.Message)" }
    finally { if ($reader) { $reader.Dispose() } }
}

function Read-OakLoadSettings {
    $create = $Action -eq 'LoadNew' -or -not $WorkloadFile
    if ($guided -and $Action -eq 'LoadRun' -and -not $WorkloadFile) {
        $create = (Read-OakChoice 'Workload source' @('NewGET','ExistingXML') 'NewGET' '' @{NewGET='Create a bounded HTTP GET workload';ExistingXML='Use a private custom XML file'}) -eq 'NewGET'
        if (-not $create) {
            $folder = Join-Path $env:LOCALAPPDATA ('Oakestra\Workloads\' + $projectKey)
            $files = @(Get-ChildItem -LiteralPath $folder -Filter '*.xml' -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 10)
            $choices = @($files | ForEach-Object { $_.FullName }) + @('EnterPath')
            $default = if ($files.Count) { $files[0].FullName } else { 'EnterPath' }
            $selected = Read-OakChoice 'Private workload file' $choices $default ''
            $script:WorkloadFile = if ($selected -eq 'EnterPath') { '' } else { $selected }
        }
    }
    if ($create) {
        if ($guided) {
            if (-not $provided.ArrivalRate) { $script:ArrivalRate = Read-OakNumber 'New sessions/second' $ArrivalRate 0.01 1000000 }
            if (-not $provided.DurationSeconds) { $script:DurationSeconds = [int](Read-OakNumber 'Arrival duration in seconds' $DurationSeconds 1 86400 -WholeNumber) }
            if (-not $provided.MaxUsers) { $script:MaxUsers = [int](Read-OakNumber 'Maximum users' $MaxUsers 1 1000000 -WholeNumber) }
        }
        New-OakTsungWorkload
    } else {
        while ($true) {
            $script:WorkloadFile = Resolve-OakWorkloadPath $WorkloadFile -Existing
            try { Test-OakTsungFile $WorkloadFile; break }
            catch {
                if ($NonInteractive) { throw }
                Write-Host $_.Exception.Message -ForegroundColor Yellow
                $script:WorkloadFile = ''
            }
        }
    }
    if ($Action -eq 'LoadRun') {
        $default = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8)
        if ($guided -and -not $RunId) { $script:RunId = (Read-Host "Run ID [$default] (Enter generates a unique name)").Trim() }
        if (-not $RunId) { $script:RunId = $default }
        while ($RunId -notmatch '^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$') {
            if ($NonInteractive) { throw 'RunId must be 1..64 letters, digits, hyphens or underscores, starting with a letter/digit.' }
            Write-Host 'RunId must be 1..64 letters, digits, hyphens or underscores, starting with a letter/digit.' -ForegroundColor Yellow
            $answer = (Read-Host "Run ID [$default]").Trim(); $script:RunId = if ($answer) { $answer } else { $default }
        }
    }
}

function New-OakTsungWorkload {
    $uri = $null
    while (-not [Uri]::TryCreate($TargetUrl, [UriKind]::Absolute, [ref]$uri) -or $uri.Scheme -notin @('http','https') -or -not $uri.Host -or $uri.UserInfo) {
        if ($NonInteractive) { throw 'TargetUrl is required: use an HTTP(S) URL without embedded credentials.' }
        if ($TargetUrl) { Write-Host 'Use an HTTP(S) URL without embedded credentials.' -ForegroundColor Yellow }
        $script:TargetUrl = (Read-Host 'Target HTTP(S) URL (required; no default; kept outside Git)').Trim()
    }
    if (-not $WorkloadFile) {
        $folder = Join-Path $env:LOCALAPPDATA ('Oakestra\Workloads\' + $projectKey)
        $default = Join-Path $folder ('http-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8) + '.xml')
        $answer = if ($guided) { (Read-Host "Output XML [$default] (Enter keeps the private path)").Trim() } else { '' }
        $script:WorkloadFile = if ($answer) { $answer } else { $default }
    }
    $destination = Resolve-OakWorkloadPath $WorkloadFile
    New-Item -ItemType Directory -Path (Split-Path $destination -Parent) -Force | Out-Null
    $xml = [xml]'<?xml version="1.0" encoding="utf-8"?><!DOCTYPE tsung SYSTEM "tsung-1.0.dtd"><tsung loglevel="notice" dumptraffic="false" version="1.0"><clients><client host="localhost" use_controller_vm="true" maxusers="1000"/></clients><servers><server host="TARGET" port="80" type="tcp"/></servers><load><arrivalphase phase="1" duration="60" unit="second"><users arrivalrate="5" unit="second"/></arrivalphase></load><options><option name="global_ack_timeout" value="10000"/></options><sessions><session name="single-get" probability="100" type="ts_http"><request><http url="/" method="GET" version="1.1"/></request></session></sessions></tsung>'
    $xml.tsung.clients.client.SetAttribute('maxusers',[string]$MaxUsers)
    $xml.tsung.servers.server.SetAttribute('host',$uri.DnsSafeHost)
    $xml.tsung.servers.server.SetAttribute('port',[string]$uri.Port)
    $transport = if ($uri.Scheme -eq 'https') { 'ssl' } else { 'tcp' }
    $xml.tsung.servers.server.SetAttribute('type',$transport)
    $xml.tsung.load.arrivalphase.SetAttribute('duration',[string]$DurationSeconds)
    $xml.tsung.load.arrivalphase.users.SetAttribute('arrivalrate',$ArrivalRate.ToString([Globalization.CultureInfo]::InvariantCulture))
    $xml.tsung.sessions.session.request.http.SetAttribute('url',$uri.PathAndQuery)
    $settings = [Xml.XmlWriterSettings]::new(); $settings.Indent=$true; $settings.Encoding=[Text.UTF8Encoding]::new($false)
    $writer = [Xml.XmlWriter]::Create($destination,$settings)
    try { $xml.Save($writer) } finally { $writer.Dispose() }
    $script:WorkloadFile = $destination
    Write-Host "Private Tsung workload: $destination"
}

function Invoke-OakLoad($Server) {
    $scriptPath = "$remoteRepo/debug-guide/helpers/linux/load-controller.py"
    if ($Action -eq 'LoadNew') { New-OakTsungWorkload; return }
    if ($Action -eq 'LoadRun') {
        if (-not $WorkloadFile) { New-OakTsungWorkload }
        if (-not (Test-Path -LiteralPath $WorkloadFile -PathType Leaf)) { throw 'Workload XML file was not found.' }
        $candidateFile = [IO.Path]::GetFullPath($WorkloadFile)
        $checkoutPrefix = [IO.Path]::GetFullPath($repo).TrimEnd('\') + '\'
        if ($candidateFile.StartsWith($checkoutPrefix,[StringComparison]::OrdinalIgnoreCase) -and -not $candidateFile.StartsWith((Join-Path $guide '.runtime\'),[StringComparison]::OrdinalIgnoreCase)) { throw 'Keep workload XML outside Git, or under ignored debug-guide\.runtime.' }

        if (-not $RunId) { $script:RunId = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8) }
        if ($RunId -notmatch '^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$') { throw 'Use only letters, digits, hyphens or underscores in RunId.' }
        Invoke-OakSsh $Server 'umask 077; mkdir -p /root/.cache/oakestra-debug/tsung/incoming'
        $remoteFile = "/root/.cache/oakestra-debug/tsung/incoming/$RunId.xml"
        Copy-OakRemote $Server ([IO.Path]::GetFullPath($WorkloadFile)) $remoteFile
        Invoke-OakSsh $Server ('python3 ' + (Quote-OakShell $scriptPath) + ' start --config ' + (Quote-OakShell $remoteFile) + ' --run-id ' + $RunId)
        return
    }
    if ($Action -eq 'LoadStatus') { Invoke-OakSsh $Server ('python3 ' + (Quote-OakShell $scriptPath) + ' status'); return }
    if ($Action -eq 'LoadStop') { Invoke-OakSsh $Server ('python3 ' + (Quote-OakShell $scriptPath) + ' stop'); return }
    $package = @(& (Get-OakSshPath $authPath) -T -F $setup.SshConfig $Server.alias ('python3 ' + (Quote-OakShell $scriptPath) + ' package'))
    if ($LASTEXITCODE -ne 0) { throw 'Cannot package an unfinished Tsung run.' }
    $archive = $package[-1].Trim()
    if ($archive -notmatch '^/root/\.cache/oakestra-debug/tsung/runs/[A-Za-z0-9_-]+\.tar\.gz$') { throw 'Unexpected result archive path.' }
    $folder = Join-Path $env:LOCALAPPDATA ('Oakestra\Results\' + $projectKey)
    New-Item -ItemType Directory -Path $folder -Force | Out-Null
    & (Join-Path (Split-Path (Get-OakSshPath $authPath) -Parent) 'scp.exe') -F $setup.SshConfig "$($Server.alias):$archive" $folder
    if ($LASTEXITCODE -ne 0) { throw 'Result download failed.' }
    Write-Host "Downloaded to $folder"
}


try {
if ($Interactive -and $NonInteractive) { throw 'Choose either -Interactive or -NonInteractive, not both.' }
if ($guided -and -not $provided.Action) {
    $Action = Read-OakChoice 'Action' @('Open','Check','LoadRun','LoadNew','LoadStatus','LoadFetch','LoadStop','Prepare','Provision','Configure','TrustHost') 'Open' '' @{
        Open='Open a remote coding workspace';Check='Check/prepare a workspace without opening VS Code';
        LoadRun='Create/select a workload, deploy and run it';LoadNew='Create a private workload locally';
        LoadStatus='Show the current owned load run';LoadFetch='Download the current finished run';LoadStop='Stop the current owned load run';
        Prepare='Prepare/check the laptop editor';Provision='Prepare a new Linux development host';
        Configure='Create/edit the private inventory';TrustHost='Review and explicitly trust an SSH host key'
    }
}
if ($provided.RunId -and $Action -ne 'LoadRun') { throw 'RunId applies only to LoadRun. LoadStatus, LoadStop and LoadFetch refer to the current owned run.' }
$inventoryAbsolute = [IO.Path]::GetFullPath($InventoryPath)
$checkoutPrefix = [IO.Path]::GetFullPath($repo).TrimEnd('\') + '\'
if ($inventoryAbsolute.StartsWith($checkoutPrefix,[StringComparison]::OrdinalIgnoreCase) -and -not $inventoryAbsolute.StartsWith((Join-Path $guide '.runtime\'),[StringComparison]::OrdinalIgnoreCase)) { throw 'Keep the private inventory outside Git, or under ignored debug-guide\.runtime.' }
$InventoryPath = $inventoryAbsolute
if ($Action -eq 'Configure') {
    if ($guided -and -not $provided.Edit) { $Edit = (Read-OakChoice 'Open the private inventory in Notepad?' @('Yes','No') 'Yes' '') -eq 'Yes' }
    if (-not (Test-Path -LiteralPath $InventoryPath)) {
        New-Item -ItemType Directory -Path (Split-Path $InventoryPath -Parent) -Force | Out-Null
        Copy-Item -LiteralPath (Join-Path $guide 'config\inventory.example.json') -Destination $InventoryPath
    }
    $keyFile = Join-Path (Split-Path $InventoryPath -Parent) 'known_hosts'
    if (-not (Test-Path -LiteralPath $keyFile)) { [IO.File]::WriteAllText($keyFile, '') }
    Write-Host "Private inventory: $InventoryPath"
    Write-Host "Verified SSH host keys: $keyFile"
    if ($Edit) { Start-Process notepad.exe -ArgumentList @($InventoryPath) }
    return
}
$inventory = Read-OakInventory
# Resolve selections before touching credentials, editor setup or SSH.
if ($Action -notin @('Prepare','LoadNew')) {
    $role = ''
    if ((-not $HostAlias -or $HostAlias -notin @($inventory.servers.alias)) -and $Action -in @('Open','Check') -and $Component) {
        $owned = Read-OakComponents
        if ($owned.ContainsKey($Component)) { $role = $owned[$Component].role }
        elseif ($Component -eq 'loadgen') { $role = 'loadgen' }
    }
    $server = Select-OakHost $inventory -LoadOnly:($Action -like 'Load*') -Role $role
}
if ($Action -in @('Open','Check')) {
    $Component = Select-OakComponent $server
    if ($server.role -eq 'loadgen') {
        $Mode = Read-OakChoice 'Mode for the load-generator editor' @('Debug') 'Debug' $Mode
    } elseif ($guided -and -not $provided.Mode) {
        $Mode = Read-OakChoice 'Run mode' @('Debug','Release') 'Debug' '' @{Debug='Breakpoints and stepping';Release='Run without breakpoints'}
    }
    if ($Component -notmatch '^[A-Za-z0-9_]+$') { throw 'Invalid component name in the manifest.' }
    if ($guided -and $Action -eq 'Open' -and -not $provided.NoOpen) { $NoOpen = (Read-OakChoice 'Open VS Code after preparation?' @('Yes','No') 'Yes' '') -eq 'No' }
}
if ($Action -in @('LoadNew','LoadRun')) { Read-OakLoadSettings }
if ($Action -eq 'LoadNew') { return } # Local file creation does not need SSH or VS Code.
if ($guided -and $Action -notlike 'Load*' -and -not $provided.ForceSetup) {
    $ForceSetup = (Read-OakChoice 'Refresh the laptop editor setup?' @('No','Yes') 'No' '' @{No='Reuse the cached setup';Yes='Check/repair the project-only editor'}) -eq 'Yes'
}
# Both projects share the isolated local profile. Release this lock before
# password prompts, SSH, deployment or opening any editor window.
$editor = Use-OakEditorSetupLock {
    $auth = Initialize-OakPasswordStore $guide $inventory
    $statePath = Join-Path $profileRoot 'setup.json'
    $state = $null
    if (-not $ForceSetup -and (Test-Path -LiteralPath $statePath)) {
        $candidate = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
        if ($candidate.Version -eq 3 -and $candidate.CredentialAdapterPath -eq (Get-OakSshPath $auth) -and $candidate.SetupHash -eq (Get-FileHash -LiteralPath $PSCommandPath).Hash -and $candidate.InventoryHash -eq (Get-FileHash -LiteralPath $InventoryPath).Hash -and $candidate.KnownKeysHash -eq (Get-FileHash -LiteralPath (Join-Path (Split-Path $InventoryPath -Parent) 'known_hosts')).Hash) {
            $required = @($candidate.CodePath,$candidate.SshConfig,(Join-Path $candidate.UserDataPath 'User\settings.json'),(Join-Path $candidate.ExtensionsPath 'oakestra.saved-passwords-1.1.2\package.json'))
            if (-not @($required | Where-Object { -not $_ -or -not (Test-Path -LiteralPath $_) }).Count) { $state = $candidate }
        }
    }
    if (-not $state) { $state = Setup-OakEditor $inventory $auth }
    else {
        Install-OakCredentialExtension $guide $auth $state.CodePath $state.UserDataPath $state.ExtensionsPath
        Write-Host 'Using the prepared project-only editor; server tools are reused.'
    }
    [pscustomobject]@{Auth = $auth; Setup = $state}
}
$authPath = $editor.Auth
$setup = $editor.Setup
if ($Action -eq 'TrustHost') {
    $scan = Join-Path $env:TEMP ('oakestra-host-key-' + [guid]::NewGuid().ToString('N'))
    try {
        $oldPreference = $ErrorActionPreference
        try { $ErrorActionPreference = 'Continue'; $keys = @(& ssh-keyscan.exe -T 5 $server.ip 2>$null) } finally { $ErrorActionPreference = $oldPreference }
        if (-not $keys.Count) {
            # Negotiate with the normal client if ssh-keyscan cannot negotiate this server.
            # Trust is temporary: no password/login key is sent, and permanent storage still needs confirmation.
            $oldPreference = $ErrorActionPreference
            try {
                $ErrorActionPreference = 'Continue'
                & $setup.SshPath -T -F $setup.SshConfig -o BatchMode=yes -o PasswordAuthentication=no -o PubkeyAuthentication=no -o KbdInteractiveAuthentication=no -o StrictHostKeyChecking=accept-new -o GlobalKnownHostsFile=NUL -o "UserKnownHostsFile=$scan" -o ConnectTimeout=8 ("root@" + $server.ip) exit 2>$null | Out-Null
            } finally { $ErrorActionPreference = $oldPreference }
            if (Test-Path -LiteralPath $scan) { $keys = @(Get-Content -LiteralPath $scan | Where-Object { $_ -and -not $_.StartsWith('#') }) }
        }
        if (-not $keys.Count) { throw 'No SSH host key was returned. Check SSH reachability or obtain its public host key from the server console.' }
        [IO.File]::WriteAllLines($scan, $keys, [Text.UTF8Encoding]::new($false))
        & ssh-keygen.exe -lf $scan
        $answer = Read-OakChoice 'Trust these fingerprints after checking the server console?' @('No','Yes') 'No' ''
        if ($answer -ne 'Yes') { throw 'Host key was not added.' }
        $known = Join-Path (Split-Path $InventoryPath -Parent) 'known_hosts'
        Use-OakEditorSetupLock {
            [IO.File]::AppendAllText($known, ([string]::Join("`n",$keys) + "`n"), [Text.UTF8Encoding]::new($false))
            Setup-OakEditor $inventory $authPath | Out-Null
        }
    } finally { Remove-Item -LiteralPath $scan -ErrorAction SilentlyContinue }
    return
}
if ($Action -eq 'Prepare') { Write-Host 'Laptop setup is ready. Use -Action Provision once for a new Linux development host.'; return }
Select-OakPassword $authPath $server -AskReuse:(-not $NonInteractive)
$remoteRoot = $inventory.remoteRoot.TrimEnd('/')
$remoteRepo = $remoteRoot + '/' + $inventory.repositories.$projectKey.directory
if ($Action -like 'Load*') { Invoke-OakLoad $server; return }
if ($Action -eq 'Provision') {
    Send-OakPrivateConfig $server
    $helper = Join-Path $guide 'helpers\linux\provision.py'
    Copy-OakRemote $server $helper '/root/.config/oakestra-debug/provision.py'
    Invoke-OakSsh $server 'python3 /root/.config/oakestra-debug/provision.py'
    return
}
if ($server.role -ne 'loadgen') {
    foreach ($peer in $inventory.servers | Where-Object { $_.role -ne 'loadgen' -and $_.alias -ne $server.alias }) { Select-OakPassword $authPath $peer }
}
# Distribute private topology only; source checkouts remain independent.
foreach ($peer in $inventory.servers | Where-Object { ($server.role -eq 'loadgen' -and $_.alias -eq $server.alias) -or ($server.role -ne 'loadgen' -and $_.role -ne 'loadgen') }) { Send-OakPrivateConfig $peer }
$prepare = 'python3 ' + (Quote-OakShell "$remoteRepo/debug-guide/helpers/linux/prepare-workspace.py") + ' --mode ' + $Mode.ToLowerInvariant() + ' --component ' + $Component
Invoke-OakSsh $server $prepare
$workspace = "$remoteRepo/debug-guide/.runtime/workspaces/$Mode-$Component.code-workspace"
if ($NoOpen -or $Action -eq 'Check') { Write-Host "Ready: $($server.alias) $workspace"; return }
$windowOption = if ($NewWindow) { '--new-window' } else { '--reuse-window' }
& $setup.CodePath --user-data-dir $setup.UserDataPath --extensions-dir $setup.ExtensionsPath $windowOption --remote "ssh-remote+$($server.alias)" $workspace
if ($LASTEXITCODE -ne 0) { throw 'VS Code could not open the remote workspace.' }
Write-Host "Ready: $($server.alias), $Component, $Mode. F5 starts the selected profile; Ctrl+Shift+F5 rebuilds and runs it again."
} catch {
    Write-Host ("Oakestra launcher: " + $_.Exception.Message) -ForegroundColor Red
    Write-Host 'Correct the input or connection, then run again. Use -Verbose for the script location.'
    Write-Verbose $_.ScriptStackTrace
    exit 1
}
