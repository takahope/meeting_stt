# 會議語音轉錄工作台（MeetingSTT）Windows 單一安裝檔建置腳本
# 用途：
#   1. 編譯前端靜態資源（web/dist）
#   2. 下載並選填驗證版本鎖定之獨立 Python 3.12、uv 與 ffmpeg/ffprobe
#   3. 組裝乾淨的主程式原始碼目錄（排除 .git、.venv、錄音、金鑰與輸出物）
#   4. 以隨附 uv 預先安裝純 Python 基礎雲端啟動依賴（win-cloud, desktop，不含 PyTorch/CUDA）
#   5. 呼叫 Inno Setup 編譯器（iscc.exe）產出 Per-User 單一安裝檔
#
# 使用範例：
#   pwsh -File packaging/windows/build_installer.ps1 -Version 0.1.0 -OutDir build/windows/dist

param(
    [string]$Version = "0.1.0",
    [string]$OutDir = "",
    [string]$WorkDir = "",
    [string]$CudaIndexUrl = "https://download.pytorch.org/whl/cu124",
    [string]$PythonStandaloneVersion = "3.12.8",
    [string]$PythonStandaloneTag = "20250106",
    [string]$PythonStandaloneSha256 = "",
    [string]$UvVersion = "0.5.14",
    [string]$UvSha256 = "",
    [string]$FfmpegUrl = "",
    [string]$FfmpegSha256 = "",
    [switch]$SkipWebBuild,
    [switch]$SkipBinaryDownload,
    [string]$IsccPath = ""
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

function Write-Step {
    param([string]$Message)
    Write-Host "`n==> $Message" -ForegroundColor Cyan
}

function Assert-LastExitCode {
    param([string]$StepName)
    if ($LASTEXITCODE -ne 0) {
        throw "$StepName 失敗（結束碼 $LASTEXITCODE）。"
    }
}

function Assert-FileSha256 {
    param(
        [string]$FilePath,
        [string]$ExpectedSha256,
        [string]$Label
    )
    $actual = (Get-FileHash -Algorithm SHA256 -Path $FilePath).Hash.ToLowerInvariant()
    Write-Host "    $Label SHA-256: $actual"
    if (-not [string]::IsNullOrWhiteSpace($ExpectedSha256)) {
        $expected = $ExpectedSha256.Trim().ToLowerInvariant()
        if ($actual -ne $expected) {
            Remove-Item -Path $FilePath -Force -ErrorAction SilentlyContinue
            throw "$Label SHA-256 校驗失敗！預期 $expected，實際 $actual。"
        }
        Write-Host "    $Label SHA-256 校驗通過。" -ForegroundColor Green
    } else {
        Write-Host "    提醒：未指定 $Label 之 SHA-256 預期值，建議正式發行時傳入校驗碼以鎖定產物。" -ForegroundColor Yellow
    }
}

function Download-File {
    param(
        [string]$Url,
        [string]$Destination,
        [string]$ExpectedSha256,
        [string]$Label
    )
    Write-Host "    下載 $Label：$Url"
    $parent = Split-Path -Parent $Destination
    if (-not (Test-Path $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    $ProgressPreference = "SilentlyContinue"
    Invoke-WebRequest -Uri $Url -OutFile $Destination -UseBasicParsing
    Assert-FileSha256 -FilePath $Destination -ExpectedSha256 $ExpectedSha256 -Label $Label
}

function Copy-FilteredDirectory {
    param(
        [string]$SourceDir,
        [string]$DestDir
    )
    $excludedDirs = @(
        ".git",
        ".venv",
        ".scratch",
        ".claude",
        "__pycache__",
        ".pytest_cache",
        "node_modules",
        "out",
        "output",
        "eval_runs",
        "build",
        "dist"
    )
    $excludedFilePatterns = @(
        "*.pyc",
        "*.pyo",
        "*.m4a",
        "*.mp3",
        "*.mp4",
        "*.wav",
        "*.srt",
        "*.tmp",
        "*.docx",
        ".DS_Store",
        ".env",
        ".env.*",
        "secrets.toml",
        "*_transcript.md",
        "*_summary.md",
        "*_summary_*.md",
        "*_raw_asr.json",
        "*_eval*.json"
    )

    New-Item -ItemType Directory -Path $DestDir -Force | Out-Null
    Get-ChildItem -Path $SourceDir -Force | ForEach-Object {
        $item = $_
        if ($item.PSIsContainer) {
            if ($excludedDirs -contains $item.Name -or $item.Name.EndsWith(".egg-info")) {
                return
            }
            Copy-FilteredDirectory -SourceDir $item.FullName -DestDir (Join-Path $DestDir $item.Name)
        } else {
            foreach ($pattern in $excludedFilePatterns) {
                if ($item.Name -like $pattern) {
                    return
                }
            }
            Copy-Item -Path $item.FullName -Destination (Join-Path $DestDir $item.Name) -Force
        }
    }
}

function Resolve-IsccExecutable {
    param([string]$RequestedPath)
    if (-not [string]::IsNullOrWhiteSpace($RequestedPath)) {
        if (-not (Test-Path $RequestedPath)) {
            throw "找不到指定的 Inno Setup 編譯器：$RequestedPath"
        }
        return (Resolve-Path $RequestedPath).Path
    }

    $cmd = Get-Command "iscc.exe" -ErrorAction SilentlyContinue
    if ($null -ne $cmd) {
        return $cmd.Source
    }

    $pf86 = [Environment]::GetEnvironmentVariable("ProgramFiles(x86)")
    $pf64 = [Environment]::GetEnvironmentVariable("ProgramFiles")
    $localAppData = [Environment]::GetEnvironmentVariable("LOCALAPPDATA")
    $candidates = @()
    if (-not [string]::IsNullOrWhiteSpace($pf86)) {
        $candidates += (Join-Path $pf86 "Inno Setup 6\ISCC.exe")
    }
    if (-not [string]::IsNullOrWhiteSpace($pf64)) {
        $candidates += (Join-Path $pf64 "Inno Setup 6\ISCC.exe")
    }
    if (-not [string]::IsNullOrWhiteSpace($localAppData)) {
        $candidates += (Join-Path $localAppData "Programs\Inno Setup 6\ISCC.exe")
    }
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) {
            return $candidate
        }
    }

    throw "找不到 Inno Setup 6 編譯器（iscc.exe）；請先安裝 Inno Setup 6 或透過 -IsccPath 指定路徑。"
}

# 計算專案根目錄與預設暫存／輸出路徑（皆位於已忽略的 build\windows 下，不汙染開發工作區）
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = (Resolve-Path (Join-Path $ScriptDir "..\..")).Path
$IssPath = Join-Path $ScriptDir "MeetingSTT.iss"

if ([string]::IsNullOrWhiteSpace($WorkDir)) {
    $StageDir = Join-Path $RepoRoot "build\windows\stage"
} else {
    $StageDir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($WorkDir)
}

if ([string]::IsNullOrWhiteSpace($OutDir)) {
    $ResolvedOutDir = Join-Path $RepoRoot "build\windows\dist"
} else {
    $ResolvedOutDir = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutDir)
}

