[CmdletBinding()]
param(
    [ValidateSet('oak-root','oak-cluster-a','oak-cluster-b','oak-worker-a1','oak-worker-a2','oak-worker-b1','oak-worker-b2','oak-loadgen')]
    [string]$HostAlias = 'oak-root',
    [ValidateSet('Debug','Release')]
    [string]$Mode = 'Debug',
    [string]$Component,
    [switch]$RepairSetup,
    [switch]$NoOpen
)
$ErrorActionPreference = 'Stop'
& (Join-Path (Split-Path $PSScriptRoot -Parent) 'Start-Development.ps1') -HostAlias $HostAlias -Mode $Mode -Component $Component -NoOpen:$NoOpen -RepairSetup:$RepairSetup
