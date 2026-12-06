#!/usr/bin/env python3
"""Phase 0 baseline (task 1.3): run existing checks and record results.

Runs four checks in a fixed order and never stops on failure:
    pytest -> npm run lint -> npm run build -> cdk synth

Each check's exit code and log tail are captured; failures are listed item by item
and marked as deferred to Requirement 6. This script does not modify business code
or tests.

Safety: pytest and cdk synth run with AWS credentials hidden (AWS_* variables removed,
shared credentials/config files pointed at /dev/null, EC2 metadata disabled) so no
check can reach a real AWS account. No default region is set, so region-dependent
import problems show up as they would on a clean machine.

Usage:
    .venv/bin/python scripts/phase0_baseline.py --output docs/baseline/phase0-baseline.md
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import shlex
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
TZ = ZoneInfo("Asia/Shanghai")
DEFERRED = "推迟到 Requirement 6 任务修复"
MAX_ITEMS = 50
TAIL_LINES = 20

KNOWN_DIFFERENCES = [
    ("C14", "`TEST_PHASE1_CHECK.md` 使用 Windows 路径 `d:\\code_repos\\smb-MDR` 与 PowerShell 命令，与当前仓库不一致；文档更新不阻塞代码任务"),
    ("C5", "`cleanup.py` 的 `STACKS_TO_DELETE` 含已废弃的 `mdr-response`、`mdr-detection`，缺 `mdr-asr-orchestrator`；Phase 1 统一为 `CLEANUP_STACKS`"),
    ("C10", "Orchestrator 与 Compliance Lambda 多项服务 `resources=[\"*\"]`，API Lambda 可 AssumeRole 任意账户的 `MDR-CrossAccount-Role`；Phase 0 不修改 IAM"),
]


@dataclass
class CheckResult:
    name: str
    command: str
    cwd: str
    exit_code: int | None = None
    log_file: str = ""
    tail: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    items: list[str] = field(default_factory=list)
    note: str = ""
    started: str = ""
    finished: str = ""

    @property
    def passed(self) -> bool:
        return self.exit_code == 0


def now() -> str:
    return dt.datetime.now(TZ).isoformat(timespec="seconds")


def scrubbed_env(venv_bin: Path | None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AWS_")}
    env.update(
        AWS_SHARED_CREDENTIALS_FILE="/dev/null",
        AWS_CONFIG_FILE="/dev/null",
        AWS_EC2_METADATA_DISABLED="true",
    )
    for k in ("CDK_DEFAULT_ACCOUNT", "CDK_DEFAULT_REGION"):
        env.pop(k, None)
    if venv_bin is not None:
        env["PATH"] = f"{venv_bin}{os.pathsep}{env.get('PATH', '')}"
        env["VIRTUAL_ENV"] = str(venv_bin.parent)
    return env


def run(name: str, cmd: list[str], cwd: Path, log_dir: Path, env: dict[str, str]) -> CheckResult:
    log_file = log_dir / f"{re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')}.log"
    res = CheckResult(name=name, command=shlex.join(cmd), cwd=str(cwd.relative_to(ROOT) or "."), log_file=str(log_file))
    res.started = now()
    try:
        with open(log_file, "w", encoding="utf-8") as fh:
            proc = subprocess.run(cmd, cwd=cwd, env=env, stdout=fh, stderr=subprocess.STDOUT, text=True)
        res.exit_code = proc.returncode
    except FileNotFoundError as exc:
        res.exit_code = 127
        log_file.write_text(f"command not found: {exc}\n", encoding="utf-8")
    res.finished = now()
    lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
    res.tail = lines[-TAIL_LINES:]
    return res


def parse_junit(xml_path: Path, res: CheckResult) -> None:
    if not xml_path.exists():
        res.note = "未生成 JUnit 结果文件（pytest 可能在收集前退出）"
        return
    root = ET.parse(xml_path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    totals = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    for s in suites:
        for k in totals:
            totals[k] += int(s.get(k, 0))
    totals["passed"] = totals["tests"] - totals["failures"] - totals["errors"] - totals["skipped"]
    res.counts = totals
    for case in root.iter("testcase"):
        for kind in ("failure", "error"):
            node = case.find(kind)
            if node is None:
                continue
            cls, name = case.get("classname", ""), case.get("name", "")
            if cls:
                node_id = f"{cls.replace('.', '/')}.py::{name}"
            else:  # collection error: name is the dotted module path
                node_id = f"{name.replace('.', '/')}.py"
            etype = node.get("type") or kind
            # Prefer pytest's "E   <ExcType>: <msg>" line from the traceback over the generic message.
            e_lines = [l[1:].strip() for l in (node.text or "").splitlines() if re.match(r"^E\s+\S", l)]
            reason = e_lines[-1] if e_lines else (node.get("message") or "").strip().splitlines()[0:1]
            reason = (reason if isinstance(reason, str) else (reason[0] if reason else ""))[:200]
            res.items.append(f"[{kind}] `{node_id}` — {reason or etype}")


LINT_PATTERNS = [
    re.compile(r"^\s*[×✖x!⚠]\s+\S"),                 # oxlint diagnostics
    re.compile(r"^\s*[╭┌]─\[[^\]]+\]"),             # oxlint location
    re.compile(r"\berror\s+TS\d+"),                 # tsc
    re.compile(r"^\s*(error|Error)\b[:\s]"),        # generic / vite
    re.compile(r"^\s*npm (ERR!|error)"),            # npm
    re.compile(r"Traceback|Exception|Error:"),      # python / cdk
]


def extract_items(res: CheckResult) -> None:
    text = Path(res.log_file).read_text(encoding="utf-8", errors="replace").splitlines()
    seen: list[str] = []
    for line in text:
        if any(p.search(line) for p in LINT_PATTERNS):
            line = line.rstrip()
            if line and line not in seen:
                seen.append(line)
        if len(seen) >= MAX_ITEMS:
            break
    res.items = [f"`{l.strip()[:240]}`" for l in seen]
    if not res.items and not res.passed:
        res.items = ["未匹配到结构化错误行，见日志尾部"]


def tool_version(cmd: list[str]) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        return (out.stdout or out.stderr).strip().splitlines()[0]
    except Exception as exc:  # noqa: BLE001 - informational only
        return f"不可用（{type(exc).__name__}）"


def render(results: list[CheckResult], prep: list[CheckResult], env_info: dict[str, str]) -> str:
    out: list[str] = []
    out.append("# Phase 0 基线记录\n")
    out.append(f"> 生成时间：{now()}（Asia/Shanghai）  ")
    out.append("> 生成方式：`.venv/bin/python scripts/phase0_baseline.py`（Spec 任务 1.3）  ")
    out.append("> 本记录只描述现状；失败项不在本任务修复，统一" + DEFERRED + "。\n")

    out.append("## 环境\n")
    out.append("| 项 | 值 |\n|---|---|")
    for k, v in env_info.items():
        out.append(f"| {k} | {v} |")
    out.append("")
    out.append("pytest 与 cdk synth 在屏蔽 AWS 凭证的环境中运行（移除 `AWS_*` 变量，`AWS_SHARED_CREDENTIALS_FILE`/`AWS_CONFIG_FILE` 指向 `/dev/null`，`AWS_EC2_METADATA_DISABLED=true`），未设置默认区域；基线检查不访问任何真实 AWS 账户。\n")

    out.append("## 汇总\n")
    out.append("| 检查 | 结果 | 退出码 | 通过 | 失败 | 错误 | 跳过 |\n|---|---|---|---|---|---|---|")
    for r in results:
        c = r.counts
        def g(k: str) -> str:
            return str(c[k]) if k in c else "—"
        if not c:
            p, f, e = ("—", "—", "—")
            f = "—" if r.passed else str(len([i for i in r.items if not i.startswith("未匹配")]) or "≥1")
            out.append(f"| {r.name} | {'通过' if r.passed else '失败'} | {r.exit_code} | {p} | {f} | {e} | — |")
        else:
            out.append(f"| {r.name} | {'通过' if r.passed else '失败'} | {r.exit_code} | {g('passed')} | {g('failures')} | {g('errors')} | {g('skipped')} |")
    out.append("")
    out.append("lint、build、cdk synth 没有用例计数；“失败”列为提取到的诊断行数。\n")

    if prep:
        out.append("## 准备步骤\n")
        for r in prep:
            out.append(f"- `{r.command}`（目录 `{r.cwd}`）：{'成功' if r.passed else '失败'}，退出码 {r.exit_code}，日志 `{r.log_file}`")
        out.append("")

    out.append("## 明细\n")
    for r in results:
        out.append(f"### {r.name}\n")
        out.append(f"- 命令：`{r.command}`（目录 `{r.cwd}`）")
        out.append(f"- 时间：{r.started} → {r.finished}")
        out.append(f"- 退出码：{r.exit_code}")
        out.append(f"- 日志：`{r.log_file}`")
        if r.note:
            out.append(f"- 说明：{r.note}")
        if r.passed:
            out.append("- 结果：通过\n")
            continue
        out.append(f"- 结果：失败，以下各项{DEFERRED}\n")
        for i in r.items[:MAX_ITEMS]:
            out.append(f"  - {i} — {DEFERRED}")
        if len(r.items) > MAX_ITEMS:
            out.append(f"  - ……其余 {len(r.items) - MAX_ITEMS} 项见日志")
        out.append("\n<details><summary>日志尾部</summary>\n\n```text")
        out.extend(r.tail)
        out.append("```\n\n</details>\n")

    out.append("## 已知差异（登记，不在 Phase 0 基线中修复）\n")
    for cid, text in KNOWN_DIFFERENCES:
        out.append(f"- **{cid}**：{text}")
    out.append("")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--output", default="docs/baseline/phase0-baseline.md")
    ap.add_argument("--log-dir", default="/tmp/mdr-baseline")
    ap.add_argument("--pytest-args", default="", help="extra pytest arguments, e.g. a test path")
    ap.add_argument("--skip-npm-ci", action="store_true")
    ap.add_argument("--npm-ci-cmd", default="npm ci --no-audit --no-fund")
    ap.add_argument("--lint-cmd", default="npm run lint")
    ap.add_argument("--build-cmd", default="npm run build")
    ap.add_argument("--synth-cmd", default="npx --yes aws-cdk@2 synth -q")
    args = ap.parse_args(argv)

    log_dir = Path(args.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    venv_bin = ROOT / ".venv" / "bin"
    venv_bin = venv_bin if venv_bin.exists() else None
    py = str(venv_bin / "python") if venv_bin else sys.executable
    safe_env = scrubbed_env(venv_bin)
    node_env = dict(os.environ)

    results: list[CheckResult] = []
    prep: list[CheckResult] = []

    # 1. pytest
    junit = log_dir / "pytest.xml"
    pytest_cmd = [py, "-m", "pytest", "-rfE", f"--junitxml={junit}", *shlex.split(args.pytest_args)]
    if junit.exists():
        junit.unlink()
    r = run("pytest", pytest_cmd, ROOT, log_dir, safe_env)
    parse_junit(junit, r)
    results.append(r)

    # 2-3. frontend lint / build (npm ci first)
    if not args.skip_npm_ci:
        prep.append(run("npm ci", shlex.split(args.npm_ci_cmd), FRONTEND, log_dir, node_env))
    for name, cmd in (("npm run lint", args.lint_cmd), ("npm run build", args.build_cmd)):
        r = run(name, shlex.split(cmd), FRONTEND, log_dir, node_env)
        if not r.passed:
            extract_items(r)
        results.append(r)

    # 4. cdk synth
    r = run("cdk synth", shlex.split(args.synth_cmd), ROOT, log_dir, safe_env)
    if not r.passed:
        extract_items(r)
    results.append(r)

    env_info = {
        "Python（.venv）": tool_version([py, "--version"]),
        "Node": tool_version(["node", "--version"]) if shutil.which("node") else "未安装",
        "npm": tool_version(["npm", "--version"]) if shutil.which("npm") else "未安装",
        "git 提交": tool_version(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"]),
    }

    out_path = Path(args.output)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render(results, prep, env_info), encoding="utf-8")

    for r in results:
        print(f"{r.name:15s} {'PASS' if r.passed else 'FAIL'} exit={r.exit_code} log={r.log_file}")
    print(f"baseline written to {out_path}")
    return 0  # baseline never fails the caller; results are in the record


if __name__ == "__main__":
    sys.exit(main())