$DownloadDir = Join-Path (Split-Path -Parent $StageDir) "downloads"
$StagePythonDir = Join-Path $StageDir "python"
$StageBinDir = Join-Path $StageDir "bin"
$StageAppDir = Join-Path $StageDir "app"
$StageWebDir = Join-Path $StageDir "web_dist"
$WebRoot = Join-Path $RepoRoot "web"
$WebDist = Join-Path $WebRoot "dist"

Write-Host "建置版本：$Version"
Write-Host "暫存目錄：$StageDir"
Write-Host "輸出目錄：$ResolvedOutDir"
Write-Host "CUDA 索引：$CudaIndexUrl"

# 步驟 1：編譯前端靜態資源
Write-Step "步驟 1/5：編譯前端靜態資源（web/dist）"
if (-not $SkipWebBuild) {
    Push-Location $WebRoot
    try {
        if (Test-Path "package-lock.json") {
            Write-Host "    執行 npm ci..."
            & npm ci
            Assert-LastExitCode "npm ci"
        } else {
            Write-Host "    執行 npm install..."
            & npm install
            Assert-LastExitCode "npm install"
        }
        Write-Host "    執行 npm run build..."
        & npm run build
        Assert-LastExitCode "npm run build"
    } finally {
        Pop-Location
    }
} else {
    Write-Host "    已指定 -SkipWebBuild，略過前端編譯。"
}

$WebIndex = Join-Path $WebDist "index.html"
if (-not (Test-Path $WebIndex)) {
    throw "找不到編譯後的前端入口檔：$WebIndex"
}

# 步驟 2：下載與解壓版本鎖定之獨立 Python 3.12、uv、ffmpeg/ffprobe
Write-Step "步驟 2/5：準備隨附執行工具（Python 3.12 / uv / ffmpeg / ffprobe）"
New-Item -ItemType Directory -Path $StagePythonDir -Force | Out-Null
New-Item -ItemType Directory -Path $StageBinDir -Force | Out-Null

