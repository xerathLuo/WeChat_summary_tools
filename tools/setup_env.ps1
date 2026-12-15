# -*- coding: utf-8 -*-
<#
.SYNOPSIS
    微信群聊总结助手 —— 自动环境检查与依赖安装脚本。

.DESCRIPTION
    由根目录 install.bat 调用（也可直接执行）。支持：
      1. 检测并自动安装兼容的 Python 3.12.10（3.9 ~ 3.13，并行安装，不覆盖默认 PATH）；
      2. 检测并自动补齐 Visual C++ 2015-2022 x64 运行库（PySide6 所需）；
      3. 检查并在必要时重建损坏/版本不匹配的 .venv 虚拟环境；
      4. 安装 requirements.txt，网络失败时自动切换国内镜像源（官方 -> 清华 -> 阿里云）；
      5. 检测微信客户端（4.x 正常提示、3.x 警告不覆盖、缺失时可选安装）；
      6. 调用 check_env.py 输出完整环境自检报告。
#>
param(
    [switch]$CheckOnly,
    [switch]$ForceRebuildVenv,
    [switch]$SkipWeChatCheck,
    [switch]$NonInteractive,
    [switch]$FunctionsOnly
)

$ErrorActionPreference = "Stop"

try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
}
catch {
}

# --------------------------------------------------------------------------- #
# 日志输出
# --------------------------------------------------------------------------- #

function Write-Step {
    param([string]$Tag, [string]$Message)
    Write-Host ""
    Write-Host "=== [$Tag] $Message ===" -ForegroundColor Cyan
}

function Write-Ok {
    param([string]$Message)
    Write-Host "[ OK ] $Message" -ForegroundColor Green
}

function Write-Warn {
    param([string]$Message)
    Write-Host "[WARN] $Message" -ForegroundColor Yellow
}

function Write-Fail {
    param([string]$Message)
    Write-Host "[FAIL] $Message" -ForegroundColor Red
}

function Write-Info {
    param([string]$Message)
    Write-Host "[INFO] $Message" -ForegroundColor Gray
}

# --------------------------------------------------------------------------- #
# 基础工具函数
# --------------------------------------------------------------------------- #

function Format-CommandLineArg {
    param([string]$Arg)
    if ($null -eq $Arg -or $Arg -eq "") {
        return '""'
    }
    if ($Arg -notmatch '[\s"]') {
        return $Arg
    }
    $escaped = $Arg -replace '(\\*)"', '$1$1\"'
    $escaped = $escaped -replace '(\\+)$', '$1$1'
    return '"' + $escaped + '"'
}

function Invoke-NativeCapture {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$Arguments = @(),
        [int]$TimeoutSeconds = 30
    )

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $FilePath
    $argParts = @()
    foreach ($a in $Arguments) {
        $argParts += (Format-CommandLineArg -Arg $a)
    }
    $psi.Arguments = ($argParts -join " ")
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8

    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo = $psi

    try {
        [void]$proc.Start()
    }
    catch {
        return [PSCustomObject]@{
            ExitCode = -1
            StdOut   = ""
            StdErr   = $_.Exception.Message
        }
    }

    $stdoutTask = $proc.StandardOutput.ReadToEndAsync()
    $stderrTask = $proc.StandardError.ReadToEndAsync()

    if ($TimeoutSeconds -gt 0) {
        if (-not $proc.WaitForExit($TimeoutSeconds * 1000)) {
            try { $proc.Kill() } catch {}
            return [PSCustomObject]@{
                ExitCode = -2
                StdOut   = ""
                StdErr   = "Command timed out after ${TimeoutSeconds}s"
            }
        }
    }
    else {
        $proc.WaitForExit()
    }
    $proc.WaitForExit()

    return [PSCustomObject]@{
        ExitCode = $proc.ExitCode
        StdOut   = ($stdoutTask.GetAwaiter().GetResult() -as [string])
        StdErr   = ($stderrTask.GetAwaiter().GetResult() -as [string])
    }
}

function Invoke-DownloadWithFallback {
    param(
        [Parameter(Mandatory = $true)][string[]]$Urls,
        [Parameter(Mandatory = $true)][string]$Destination
    )

    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    }
    catch {
    }

    $parentDir = Split-Path -Parent $Destination
    if ($parentDir -and -not (Test-Path -LiteralPath $parentDir)) {
        New-Item -ItemType Directory -Path $parentDir -Force | Out-Null
    }

    $prevProgress = $ProgressPreference
    $ProgressPreference = 'SilentlyContinue'
    try {
        foreach ($url in $Urls) {
            Write-Info "尝试下载：$url"
            try {
                if (Test-Path -LiteralPath $Destination) {
                    Remove-Item -LiteralPath $Destination -Force -ErrorAction SilentlyContinue
                }
                Invoke-WebRequest -Uri $url -OutFile $Destination -UseBasicParsing -TimeoutSec 180
                if ((Test-Path -LiteralPath $Destination) -and ((Get-Item -LiteralPath $Destination).Length -gt 0)) {
                    return $true
                }
            }
            catch {
                Write-Warn "下载失败：$($_.Exception.Message)"
            }
        }
    }
    finally {
        $ProgressPreference = $prevProgress
    }

    return $false
}

