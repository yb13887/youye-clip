# live-clip 一键安装脚本（Windows PowerShell）
# 用法：
#   .\setup.ps1              # 安装最小环境（FFmpeg + Whisper + Qwen3-ASR 0.6B + 对齐 + 说话人模型）
#   .\setup.ps1 -Full        # 额外下载 Qwen3-ASR 1.7B（约 4.4GB）
param([switch]$Full)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root
Write-Host "== live-clip 安装 ==" -ForegroundColor Cyan
Write-Host "项目目录：$root"

# 1) Python 3.12
function Get-Python {
    try { & py -3.12 -c "import sys;print(sys.version)" 2>$null; if ($LASTEXITCODE -eq 0) { return @("py","-3.12") } } catch {}
    try { & python -c "import sys;assert sys.version_info[:2]==(3,12);print(sys.version)" 2>$null; if ($LASTEXITCODE -eq 0) { return @("python") } } catch {}
    return $null
}
$py = Get-Python
if (-not $py) {
    Write-Host "未找到 Python 3.12，尝试用 winget 安装…" -ForegroundColor Yellow
    winget install --id Python.Python.3.12 -e --accept-package-agreements --accept-source-agreements
    $py = Get-Python
}
if (-not $py) { Write-Host "请先安装 Python 3.12：https://www.python.org/downloads/" -ForegroundColor Red; exit 1 }

# 2) 虚拟环境（放在 .python，启动脚本按这个路径找）
if (-not (Test-Path "$root\.python\python.exe")) {
    Write-Host "创建虚拟环境 .python …" -ForegroundColor Cyan
    & $py[0] @($py | Select-Object -Skip 1) -m venv "$root\.python"
}
$pyExe = "$root\.python\python.exe"
& $pyExe -m pip install --upgrade pip
Write-Host "安装 Python 依赖…" -ForegroundColor Cyan
& $pyExe -m pip install -r "$root\requirements.txt"

# 3) NVIDIA 显卡则装 CUDA 版 torch
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    Write-Host "检测到 NVIDIA 显卡，安装 CUDA 版 torch…" -ForegroundColor Cyan
    & $pyExe -m pip install torch --index-url https://download.pytorch.org/whl/cu128
}

# 4) 下载 FFmpeg / 模型
Write-Host "下载 FFmpeg 与模型（走 hf-mirror）…" -ForegroundColor Cyan
if ($Full) {
    & $pyExe -X utf8 -m app.downloader --full
} else {
    & $pyExe -X utf8 -m app.downloader
}

# 5) 桌面快捷方式
try {
    $sh = New-Object -ComObject WScript.Shell
    $lnk = $sh.CreateShortcut((Join-Path ([Environment]::GetFolderPath("Desktop")) "直播切片工作台.lnk"))
    $lnk.TargetPath = "wscript.exe"
    $lnk.Arguments = "`"$root\liveclip-silent.vbs`""
    $lnk.WorkingDirectory = $root
    $lnk.IconLocation = "$root\assets\app-icon-v2.ico,0"
    $lnk.Save()
    Write-Host "已创建桌面快捷方式" -ForegroundColor Green
} catch { Write-Host "桌面快捷方式创建失败（不影响使用）：$_" -ForegroundColor Yellow }

Write-Host ""
Write-Host "安装完成！双击桌面「直播切片工作台」启动，或运行 liveclip.cmd" -ForegroundColor Green