if (-not $SkipBinaryDownload) {
    New-Item -ItemType Directory -Path $DownloadDir -Force | Out-Null

    # 2a. python-build-standalone (Windows x86_64 install_only)
    $pyFileName = "cpython-$PythonStandaloneVersion+$PythonStandaloneTag-x86_64-pc-windows-msvc-install_only.tar.gz"
    $pyUrlName = "cpython-$PythonStandaloneVersion%2B$PythonStandaloneTag-x86_64-pc-windows-msvc-install_only.tar.gz"
    $pyUrl = "https://github.com/astral-sh/python-build-standalone/releases/download/$PythonStandaloneTag/$pyUrlName"
    $pyArchive = Join-Path $DownloadDir $pyFileName
    Download-File -Url $pyUrl -Destination $pyArchive -ExpectedSha256 $PythonStandaloneSha256 -Label "python-build-standalone"

    $pyExtractDir = Join-Path $DownloadDir "python_extract"
    if (Test-Path $pyExtractDir) { Remove-Item -Path $pyExtractDir -Recurse -Force }
    New-Item -ItemType Directory -Path $pyExtractDir -Force | Out-Null
    Write-Host "    解壓縮 Python 獨立執行環境..."
    $systemTar = Join-Path $env:SystemRoot "System32\tar.exe"
    $tarExe = if (Test-Path $systemTar) { $systemTar } else { "tar" }
    & $tarExe -xzf $pyArchive -C $pyExtractDir
    Assert-LastExitCode "解壓縮 python-build-standalone"

    if (Test-Path $StagePythonDir) { Remove-Item -Path $StagePythonDir -Recurse -Force }
    $extractedPyRoot = Join-Path $pyExtractDir "python"
    if (-not (Test-Path $extractedPyRoot)) {
        throw "解壓縮後找不到 python 目錄：$extractedPyRoot"
    }
    Move-Item -Path $extractedPyRoot -Destination $StagePythonDir

    # 2b. uv (Windows x86_64)
    $uvUrl = "https://github.com/astral-sh/uv/releases/download/$UvVersion/uv-x86_64-pc-windows-msvc.zip"
    $uvArchive = Join-Path $DownloadDir "uv-$UvVersion-x86_64-pc-windows-msvc.zip"
    Download-File -Url $uvUrl -Destination $uvArchive -ExpectedSha256 $UvSha256 -Label "uv"

    $uvExtractDir = Join-Path $DownloadDir "uv_extract"
    if (Test-Path $uvExtractDir) { Remove-Item -Path $uvExtractDir -Recurse -Force }
    Expand-Archive -Path $uvArchive -DestinationPath $uvExtractDir -Force
    $uvBinary = Get-ChildItem -Path $uvExtractDir -Filter "uv.exe" -Recurse | Select-Object -First 1
    if ($null -eq $uvBinary) {
        throw "解壓縮 uv 壓縮檔後找不到 uv.exe。"
    }
    Copy-Item -Path $uvBinary.FullName -Destination (Join-Path $StageBinDir "uv.exe") -Force

    # 2c. 官方建置使用可追溯至原始碼的本機 FFmpeg 工具組。
    $ffmpegExtractDir = Join-Path $RepoRoot "build/media"
    if ($FfmpegUrl) {
        $ffmpegArchive = Join-Path $DownloadDir "ffmpeg-tools.zip"
        Download-File -Url $FfmpegUrl -Destination $ffmpegArchive -ExpectedSha256 $FfmpegSha256 -Label "ffmpeg"
        $ffmpegExtractDir = Join-Path $DownloadDir "ffmpeg_extract"
        if (Test-Path $ffmpegExtractDir) { Remove-Item -Path $ffmpegExtractDir -Recurse -Force }
        Expand-Archive -Path $ffmpegArchive -DestinationPath $ffmpegExtractDir -Force
    }
    if (-not (Test-Path $ffmpegExtractDir)) { throw "請先在 MSYS2 UCRT64 執行 bash packaging/build_ffmpeg.sh。" }
    foreach ($toolName in @("ffmpeg.exe", "ffprobe.exe")) {
        $toolFile = Get-ChildItem -Path $ffmpegExtractDir -Filter $toolName -Recurse:$([bool]$FfmpegUrl) | Select-Object -First 1
        if ($null -eq $toolFile) {
            throw "解壓縮 ffmpeg 壓縮檔後找不到 $toolName。"
        }
        Copy-Item -Path $toolFile.FullName -Destination (Join-Path $StageBinDir $toolName) -Force
    }
} else {
    Write-Host "    已指定 -SkipBinaryDownload，略過下載並驗證既有暫存執行檔。"
}

$StagePythonExe = Join-Path $StagePythonDir "python.exe"
$StagePythonwExe = Join-Path $StagePythonDir "pythonw.exe"
$StageUvExe = Join-Path $StageBinDir "uv.exe"
$StageFfmpegExe = Join-Path $StageBinDir "ffmpeg.exe"
$StageFfprobeExe = Join-Path $StageBinDir "ffprobe.exe"