function Invoke-ExternalStreaming {
    param(
        [Parameter(Mandatory = $true)][string]$FilePath,
        [string[]]$Arguments = @()
    )
    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $FilePath @Arguments | Out-Host
        return $LASTEXITCODE
    }
    catch {
        Write-Warn "执行 $FilePath 失败：$($_.Exception.Message)"
        return 1
    }
    finally {
        $ErrorActionPreference = $prevPref
    }
}

# --------------------------------------------------------------------------- #
# 1. Python 探测与自动安装（要求 64 位 Python 3.9 ~ 3.13，推荐 3.12）
# --------------------------------------------------------------------------- #

function Test-PythonCandidate {
    param(
        [Parameter(Mandatory = $true)][string]$ExePath,
        [string[]]$ExtraArgs = @()
    )

    $emptyResult = {
        param([string]$reason)
        return [PSCustomObject]@{
            Ok         = $false
            Version    = $null
            Major      = 0
            Minor      = 0
            Bits       = 0
            Executable = $null
            Reason     = $reason
        }
    }

    if ([string]::IsNullOrWhiteSpace($ExePath)) {
        return (& $emptyResult "Python 路径为空")
    }

    if ($ExePath -like "*\Microsoft\WindowsApps\*") {
        return (& $emptyResult "跳过 Microsoft Store 占位命令：$ExePath")
    }

    if ($ExePath -match '[\\/]') {
        if (-not (Test-Path -LiteralPath $ExePath)) {
            return (& $emptyResult "可执行文件不存在：$ExePath")
        }
    }
    else {
        $cmd = Get-Command $ExePath -ErrorAction SilentlyContinue
        if (-not $cmd) {
            return (& $emptyResult "未在 PATH 中找到：$ExePath")
        }
        $ExePath = $cmd.Source
    }

    $probeCode = 'import sys, struct; print("{}.{}.{}|{}|{}".format(sys.version_info.major, sys.version_info.minor, sys.version_info.micro, struct.calcsize("P")*8, sys.executable))'
    $allArgs = @()
    if ($ExtraArgs) { $allArgs += $ExtraArgs }
    $allArgs += @('-c', $probeCode)

    $res = Invoke-NativeCapture -FilePath $ExePath -Arguments $allArgs -TimeoutSeconds 15
    if ($res.ExitCode -ne 0 -or [string]::IsNullOrWhiteSpace($res.StdOut)) {
        $errMsg = if ($res.StdErr) { $res.StdErr.Trim() } else { "exit=$($res.ExitCode)" }
        return (& $emptyResult "启动失败（$ExePath $($ExtraArgs -join ' ')）：$errMsg")
    }

    $lastLine = ($res.StdOut -split "`r?`n" | Where-Object { $_ -match '\|' } | Select-Object -Last 1)
    if (-not $lastLine) {
        return (& $emptyResult "无法解析版本输出：$($res.StdOut)")
    }

    $parts = $lastLine.Trim().Split('|', 3)
    if ($parts.Count -lt 3) {
        return (& $emptyResult "版本输出格式异常：$lastLine")
    }

    $verStr = $parts[0]
    $bits = 0
    [void][int]::TryParse($parts[1], [ref]$bits)
    $resolvedExe = $parts[2]

    if ($resolvedExe -like "*\Microsoft\WindowsApps\*") {
        return (& $emptyResult "跳过 Microsoft Store 占位解释器：$resolvedExe")
    }

    $verParts = $verStr.Split('.')
    $major = 0; $minor = 0
    [void][int]::TryParse($verParts[0], [ref]$major)
    if ($verParts.Count -ge 2) { [void][int]::TryParse($verParts[1], [ref]$minor) }

    if ($major -ne 3 -or $minor -lt 9 -or $minor -gt 13) {
        return [PSCustomObject]@{
            Ok         = $false
            Version    = $verStr
            Major      = $major
            Minor      = $minor
            Bits       = $bits
            Executable = $resolvedExe
            Reason     = "版本 $verStr 不在 wxauto4 支持范围（3.9 ~ 3.13，不支持 3.14+）"
        }
    }

    if ($bits -ne 64) {
        return [PSCustomObject]@{
            Ok         = $false
            Version    = $verStr
            Major      = $major
            Minor      = $minor
            Bits       = $bits
            Executable = $resolvedExe
            Reason     = "检测到 $bits 位 Python（$verStr），请使用 64 位 Python"
        }
    }

    return [PSCustomObject]@{
        Ok         = $true
        Version    = $verStr
        Major      = $major
        Minor      = $minor
        Bits       = $bits
        Executable = $resolvedExe
        Reason     = "兼容（$verStr, 64-bit）"
    }
}

