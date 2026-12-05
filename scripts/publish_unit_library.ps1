param(
    [Parameter(Mandatory)][string]$AssetRoot,
    [Parameter(Mandatory)][string]$Stage,
    [Parameter(Mandatory)][string]$Python
)
$ErrorActionPreference = "Stop"
$area = (Resolve-Path -LiteralPath $AssetRoot).Path
$stagePath = (Resolve-Path -LiteralPath $Stage).Path
$live = Join-Path $area 'game_assert'
$bin = Join-Path $area 'bin'
$tag = Get-Date -Format 'yyyyMMdd-HHmmss'
$archive = Join-Path $bin $tag
function Assert-Under([string]$Path, [string]$Root) {
    $full = [IO.Path]::GetFullPath($Path)
    $boundary = [IO.Path]::GetFullPath($Root).TrimEnd('\') + '\'
    if (-not $full.StartsWith($boundary, [StringComparison]::OrdinalIgnoreCase)) {
        throw "目标越界 $full"
    }
    for ($parent=$full; $parent; $parent=[IO.Path]::GetDirectoryName($parent)) {
        if (Test-Path -LiteralPath $parent) {
            if ((Get-Item -Force -LiteralPath $parent).Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw "请使用实际目录 $parent"
            }
        }
    }
}
$workspace = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
Assert-Under $stagePath $workspace
Assert-Under $live $area
Assert-Under $archive $area
if ($stagePath -eq $live -or $stagePath.StartsWith($live+'\',[StringComparison]::OrdinalIgnoreCase) -or $stagePath.StartsWith($bin+'\',[StringComparison]::OrdinalIgnoreCase)) {
    throw "候选目录必须独立于现行版与归档"
}
if (-not (Test-Path -LiteralPath $live -PathType Container) -or (Test-Path -LiteralPath $archive)) {
    throw "现行版或归档位置无效"
}
& $Python -X utf8 -m scripts.unit_library check $stagePath
if ($LASTEXITCODE -ne 0) { throw '候选库校验失败' }
$manifest = Get-Content -LiteralPath (Join-Path $stagePath '资源清单.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$updates = @()
foreach ($unit in $manifest.units) {
    $target = Join-Path $area ("unit_f/" + $unit.id + ".png")
    Assert-Under $target $area
    if (-not (Test-Path -LiteralPath $target)) { continue }
    $new = Join-Path $stagePath ($unit.name + "/原画.png")
    Assert-Under $new $stagePath
    $hash = (Get-FileHash -LiteralPath $target).Hash
    if ($hash -eq (Get-FileHash -LiteralPath $new).Hash) { continue }
    # Preserve incoming art that was independently changed after the last release.
    $known = @("原画.png","参考/原画.png","V2/参考/原画.png") | ForEach-Object {
        $old = Join-Path $live ($unit.name + "/" + $_)
        if (Test-Path -LiteralPath $old) { (Get-FileHash -LiteralPath $old).Hash }
    }
    if ($known -contains $hash) { $updates += $unit }
}
$history = Join-Path $archive 'game_assert'
Assert-Under $history $bin
New-Item -ItemType Directory -Path $archive | Out-Null
$oldMoved = $false
$newMoved = $false
$replaced = @()
try {
    Move-Item -LiteralPath $live -Destination $history
    $oldMoved = $true
    Move-Item -LiteralPath $stagePath -Destination $live
    $newMoved = $true
    foreach ($u in $updates) {
        $relative = "unit_f/" + $u.id + ".png"
        $out = Join-Path $area $relative
        $back = Join-Path $archive $relative
        Assert-Under $out $area
        Assert-Under $back $archive
        [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($back)) | Out-Null
        $newArt = Join-Path $live ($u.name + "/原画.png")
        # Atomic destination replacement keeps the previous bytes in the archive.
        $temp = Join-Path ([IO.Path]::GetDirectoryName($out)) ([Guid]::NewGuid().ToString()+".tmp")
        Copy-Item -LiteralPath $newArt -Destination $temp
        [IO.File]::Replace($temp,$out,$back)
        $replaced += $u
    }
} catch {
    foreach ($u in $replaced) {
        $relative = "unit_f/" + $u.id + ".png"
        Copy-Item -LiteralPath (Join-Path $archive $relative) -Destination (Join-Path $area $relative) -Force
    }
    if ($newMoved) { Move-Item -LiteralPath $live -Destination $stagePath }
    if ($oldMoved) { Move-Item -LiteralPath $history -Destination $live }
    throw
}
Write-Output $archive