foreach ($requiredBin in @($StagePythonExe, $StagePythonwExe, $StageUvExe, $StageFfmpegExe, $StageFfprobeExe)) {
    if (-not (Test-Path $requiredBin)) {
        throw "缺少必要的隨附執行檔：$requiredBin"
    }
}

# 步驟 3：組裝乾淨的主程式與靜態前端目錄
Write-Step "步驟 3/5：組裝主程式原始碼與前端資源至暫存目錄"
if (Test-Path $StageAppDir) { Remove-Item -Path $StageAppDir -Recurse -Force }
if (Test-Path $StageWebDir) { Remove-Item -Path $StageWebDir -Recurse -Force }
New-Item -ItemType Directory -Path $StageAppDir -Force | Out-Null

# 僅複製白名單項目，避免把 .git、.venv、錄音或金鑰打包進安裝檔
Copy-FilteredDirectory -SourceDir (Join-Path $RepoRoot "pipeline") -DestDir (Join-Path $StageAppDir "pipeline")
foreach ($topFile in @("meeting_pipeline.py", "pyproject.toml", "README.md", "LICENSE")) {
    $srcPath = Join-Path $RepoRoot $topFile
    if (Test-Path $srcPath) {
        Copy-Item -Path $srcPath -Destination (Join-Path $StageAppDir $topFile) -Force
    }
}

# 僅更新暫存區 app\pyproject.toml 的 [project] version（絕不更動版本庫內受追蹤的 pyproject.toml）
$StagePyproject = Join-Path $StageAppDir "pyproject.toml"
if (Test-Path $StagePyproject) {
    $pep440Pattern = '^\d+(\.\d+)*((a|b|rc)\d+)?(\.post\d+)?(\.dev\d+)?(\+[A-Za-z0-9]+(\.[A-Za-z0-9]+)*)?$'
    if ($Version -match $pep440Pattern) {
        $pyprojText = [System.IO.File]::ReadAllText($StagePyproject, [System.Text.Encoding]::UTF8)
        $updatedText = [regex]::Replace(
            $pyprojText,
            '(?ms)(^\[project\][^\[]*?^version\s*=\s*")[^"]+(")',
            ('${1}' + $Version + '${2}'),
            1
        )
        [System.IO.File]::WriteAllText($StagePyproject, $updatedText, (New-Object System.Text.UTF8Encoding($false)))
        Write-Host "    已同步暫存區 pyproject.toml 版本號：$Version"
    } else {
        Write-Host "    提醒：版本號 $Version 非標準 PEP 440 格式，保留暫存區 pyproject.toml 原版本號。" -ForegroundColor Yellow
    }
}

Copy-Item -Path $WebDist -Destination $StageWebDir -Recurse -Force

# 步驟 4：預先安裝純 Python 基礎雲端啟動依賴（win-cloud, desktop；嚴格排除 PyTorch/CUDA）
Write-Step "步驟 4/5：預先安裝基礎雲端啟動依賴（win-cloud, desktop）"
$env:PYTHONUTF8 = "1"
$baseInstallSpec = "${StageAppDir}[win-cloud,desktop]"
& $StageUvExe pip install --python $StagePythonExe "pip>=26.2" -c (Join-Path $RepoRoot "packaging/desktop-constraints.txt") $baseInstallSpec
Assert-LastExitCode "安裝基礎雲端啟動依賴（win-cloud, desktop）"

& $StagePythonExe -I -B (Join-Path $RepoRoot "packaging/notices.py") stage $StageDir $Version --out $ResolvedOutDir
Assert-LastExitCode "核對 Windows 套件與授權文件"

# 步驟 5：呼叫 Inno Setup 編譯器產出單一安裝檔
Write-Step "步驟 5/5：呼叫 Inno Setup 編譯單一安裝檔"
$ResolvedIscc = Resolve-IsccExecutable -RequestedPath $IsccPath
Write-Host "    使用編譯器：$ResolvedIscc"
New-Item -ItemType Directory -Path $ResolvedOutDir -Force | Out-Null

& $ResolvedIscc `
    "/DMyAppVersion=$Version" `
    "/DStageDir=$StageDir" `
    "/DOutputDir=$ResolvedOutDir" `
    "/DCudaIndexUrl=$CudaIndexUrl" `
    $IssPath
Assert-LastExitCode "Inno Setup 編譯安裝檔"

$ExpectedInstaller = Join-Path $ResolvedOutDir "MeetingSTT-Setup-$Version.exe"
if (-not (Test-Path $ExpectedInstaller)) {
    throw "編譯已完成但找不到預期的安裝檔輸出：$ExpectedInstaller"
}

Write-Host "`n建置完成：$ExpectedInstaller" -ForegroundColor Green