function Find-CompatiblePython {
    $incompatible = @()
    $seenExes = @{}

    # 1. py launcher（按推荐优先级 3.12 -> 3.13 -> 3.11 -> 3.10 -> 3.9）
    $pyExe = $null
    $pyCmd = Get-Command "py.exe" -ErrorAction SilentlyContinue
    if ($pyCmd) {
        $pyExe = $pyCmd.Source
    }
    elseif (Test-Path -LiteralPath (Join-Path $env:SystemRoot "py.exe")) {
        $pyExe = Join-Path $env:SystemRoot "py.exe"
    }

    if ($pyExe) {
        foreach ($v in @("3.12", "3.13", "3.11", "3.10", "3.9")) {
            $check = Test-PythonCandidate -ExePath $pyExe -ExtraArgs @("-$v")
            if ($check.Ok) {
                return [PSCustomObject]@{ Found = $check; Incompatible = $incompatible }
            }
            if ($check.Version) { $incompatible += $check }
        }
    }

    # 2. 常见安装路径
    $candidatePaths = @()
    foreach ($tag in @("312", "313", "311", "310", "39")) {
        if ($env:LocalAppData) {
            $candidatePaths += (Join-Path $env:LocalAppData "Programs\Python\Python$tag\python.exe")
        }
        $candidatePaths += "C:\Python$tag\python.exe"
        $candidatePaths += "C:\Program Files\Python$tag\python.exe"
    }

    # 3. PATH 中的 python.exe
    $pathCmds = Get-Command "python.exe" -All -ErrorAction SilentlyContinue
    foreach ($c in $pathCmds) {
        if ($c.Source) { $candidatePaths += $c.Source }
    }

    foreach ($p in $candidatePaths) {
        if (-not $p) { continue }
        $key = $p.ToLowerInvariant()
        if ($seenExes.ContainsKey($key)) { continue }
        $seenExes[$key] = $true

        $check = Test-PythonCandidate -ExePath $p
        if ($check.Ok) {
            return [PSCustomObject]@{ Found = $check; Incompatible = $incompatible }
        }
        if ($check.Version) { $incompatible += $check }
    }

    return [PSCustomObject]@{ Found = $null; Incompatible = $incompatible }
}

function Install-Python312 {
    Write-Info "准备并行安装 Python 3.12.10（不会更改你原有的默认 Python PATH）..."

    $wingetCmd = Get-Command "winget.exe" -ErrorAction SilentlyContinue
    if ($wingetCmd) {
        Write-Info "尝试方式 1：通过 winget (--source winget) 安装 Python.Python.3.12..."
        $code = Invoke-ExternalStreaming -FilePath $wingetCmd.Source -Arguments @(
            "install", "-e", "--id", "Python.Python.3.12",
            "--source", "winget",
            "--accept-source-agreements", "--accept-package-agreements"
        )
        if ($code -eq 0) {
            $probe = Find-CompatiblePython
            if ($probe.Found) {
                Write-Ok "已通过 winget 安装 Python $($probe.Found.Version) ($($probe.Found.Executable))"
                return $probe.Found
            }
        }
        Write-Warn "winget 安装未完成或未能定位到 Python 3.12（exit=$code），切换到官方安装包兜底..."
    }

    $installerPath = Join-Path $env:TEMP "python-3.12.10-amd64.exe"
    $urls = @(
        "https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe",
        "https://registry.npmmirror.com/-/binary/python/3.12.10/python-3.12.10-amd64.exe"
    )
    Write-Info "尝试方式 2：下载 Python 3.12.10 官方安装程序..."
    $downloaded = Invoke-DownloadWithFallback -Urls $urls -Destination $installerPath
    if (-not $downloaded) {
        Write-Fail "无法下载 Python 3.12.10 安装程序，请检查网络或手动安装：https://www.python.org/downloads/release/python-31210/"
        return $null
    }

    Write-Info "正在静默安装 Python 3.12.10（PrependPath=0，保留系统现有默认 Python）..."
    try {
        $proc = Start-Process -FilePath $installerPath `
            -ArgumentList "/quiet InstallAllUsers=0 PrependPath=0 Include_launcher=1 Include_pip=1 Include_test=0" `
            -Wait -PassThru
        if ($proc.ExitCode -ne 0) {
            Write-Fail "Python 3.12.10 安装程序返回非零退出码：$($proc.ExitCode)"
            return $null
        }
    }
    finally {
        Remove-Item -LiteralPath $installerPath -Force -ErrorAction SilentlyContinue
    }

    $probeAfter = Find-CompatiblePython
    if ($probeAfter.Found) {
        Write-Ok "已安装 Python $($probeAfter.Found.Version) ($($probeAfter.Found.Executable))"
        return $probeAfter.Found
    }

    Write-Fail "安装程序已完成，但仍未探测到 Python 3.12，请重开终端后重试。"
    return $null
}

# --------------------------------------------------------------------------- #
# 2. VC++ 2015-2022 x64 运行库检查与自动安装
# --------------------------------------------------------------------------- #

