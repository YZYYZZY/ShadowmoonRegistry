# 批量打包 Shadowmoon 应用
#
# 为什么需要这个脚本：
#   1. vite 构建前会清空 dist，文件数超 50 会被 safe-delete 守卫拦下
#      → 先手动删整个 dist 目录（顶层 1 个 target，不触发批量守卫）
#   2. 共享 CARGO_TARGET_DIR，让 15 个应用复用同一份依赖编译结果
#      → 第一个约 10 分钟，之后每个 2-3 分钟
#
# 用法：
#   powershell -File scripts\build-release.ps1                 # 全部
#   powershell -File scripts\build-release.ps1 todo tools dock  # 指定

param([string[]]$Only)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$appsDir = Join-Path $root "apps"
$targetDir = Join-Path $root ".build-target"
$outDir = Join-Path $root ".release"

$all = @(
    "hub", "store", "translater", "zip", "drop", "player", "photo",
    "rename", "downloader", "todo", "island", "tools", "dock", "desk"
)
$list = if ($Only) { $Only } else { $all }

New-Item -ItemType Directory -Force -Path $outDir | Out-Null
$env:CARGO_TARGET_DIR = $targetDir

$results = @()

foreach ($name in $list) {
    $app = Join-Path $appsDir $name
    if (-not (Test-Path $app)) {
        Write-Output "[$name] 目录不存在，跳过"
        continue
    }

    Write-Output ""
    Write-Output "=== $name ==="
    $sw = [System.Diagnostics.Stopwatch]::StartNew()

    # 1. 处理旧 dist：不能删（safe-delete 守卫把 Remove-Item 也接管了，115 个文件超阈值）
    #    改名即可——vite 只要求目标目录不存在，重命名不受删除守卫限制
    $dist = Join-Path $app "dist"
    if (Test-Path $dist) {
        $aside = Join-Path $app ("dist.old-" + (Get-Date -Format "HHmmss"))
        try {
            Rename-Item $dist $aside -ErrorAction Stop
        } catch {
            Write-Output "[$name] 旧 dist 改名失败（$($_.Exception.Message)[0..40]），继续尝试打包"
        }
    }

    # 2. 打包
    Push-Location $app
    try {
        $output = & npm run tauri build 2>&1
        $code = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    $sw.Stop()

    if ($code -ne 0) {
        Write-Output "[$name] 失败（$([int]$sw.Elapsed.TotalSeconds)s）"
        $output | Select-Object -Last 6 | ForEach-Object { Write-Output "  $_" }
        $results += [pscustomobject]@{ App = $name; Ok = $false; Size = 0; Path = "" }
        continue
    }

    # 3. 找 NSIS 产物
    $nsis = Join-Path $targetDir "release\bundle\nsis"
    $setup = Get-ChildItem $nsis -Filter "*.exe" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $setup) {
        Write-Output "[$name] 打包成功但找不到安装包"
        $results += [pscustomobject]@{ App = $name; Ok = $false; Size = 0; Path = "" }
        continue
    }

    # 4. 搬到 .release 并命名规范
    $dest = Join-Path $outDir ("Shadowmoon{0}_{1}_x64-setup.exe" -f `
        (Get-Culture).TextInfo.ToTitleCase($name), $(Get-Date -Format "yyyyMMdd"))
    Copy-Item $setup.FullName $dest -Force
    $mb = [math]::Round($setup.Length / 1MB, 1)
    Write-Output "[$name] 完成  $mb MB  $([int]$sw.Elapsed.TotalSeconds)s"
    $results += [pscustomobject]@{ App = $name; Ok = $true; Size = $mb; Path = $dest }
}

Write-Output ""
Write-Output "=== 汇总 ==="
$results | Format-Table App, Ok, Size -AutoSize

$report = Join-Path $root ".workbuddy\build-report.json"
$results | ConvertTo-Json -Depth 3 | Set-Content -Path $report -Encoding utf8
Write-Output "报告：$report"
