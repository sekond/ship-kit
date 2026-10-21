# Registers the PC's self-hosted runners for one repository of the sekond account.
# Fetches a one-hour registration token with the GitHub CLI and pipes it straight into the
# setup script inside WSL, so the token is never typed, shown or written to disk.
#
#   & .\runner\register-runner.ps1 -Repo sekond/sekond -Area private
#   & .\runner\register-runner.ps1 -Repo sekond/StockScore -Area private -Instances 2 -Docker
param(
    [Parameter(Mandatory)] [ValidatePattern('^sekond/[A-Za-z0-9._-]+$')] [string] $Repo,
    [Parameter(Mandatory)] [ValidateSet('work', 'private')] [string] $Area,
    [ValidateRange(1, 4)] [int] $Instances = 1,
    [switch] $Docker,
    [string] $Distro = 'Ubuntu-24.04'
)
$ErrorActionPreference = 'Stop'
# The setup script next to this file, as WSL sees it: C:\a\b becomes /mnt/c/a/b.
$win = Join-Path $PSScriptRoot 'setup-runner.sh'
$script = '/mnt/' + $win.Substring(0, 1).ToLower() + ($win.Substring(2) -replace '\\', '/')
$wslArgs = @('-d', $Distro, '-u', 'root', '--', 'bash', $script, '--repo', $Repo, '--area', $Area, '--instances', "$Instances")
if ($Docker) { $wslArgs += '--docker' }

$token = gh api -X POST "repos/$Repo/actions/runners/registration-token" --jq .token
if (-not $token) { throw "No registration token for $Repo (is gh logged in as the owner?)" }
$token | wsl.exe @wslArgs
$code = $LASTEXITCODE
Remove-Variable token
if ($code -ne 0) { throw "setup script exited $code for $Repo" }
gh api "repos/$Repo/actions/runners" --jq '.runners[] | [.name, .status, ([.labels[].name] | join(","))] | @tsv'
