param(
    [Parameter(Mandatory=$true)][string]$PodAddress,
    [Parameter(Mandatory=$true)][int]$SshPort,
    [string]$IdentityFile = (Join-Path $env:USERPROFILE ".ssh/id_ed25519"),
    [int]$LocalPort = 17860
)
Write-Host "FoxMotion 游戏动画工作台 http://127.0.0.1:$LocalPort/?studio=game"
ssh -N -T -o IdentitiesOnly=yes -o ForwardAgent=no -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L "127.0.0.1:${LocalPort}:127.0.0.1:7860" -p $SshPort -i $IdentityFile "root@$PodAddress"
exit $LASTEXITCODE