function Test-VcRuntimePresent {
    $sys32 = Join-Path $env:SystemRoot "System32"
    $dll1 = Join-Path $sys32 "vcruntime140.dll"
    $dll2 = Join-Path $sys32 "vcruntime140_1.dll"
    return ((Test-Path -LiteralPath $dll1) -and (Test-Path -LiteralPath $dll2))
}

function Ensure-VcRuntime {
    param([switch]$CheckOnlyMode)

    if (Test-VcRuntimePresent) {
        Write-Ok "Visual C++ 2015-2022 (x64) 运行库已就绪"
        return $true
    }

    if ($CheckOnlyMode) {
        Write-Warn "未检测到 vcruntime140.dll / vcruntime140_1.dll（PySide6 图形界面依赖 VC++ x64 运行库）"
        return $false
    }

    Write-Warn "缺失 Visual C++ 2015-2022 (x64) 运行库，开始自动安装..."
    $wingetCmd = Get-Command "winget.exe" -ErrorAction SilentlyContinue
    if ($wingetCmd) {
        $code = Invoke-ExternalStreaming -FilePath $wingetCmd.Source -Arguments @(
            "install", "-e", "--id", "Microsoft.VCRedist.2015+.x64",
            "--source", "winget",
            "--accept-source-agreements", "--accept-package-agreements", "--silent"
        )
        if ($code -eq 0 -and (Test-VcRuntimePresent)) {
            Write-Ok "已通过 winget 安装 VC++ 2015-2022 x64 运行库"
            return $true
        }
        Write-Warn "winget 安装 VC++ 运行库未成功（exit=$code），改用微软官方安装包..."
    }

    $vcExe = Join-Path $env:TEMP "vc_redist.x64.exe"
    $downloaded = Invoke-DownloadWithFallback -Urls @("https://aka.ms/vs/17/release/vc_redist.x64.exe") -Destination $vcExe
    if (-not $downloaded) {
        Write-Fail "无法下载 vc_redist.x64.exe，请手动安装：https://aka.ms/vs/17/release/vc_redist.x64.exe"
        return $false
    }

    try {
        $proc = Start-Process -FilePath $vcExe -ArgumentList "/install /quiet /norestart" -Wait -PassThru
        # 3010 表示安装成功但建议重启
        if ($proc.ExitCode -notin @(0, 3010)) {
            Write-Fail "vc_redist.x64.exe 安装失败（exit=$($proc.ExitCode)）"
            return $false
        }
    }
    finally {
        Remove-Item -LiteralPath $vcExe -Force -ErrorAction SilentlyContinue
    }

    if (Test-VcRuntimePresent) {
        Write-Ok "已安装 VC++ 2015-2022 x64 运行库"
        return $true
    }

    Write-Warn "VC++ 安装已执行，但未立即检测到 DLL，若界面启动失败请重启系统后再试。"
    return $true
}

# --------------------------------------------------------------------------- #
# 3. 虚拟环境健康检查与自愈
# --------------------------------------------------------------------------- #

