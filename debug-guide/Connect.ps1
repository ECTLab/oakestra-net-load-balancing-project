param(
    [ValidateSet('oak-root','oak-cluster-a','oak-cluster-b','oak-worker-a1','oak-worker-a2','oak-worker-b1','oak-worker-b2','oak-loadgen')]
    [string]$HostAlias = 'oak-root'
)
$ErrorActionPreference = 'Stop'
if (-not (Get-Command code -ErrorAction SilentlyContinue)) { throw 'Install VS Code and enable its code command in PATH.' }
& code --new-window --remote "ssh-remote+$HostAlias" '/opt/oakestra-dev/oakestra-net-load-balancing-project/debug-guide/oakestra-net.code-workspace'
if ($LASTEXITCODE) { throw "VS Code returned $LASTEXITCODE" }
