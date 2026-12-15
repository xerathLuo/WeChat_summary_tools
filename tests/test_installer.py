# -*- coding: utf-8 -*-
"""安装脚本（install.bat 与 tools/setup_env.ps1）的自动化测试。

验证：
  1. install.bat 存在、严格使用 CRLF 行尾、且正确调用 tools\\setup_env.ps1；
  2. tools\\setup_env.ps1 存在、带 UTF-8 BOM（避免 PowerShell 5.1 中文解析异常）、
     并通过 PowerShell AST 语法解析（0 错误）；
  3. Test-PythonCandidate 能准确接受 3.12、拒绝 3.14+、并安全处理不存在路径；
  4. install.bat --check-only --non-interactive --no-pause 能正常退出 0，
     并依次输出 [1/6] ~ [6/6] 阶段标题。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

try:  # pragma: no cover
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding="utf-8")
    if sys.stderr is not None:
        sys.stderr.reconfigure(encoding="utf-8")
except Exception:  # pragma: no cover
    pass

REPO_ROOT = Path(__file__).resolve().parent.parent
FAILED = []


def check(label: str, condition: bool, extra: object = "") -> None:
    mark = "  PASS  " if condition else "  FAIL  "
    tail = ("   -> " + repr(extra)) if (extra != "" and not condition) else ""
    print(mark + label + tail)
    if not condition:
        FAILED.append(label)


def _run_ps(script: str, timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            script,
        ],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def test_files_and_encodings() -> None:
    print("=== 1) 脚本文件、行尾与编码检查 ===")
    bat = REPO_ROOT / "install.bat"
    run_bat = REPO_ROOT / "run.bat"
    ps1 = REPO_ROOT / "tools" / "setup_env.ps1"

    check("install.bat 存在", bat.is_file())
    check("run.bat 存在", run_bat.is_file())
    check("tools/setup_env.ps1 存在", ps1.is_file())

    if bat.is_file():
        raw_bat = bat.read_bytes()
        bare_lf = raw_bat.replace(b"\r\n", b"").count(b"\n")
        check("install.bat 包含 CRLF", b"\r\n" in raw_bat)
        check("install.bat 无裸 LF", bare_lf == 0, bare_lf)
        bat_text = raw_bat.decode("utf-8", errors="replace")
        check("install.bat 调用 tools\\setup_env.ps1", "tools\\setup_env.ps1" in bat_text)

    if run_bat.is_file():
        raw_run = run_bat.read_bytes()
        run_bare_lf = raw_run.replace(b"\r\n", b"").count(b"\n")
        check("run.bat 包含 CRLF", b"\r\n" in raw_run)
        check("run.bat 无裸 LF", run_bare_lf == 0, run_bare_lf)
        run_text = raw_run.decode("utf-8", errors="replace")
        check("run.bat 默认使用 pythonw.exe 无黑窗启动", "pythonw.exe" in run_text)
        check("run.bat 保留 --console 排障模式", "--console" in run_text)

    if ps1.is_file():
        raw_ps1 = ps1.read_bytes()
        check("setup_env.ps1 带 UTF-8 BOM", raw_ps1.startswith(b"\xef\xbb\xbf"), raw_ps1[:3])

        ps_ast = f"""
        $tokens = $null
        $errors = $null
        [void][System.Management.Automation.Language.Parser]::ParseFile('{str(ps1)}', [ref]$tokens, [ref]$errors)
        Write-Output ("PARSE_ERRORS=" + $errors.Count)
        if ($errors.Count -gt 0) {{
            $errors | ForEach-Object {{ Write-Output $_.Message }}
            exit 1
        }}
        """
        res = _run_ps(ps_ast)
        check("setup_env.ps1 AST 解析无错误", res.returncode == 0 and "PARSE_ERRORS=0" in res.stdout, res.stdout + res.stderr)


def test_python_candidate_probe() -> None:
    print("\n=== 2) Test-PythonCandidate 解释器判定 ===")
    ps1 = REPO_ROOT / "tools" / "setup_env.ps1"
    venv_py = REPO_ROOT / ".venv" / "Scripts" / "python.exe"
    py314 = Path(r"C:\Python314\python.exe")
    missing = Path(r"C:\__no_such_python_dir__\python.exe")

    ps_script = f"""
    . '{str(ps1)}' -FunctionsOnly
    $out = @{{}}
    $out.venv = Test-PythonCandidate -ExePath '{str(venv_py)}'
    $out.missing = Test-PythonCandidate -ExePath '{str(missing)}'
    if (Test-Path -LiteralPath '{str(py314)}') {{
        $out.py314 = Test-PythonCandidate -ExePath '{str(py314)}'
    }}
    $out | ConvertTo-Json -Depth 4 -Compress
    """
    res = _run_ps(ps_script)
    check("PowerShell 探测函数执行成功", res.returncode == 0, res.stderr)
    if res.returncode != 0:
        return

    data = json.loads(res.stdout.strip().splitlines()[-1])
    check("接受 .venv Python 3.12", data["venv"]["Ok"] is True, data["venv"])
    check("安全拒绝不存在的路径", data["missing"]["Ok"] is False, data["missing"])
    if "py314" in data:
        check("拒绝不兼容的 Python 3.14", data["py314"]["Ok"] is False and str(data["py314"]["Version"]).startswith("3.14"), data["py314"])


def test_check_only_mode() -> None:
    print("\n=== 3) install.bat --check-only 端到端检查 ===")
    res = subprocess.run(
        ["cmd.exe", "/c", "install.bat --check-only --non-interactive --no-pause"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
    )
    output = (res.stdout or "") + "\n" + (res.stderr or "")
    check("install.bat --check-only 退出码为 0", res.returncode == 0, (res.returncode, output[-400:]))
    for idx in range(1, 7):
        tag = f"[{idx}/6]"
        check(f"输出包含阶段 {tag}", tag in output)


def main() -> int:
    test_files_and_encodings()
    test_python_candidate_probe()
    test_check_only_mode()

    print()
    if FAILED:
        print(f"RESULT: FAIL ({len(FAILED)} failed: {FAILED})")
        return 1
    print("RESULT: ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