function Test-VenvHealth {
    param([Parameter(Mandatory = $true)][string]$RepoRoot)

    $venvDir = Join-Path $RepoRoot ".venv"
    $venvPy = Join-Path $venvDir "Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $venvPy)) {
        return [PSCustomObject]@{ Healthy = $false; PythonExe = $venvPy; Reason = ".venv 不存在" }
    }

    $pyCheck = Test-PythonCandidate -ExePath $venvPy
    if (-not $pyCheck.Ok) {
        return [PSCustomObject]@{ Healthy = $false; PythonExe = $venvPy; Reason = "虚拟环境 Python 不兼容：$($pyCheck.Reason)" }
    }

    $prefixRes = Invoke-NativeCapture -FilePath $venvPy -Arguments @('-c', 'import sys, os; print(os.path.realpath(sys.prefix))') -TimeoutSeconds 10
    if ($prefixRes.ExitCode -ne 0 -or [string]::IsNullOrWhiteSpace($prefixRes.StdOut)) {
        return [PSCustomObject]@{ Healthy = $false; PythonExe = $venvPy; Reason = "无法读取 .venv sys.prefix" }
    }

    $actualPrefix = $prefixRes.StdOut.Trim().TrimEnd('\').ToLowerInvariant()
    $expectedPrefix = ([System.IO.Path]::GetFullPath($venvDir)).TrimEnd('\').ToLowerInvariant()
    if ($actualPrefix -ne $expectedPrefix) {
        return [PSCustomObject]@{ Healthy = $false; PythonExe = $venvPy; Reason = ".venv 路径与当前目录不匹配（可能目录曾被移动）" }
    }

    $pipRes = Invoke-NativeCapture -FilePath $venvPy -Arguments @('-m', 'pip', '--version') -TimeoutSeconds 15
    if ($pipRes.ExitCode -ne 0) {
        return [PSCustomObject]@{ Healthy = $false; PythonExe = $venvPy; Reason = ".venv 中的 pip 损坏或缺失" }
    }

    return [PSCustomObject]@{
        Healthy   = $true
        PythonExe = $venvPy
        Version   = $pyCheck.Version
        Reason    = "健康（Python $($pyCheck.Version)）"
    }
}

function Ensure-Venv {
    param(
        [Parameter(Mandatory = $true)][string]$RepoRoot,
        [Parameter(Mandatory = $true)][string]$BasePythonExe,
        [switch]$ForceRebuild,
        [switch]$CheckOnlyMode
    )

    $venvDir = Join-Path $RepoRoot ".venv"
    $venvPy = Join-Path $venvDir "Scripts\python.exe"
    $health = Test-VenvHealth -RepoRoot $RepoRoot

    if (-not $ForceRebuild -and $health.Healthy) {
        Write-Ok "复用现有虚拟环境 .venv（Python $($health.Version)）"
        return $true
    }

    if ($CheckOnlyMode) {
        Write-Warn "虚拟环境检查：$($health.Reason)"
        return $false
    }

    if (Test-Path -LiteralPath $venvDir) {
        $why = if ($ForceRebuild) { "用户指定 --rebuild" } else { $health.Reason }
        Write-Warn "清理并重建 .venv（原因：$why）..."
        Remove-Item -LiteralPath $venvDir -Recurse -Force
    }
    else {
        Write-Info "正在使用 $BasePythonExe 创建虚拟环境 .venv..."
    }

    $code = Invoke-ExternalStreaming -FilePath $BasePythonExe -Arguments @("-m", "venv", $venvDir)
    if ($code -ne 0 -or -not (Test-Path -LiteralPath $venvPy)) {
        Write-Fail "创建虚拟环境失败（exit=$code）。请确认项目路径不含特殊权限限制。"
        return $false
    }

    # 若 ensurepip 未完成，手动补救一次
    $pipCheck = Invoke-NativeCapture -FilePath $venvPy -Arguments @("-m", "pip", "--version") -TimeoutSeconds 15
    if ($pipCheck.ExitCode -ne 0) {
        Write-Info "尝试通过 ensurepip 修复虚拟环境内的 pip..."
        [void](Invoke-ExternalStreaming -FilePath $venvPy -Arguments @("-m", "ensurepip", "--upgrade"))
    }

    $healthAfter = Test-VenvHealth -RepoRoot $RepoRoot
    if (-not $healthAfter.Healthy) {
        Write-Fail "重建后的 .venv 自检未通过：$($healthAfter.Reason)"
        return $false
    }

    Write-Ok "虚拟环境创建完成（Python $($healthAfter.Version)）"
    return $true
}

# --------------------------------------------------------------------------- #
# 4. Python 依赖安装（带多源镜像自动回退）与导入校验
# --------------------------------------------------------------------------- #

function Get-VenvImportStatus {
    param([Parameter(Mandatory = $true)][string]$VenvPy)

    $code = @'
import importlib
mods = [("wxauto4", "wxauto4"), ("openai", "openai"), ("loguru", "loguru"), ("PySide6", "PySide6"), ("psutil", "psutil")]
for imp, dist in mods:
    try:
        m = importlib.import_module(imp)
        v = getattr(m, "__version__", None)
        if v is None:
            from importlib.metadata import version
            v = version(dist)
        print(f"OK|{dist}|{v}")
    except Exception as e:
        print(f"MISSING|{dist}|{e}")
'@
    $res = Invoke-NativeCapture -FilePath $VenvPy -Arguments @("-c", $code) -TimeoutSeconds 30
    $missing = @()
    $installed = @()
    foreach ($line in ($res.StdOut -split "`r?`n")) {
        if ($line -match '^OK\|([^|]+)\|(.*)$') {
            $installed += "$($Matches[1])==$($Matches[2])"
        }
        elseif ($line -match '^MISSING\|([^|]+)\|(.*)$') {
            $missing += $Matches[1]
        }
    }
    return [PSCustomObject]@{
        Ok        = ($res.ExitCode -eq 0 -and $missing.Count -eq 0 -and $installed.Count -eq 5)
        Installed = $installed
        Missing   = $missing
    }
}

function Invoke-PipWithMirrors {
    param(
        [Parameter(Mandatory = $true)][string]$VenvPy,
        [Parameter(Mandatory = $true)][string[]]$PipArgs,
        [switch]$IgnoreFailure
    )

    $mirrors = @(
        @{ Name = "PyPI 官方源"; Url = "https://pypi.org/simple" },
        @{ Name = "清华镜像源"; Url = "https://pypi.tuna.tsinghua.edu.cn/simple" },
        @{ Name = "阿里云镜像源"; Url = "https://mirrors.aliyun.com/pypi/simple/" }
    )

    foreach ($m in $mirrors) {
        Write-Info "使用 $($m.Name) ($($m.Url))..."
        $fullArgs = @("-m", "pip") + $PipArgs + @("--index-url", $m.Url, "--disable-pip-version-check")
        $code = Invoke-ExternalStreaming -FilePath $VenvPy -Arguments $fullArgs
        if ($code -eq 0) {
            return $true
        }
        Write-Warn "$($m.Name) 执行失败（exit=$code），尝试下一个镜像源..."
    }

    if ($IgnoreFailure) {
        return $false
    }
    return $false
}

function Ensure-Dependencies {
    param(
        [Parameter(Mandatory = $true)][string]$RepoRoot,
        [switch]$CheckOnlyMode
    )

    $venvPy = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    $reqFile = Join-Path $RepoRoot "requirements.txt"

    if (-not (Test-Path -LiteralPath $venvPy)) {
        Write-Fail "找不到 .venv Python，无法检查依赖"
        return $false
    }

    if ($CheckOnlyMode) {
        $status = Get-VenvImportStatus -VenvPy $venvPy
        if ($status.Ok) {
            Write-Ok "运行时依赖齐全：$($status.Installed -join ', ')"
            return $true
        }
        Write-Warn "存在缺失或损坏的依赖：$($status.Missing -join ', ')"
        return $false
    }

    Write-Info "尝试升级 pip（失败时自动跳过，不阻塞主安装）..."
    [void](Invoke-PipWithMirrors -VenvPy $venvPy -PipArgs @("install", "--upgrade", "pip") -IgnoreFailure)

    Write-Info "正在安装 requirements.txt 中的依赖..."
    $ok = Invoke-PipWithMirrors -VenvPy $venvPy -PipArgs @("install", "-r", $reqFile)
    if (-not $ok) {
        Write-Fail "所有 PyPI 镜像均安装失败，请检查网络连接或代理配置。"
        return $false
    }

    $statusAfter = Get-VenvImportStatus -VenvPy $venvPy
    if ($statusAfter.Missing -contains "psutil") {
        Write-Info "补充安装 check_env.py 所需的 psutil..."
        [void](Invoke-PipWithMirrors -VenvPy $venvPy -PipArgs @("install", "psutil"))
        $statusAfter = Get-VenvImportStatus -VenvPy $venvPy
    }

    if (-not $statusAfter.Ok) {
        Write-Fail "部分依赖导入校验仍未通过：$($statusAfter.Missing -join ', ')"
        return $false
    }

    Write-Ok "所有运行时依赖已就绪：$($statusAfter.Installed -join ', ')"
    return $true
}

# --------------------------------------------------------------------------- #
# 5. 微信桌面客户端检测（绝不覆盖已有 3.x 或 4.x）
# --------------------------------------------------------------------------- #

function Get-InstalledWeChatInfo {
    $found = New-Object 'System.Collections.Generic.List[object]'
    $seen = @{}

    $addCandidate = {
        param([string]$exePath, [string]$source, [bool]$running)
        if ([string]::IsNullOrWhiteSpace($exePath)) { return }
        if (-not (Test-Path -LiteralPath $exePath)) { return }
        $norm = $exePath.ToLowerInvariant()
        if ($seen.ContainsKey($norm)) { return }
        $seen[$norm] = $true

        $item = Get-Item -LiteralPath $exePath -ErrorAction SilentlyContinue
        $ver = $null
        $major = 0
        if ($item -and $item.VersionInfo) {
            $ver = $item.VersionInfo.FileVersion
            if (-not $ver) { $ver = $item.VersionInfo.ProductVersion }
            $major = $item.VersionInfo.FileMajorPart
        }
        $name = [System.IO.Path]::GetFileNameWithoutExtension($exePath).ToLowerInvariant()
        if ($major -eq 0 -and $name -eq "weixin") { $major = 4 }
        if ($major -eq 0 -and $name -eq "wechat") { $major = 3 }

        [void]$found.Add([PSCustomObject]@{
            Path    = $exePath
            Version = $ver
            Major   = $major
            Running = $running
            Source  = $source
        })
    }

    # 1. 运行中进程
    foreach ($procName in @("Weixin", "WeChat")) {
        $procs = Get-Process -Name $procName -ErrorAction SilentlyContinue
        foreach ($p in $procs) {
            try {
                if ($p.Path) { & $addCandidate $p.Path "运行中进程" $true }
            }
            catch {
            }
        }
    }

    # 2. 注册表常见安装路径
    $regKeys = @(
        @{ Path = "HKCU:\Software\Tencent\Weixin"; Name = "InstallPath"; Exe = "Weixin.exe" },
        @{ Path = "HKCU:\Software\Tencent\WeChat"; Name = "InstallPath"; Exe = "WeChat.exe" },
        @{ Path = "HKLM:\Software\Tencent\Weixin"; Name = "InstallPath"; Exe = "Weixin.exe" },
        @{ Path = "HKLM:\Software\WOW6432Node\Tencent\WeChat"; Name = "InstallPath"; Exe = "WeChat.exe" }
    )
    foreach ($rk in $regKeys) {
        if (Test-Path $rk.Path) {
            try {
                $val = (Get-ItemProperty -Path $rk.Path -ErrorAction SilentlyContinue).($rk.Name)
                if ($val) {
                    & $addCandidate (Join-Path $val $rk.Exe) "注册表" $false
                }
            }
            catch {
            }
        }
    }

    # 3. 常见磁盘目录
    $commonPaths = @(
        "C:\Program Files\Tencent\Weixin\Weixin.exe",
        "C:\Program Files (x86)\Tencent\Weixin\Weixin.exe",
        "C:\Program Files\Tencent\WeChat\WeChat.exe",
        "C:\Program Files (x86)\Tencent\WeChat\WeChat.exe",
        "D:\Weixin\Weixin.exe",
        "E:\Weixin\Weixin.exe",
        "D:\WeChat\WeChat.exe",
        "E:\WeChat\WeChat.exe"
    )
    foreach ($cp in $commonPaths) {
        & $addCandidate $cp "常见路径" $false
    }

    return $found
}

function Compare-VersionStrings {
    param([string]$Left, [string]$Right)
    $a = @($Left -split '\D+' | Where-Object { $_ -ne '' } | ForEach-Object { [int]$_ })
    $b = @($Right -split '\D+' | Where-Object { $_ -ne '' } | ForEach-Object { [int]$_ })
    $len = [Math]::Max($a.Count, $b.Count)
    for ($i = 0; $i -lt $len; $i++) {
        $va = if ($i -lt $a.Count) { $a[$i] } else { 0 }
        $vb = if ($i -lt $b.Count) { $b[$i] } else { 0 }
        if ($va -gt $vb) { return 1 }
        if ($va -lt $vb) { return -1 }
    }
    return 0
}

function Check-WeChatClient {
    param(
        [switch]$CheckOnlyMode,
        [switch]$NonInteractiveMode
    )

    $clients = @(Get-InstalledWeChatInfo)
    $v4 = @($clients | Where-Object { $_.Major -ge 4 })
    $v3 = @($clients | Where-Object { $_.Major -lt 4 })

    if ($v4.Count -gt 0) {
        foreach ($c in $v4) {
            $state = if ($c.Running) { "正在运行" } else { "未运行（使用前请先启动并登录）" }
            $verText = if ($c.Version) { $c.Version } else { "4.x（未知小版本）" }
            Write-Ok "检测到微信 4.x：$verText | 路径：$($c.Path) | 状态：$state"
            if ($c.Version -and (Compare-VersionStrings -Left $c.Version -Right "4.1.8.107") -gt 0) {
                Write-Warn "当前微信 $($c.Version) 高于 wxauto4 免费版官方标注上限 4.1.8.107；本工具会自动尝试无障碍热激活，不会自动降级或修改你的微信。"
            }
        }
        return
    }

    if ($v3.Count -gt 0) {
        foreach ($c in $v3) {
            Write-Warn "仅检测到微信 3.x（$($c.Version) | $($c.Path)）。本工具基于 wxauto4，仅适配微信 4.x。"
        }
        Write-Info "出于安全考虑，脚本不会覆盖你现有的微信 3.x；如需使用本工具，请前往官网升级到微信 4.x：https://pc.weixin.qq.com/"
        return
    }

    Write-Warn "本机未检测到微信桌面客户端（4.x）。"
    if ($CheckOnlyMode -or $NonInteractiveMode) {
        Write-Info "请自行从官网下载安装微信 4.x 并登录：https://pc.weixin.qq.com/"
        return
    }

    $answer = Read-Host "是否尝试通过 winget 安装微信 4.x (Tencent.WeChat.Universal)？直接回车跳过 [y/N]"
    if ($answer -match '^(y|yes)$') {
        $wingetCmd = Get-Command "winget.exe" -ErrorAction SilentlyContinue
        if ($wingetCmd) {
            Write-Info "正在安装 Tencent.WeChat.Universal（--source winget）..."
            $code = Invoke-ExternalStreaming -FilePath $wingetCmd.Source -Arguments @(
                "install", "-e", "--id", "Tencent.WeChat.Universal",
                "--source", "winget",
                "--accept-source-agreements", "--accept-package-agreements"
            )
            if ($code -eq 0) {
                Write-Ok "微信 4.x 安装命令已完成，请启动并扫码登录。"
                return
            }
            Write-Warn "winget 安装微信未成功（exit=$code）。"
        }
        else {
            Write-Warn "当前系统未找到 winget。"
        }

        Write-Info "正在为你打开微信官方下载页：https://pc.weixin.qq.com/"
        try { Start-Process "https://pc.weixin.qq.com/" } catch {}
    }
    else {
        Write-Info "已跳过微信安装。稍后可前往官网下载微信 4.x：https://pc.weixin.qq.com/"
    }
}

# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #

function Invoke-SetupMain {
    $repoRoot = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
    Set-Location -LiteralPath $repoRoot

    Write-Host "====================================================================" -ForegroundColor White
    Write-Host "  微信群聊总结助手 —— 自动环境检查与安装程序" -ForegroundColor White
    if ($CheckOnly) {
        Write-Host "  模式：仅检查（-CheckOnly），不执行安装或修改" -ForegroundColor Yellow
    }
    Write-Host "  项目目录：$repoRoot" -ForegroundColor Gray
    Write-Host "====================================================================" -ForegroundColor White

    $blockingFailures = @()

    # [1/6] Python 3.9 ~ 3.13
    Write-Step "1/6" "检查可用的 Python (3.9 ~ 3.13，推荐 3.12)"
    $pyProbe = Find-CompatiblePython
    foreach ($inc in $pyProbe.Incompatible) {
        Write-Info "已跳过不兼容解释器：$($inc.Reason)"
    }
    $selectedPython = $pyProbe.Found
    if ($selectedPython) {
        Write-Ok "已找到兼容 Python：$($selectedPython.Version) ($($selectedPython.Executable))"
    }
    else {
        if ($CheckOnly) {
            Write-Fail "未找到兼容的 Python (3.9 ~ 3.13)。wxauto4 不支持 Python 3.14+。"
            $blockingFailures += "缺少 Python 3.9~3.13"
        }
        else {
            Write-Warn "未找到兼容的 Python (3.9 ~ 3.13)，将自动并行安装 Python 3.12.10..."
            $selectedPython = Install-Python312
            if (-not $selectedPython) {
                $blockingFailures += "Python 3.12.10 自动安装失败"
            }
        }
    }

    # [2/6] VC++ 运行库
    Write-Step "2/6" "检查 Visual C++ 2015-2022 (x64) 运行库"
    $vcOk = Ensure-VcRuntime -CheckOnlyMode:$CheckOnly
    if (-not $vcOk -and -not $CheckOnly) {
        $blockingFailures += "VC++ 2015-2022 x64 运行库安装失败"
    }

    # [3/6] 虚拟环境 .venv
    Write-Step "3/6" "检查并准备虚拟环境 .venv"
    if ($selectedPython) {
        $venvOk = Ensure-Venv -RepoRoot $repoRoot -BasePythonExe $selectedPython.Executable -ForceRebuild:$ForceRebuildVenv -CheckOnlyMode:$CheckOnly
        if (-not $venvOk) {
            $blockingFailures += "虚拟环境 .venv 不可用"
        }
    }
    else {
        # CheckOnly 且系统无全局兼容 Python 时，仍检查已有 .venv 是否健康
        $existingHealth = Test-VenvHealth -RepoRoot $repoRoot
        if ($existingHealth.Healthy) {
            Write-Ok "已有虚拟环境 .venv 健康（Python $($existingHealth.Version)）"
        }
        else {
            Write-Fail "无法创建或验证 .venv（缺少基础 Python 3.9~3.13）"
        }
    }

    # [4/6] Python 依赖
    Write-Step "4/6" "检查并安装 Python 依赖（支持镜像自动回退）"
    $venvPy = Join-Path $repoRoot ".venv\Scripts\python.exe"
    if (Test-Path -LiteralPath $venvPy) {
        $depsOk = Ensure-Dependencies -RepoRoot $repoRoot -CheckOnlyMode:$CheckOnly
        if (-not $depsOk) {
            $blockingFailures += "Python 运行时依赖缺失或安装失败"
        }
    }
    else {
        Write-Fail "跳过依赖步骤：.venv 不存在"
        if (-not ($blockingFailures -contains "虚拟环境 .venv 不可用")) {
            $blockingFailures += "虚拟环境 .venv 不可用"
        }
    }

    # [5/6] 微信桌面客户端
    Write-Step "5/6" "检查微信桌面客户端"
    if ($SkipWeChatCheck) {
        Write-Info "已按参数 --skip-wechat 跳过微信客户端检测"
    }
    else {
        Check-WeChatClient -CheckOnlyMode:$CheckOnly -NonInteractiveMode:$NonInteractive
    }

    # [6/6] 运行项目自带环境自检 check_env.py
    Write-Step "6/6" "运行环境自检脚本 (check_env.py)"
    $checkEnvPy = Join-Path $repoRoot "check_env.py"
    if ((Test-Path -LiteralPath $venvPy) -and (Test-Path -LiteralPath $checkEnvPy)) {
        $checkCode = Invoke-ExternalStreaming -FilePath $venvPy -Arguments @($checkEnvPy)
        if ($checkCode -ne 0) {
            $blockingFailures += "check_env.py 报告存在阻断问题"
        }
    }
    else {
        Write-Warn "跳过 check_env.py（虚拟环境尚未就绪）"
    }

    Write-Host ""
    Write-Host "====================================================================" -ForegroundColor White
    if ($blockingFailures.Count -eq 0) {
        Write-Host "安装与检查完成！请双击 run.bat 启动图形界面。" -ForegroundColor Green
        Write-Host "====================================================================" -ForegroundColor White
        return 0
    }
    else {
        Write-Host "发现 $($blockingFailures.Count) 个阻断问题：" -ForegroundColor Red
        foreach ($f in $blockingFailures) {
            Write-Host "  - $f" -ForegroundColor Red
        }
        Write-Host "====================================================================" -ForegroundColor White
        return 1
    }
}

if (-not $FunctionsOnly) {
    $exitCode = Invoke-SetupMain
    exit $exitCode
}
