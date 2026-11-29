[CmdletBinding()]
param(
    [ValidateSet('oak-root','oak-cluster-a','oak-cluster-b','oak-worker-a1','oak-worker-a2','oak-worker-b1','oak-worker-b2','oak-loadgen')]
    [string]$HostAlias,
    [ValidateSet('Debug','Release')]
    [string]$Mode = 'Debug',
    [string]$Component,
    [switch]$RepairSetup,
    [switch]$NoOpen
)
$ErrorActionPreference = 'Stop'
$guide = Join-Path $PSScriptRoot 'debug-guide'
$setupScript = Join-Path $guide 'Setup-VSCode.ps1'
$statePath = Join-Path $env:LOCALAPPDATA 'Oakestra\VSCode\setup.json'
$setup = $null
if (-not $RepairSetup -and (Test-Path -LiteralPath $statePath)) {
    $candidate = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
    if ($candidate.Version -eq 2 -and $candidate.SetupHash -eq (Get-FileHash -LiteralPath $setupScript -Algorithm SHA256).Hash) {
        $required = @($candidate.CodePath,$candidate.SshPath,$candidate.SshConfig,(Join-Path $candidate.UserDataPath 'User\settings.json'),$candidate.ExtensionsPath)
        if (-not @($required | Where-Object { -not $_ -or -not (Test-Path -LiteralPath $_) }).Count) { $setup = $candidate }
    }
}
if (-not $setup) { $setup = & $setupScript }
else { Write-Host 'Using the prepared Oakestra-only editor. No setup or installation is running.' }
$servers = Get-Content -LiteralPath (Join-Path $guide 'servers.json') -Raw | ConvertFrom-Json
if (-not $HostAlias) {
    Write-Host "`nChoose the server whose source you want to edit:"
    for ($i=0; $i -lt $servers.Count; $i++) {
        Write-Host ('  {0}. {1,-17} {2,-15} {3}' -f ($i+1),$servers[$i].alias,$servers[$i].ip,$servers[$i].role)
    }
    $answer = Read-Host 'Server number [1]'
    if (-not $answer) { $answer = '1' }
    $number = 0
    if (-not [int]::TryParse($answer,[ref]$number) -or $number -lt 1 -or $number -gt $servers.Count) { throw 'Choose a listed server number.' }
    $HostAlias = $servers[$number-1].alias
}
$server = $servers | Where-Object { $_.alias -eq $HostAlias }
$core = Test-Path -LiteralPath (Join-Path $PSScriptRoot 'go_node_engine')
$repository = if ($core) { 'oakestra-load-balancing-project' } else { 'oakestra-net-load-balancing-project' }
$defaults = if ($core) { @{root='system_manager';cluster='cluster_manager';worker='nodeengined'} } else { @{root='root_service_manager';cluster='cluster_service_manager';worker='NetManager'} }
if ($server.role -eq 'loadgen') {
    if ($Component -or $Mode -eq 'Release') { throw 'Load Generator opens an editing/tmux workspace; choose Debug with no Component.' }
    $Component = 'loadgen'
} else {
    if (-not $Component) { $Component = $defaults[$server.role] }
    $owned = @{}
    foreach ($manifest in @('components.json','worker-components.json')) {
        $data = Get-Content -LiteralPath (Join-Path $guide $manifest) -Raw | ConvertFrom-Json
        foreach ($property in $data.PSObject.Properties) { $owned[$property.Name] = $property.Value }
    }
    if (-not $owned.ContainsKey($Component) -or $owned[$Component].role -ne $server.role) { throw "Component '$Component' does not belong on $HostAlias in this project." }
}
# Component names originate in the project's manifests; reject shell metacharacters.
if ($Component -notmatch '^[A-Za-z0-9_]+$') { throw 'Invalid component name.' }
$remoteRoot = "/opt/oakestra-dev/$repository"
$prepare = "python3 $remoteRoot/debug-guide/scripts/prepare-workspace.py --mode $($Mode.ToLowerInvariant()) --component $Component"
Write-Host "`nPreparing $HostAlias ($($server.ip)). Enter its SSH password when requested."
& $setup.SshPath -F $setup.SshConfig -o StrictHostKeyChecking=yes -o PubkeyAuthentication=no -o PreferredAuthentications=password,keyboard-interactive $HostAlias $prepare
if ($LASTEXITCODE -ne 0) { throw 'Remote workspace preparation failed. VS Code was not opened.' }
$workspace = "$remoteRoot/debug-guide/.runtime/workspaces/$Mode-$Component.code-workspace"
if ($NoOpen) { Write-Host "Ready: $HostAlias $workspace"; return }
& $setup.CodePath --user-data-dir $setup.UserDataPath --extensions-dir $setup.ExtensionsPath --new-window --remote "ssh-remote+$HostAlias" $workspace
if ($LASTEXITCODE -ne 0) { throw "VS Code returned $LASTEXITCODE" }
if ($server.role -eq 'loadgen') {
    Write-Host "Opened $HostAlias. Use Ctrl+Shift+B for the default tmux smoke load, or Terminal > Run Task for status/attach/stop." -ForegroundColor Green
} else {
    Write-Host "Opened $HostAlias in $Mode mode. Enter the password in VS Code, save your edits, then press F5." -ForegroundColor Green
}
