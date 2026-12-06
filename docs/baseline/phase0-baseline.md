# Phase 0 基线记录

> 生成时间：2026-12-04T21:33:04+08:00（Asia/Shanghai）  
> 生成方式：`.venv/bin/python scripts/phase0_baseline.py`（Spec 任务 1.3）  
> 本记录只描述现状；失败项不在本任务修复，统一推迟到 Requirement 6 任务修复。

## 环境

| 项 | 值 |
|---|---|
| Python（.venv） | Python 3.13.18 |
| Node | v22.23.5 |
| npm | 10.9.9 |
| git 提交 | e11c38d |

pytest 与 cdk synth 在屏蔽 AWS 凭证的环境中运行（移除 `AWS_*` 变量，`AWS_SHARED_CREDENTIALS_FILE`/`AWS_CONFIG_FILE` 指向 `/dev/null`，`AWS_EC2_METADATA_DISABLED=true`），未设置默认区域；基线检查不访问任何真实 AWS 账户。

## 汇总

| 检查 | 结果 | 退出码 | 通过 | 失败 | 错误 | 跳过 |
|---|---|---|---|---|---|---|
| pytest | 失败 | 2 | 0 | 0 | 3 | 0 |
| npm run lint | 通过 | 0 | — | — | — | — |
| npm run build | 通过 | 0 | — | — | — | — |
| cdk synth | 通过 | 0 | — | — | — | — |

lint、build、cdk synth 没有用例计数；“失败”列为提取到的诊断行数。

## 准备步骤

- `npm ci --no-audit --no-fund`（目录 `frontend`）：成功，退出码 0，日志 `/tmp/mdr-baseline/npm-ci.log`

## 明细

### pytest

- 命令：`/local/home/liujibj/workplace/smb-mdr-clean/.venv/bin/python -m pytest -rfE --junitxml=/tmp/mdr-baseline/pytest.xml`（目录 `.`）
- 时间：2026-12-04T21:32:47+08:00 → 2026-12-04T21:32:48+08:00
- 退出码：2
- 日志：`/tmp/mdr-baseline/pytest.log`
- 结果：失败，以下各项推迟到 Requirement 6 任务修复

  - [error] `tests/test_api_handler.py` — botocore.exceptions.NoRegionError: You must specify a region. — 推迟到 Requirement 6 任务修复
  - [error] `tests/test_compliance.py` — botocore.exceptions.NoRegionError: You must specify a region. — 推迟到 Requirement 6 任务修复
  - [error] `tests/test_orchestrator.py` — botocore.exceptions.NoRegionError: You must specify a region. — 推迟到 Requirement 6 任务修复

<details><summary>日志尾部</summary>

```text
    endpoint_config = self._compute_endpoint_config(
.venv/lib/python3.13/site-packages/botocore/args.py:459: in _compute_endpoint_config
    return self._resolve_endpoint(**resolve_endpoint_kwargs)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
.venv/lib/python3.13/site-packages/botocore/args.py:577: in _resolve_endpoint
    return endpoint_bridge.resolve(
.venv/lib/python3.13/site-packages/botocore/client.py:681: in resolve
    resolved = self.endpoint_resolver.construct_endpoint(
.venv/lib/python3.13/site-packages/botocore/regions.py:237: in construct_endpoint
    result = self._endpoint_for_partition(
.venv/lib/python3.13/site-packages/botocore/regions.py:285: in _endpoint_for_partition
    raise NoRegionError()
E   botocore.exceptions.NoRegionError: You must specify a region.
--------------- generated xml file: /tmp/mdr-baseline/pytest.xml ---------------
=========================== short test summary info ============================
ERROR tests/test_api_handler.py - botocore.exceptions.NoRegionError: You must...
ERROR tests/test_compliance.py - botocore.exceptions.NoRegionError: You must ...
ERROR tests/test_orchestrator.py - botocore.exceptions.NoRegionError: You mus...
!!!!!!!!!!!!!!!!!!! Interrupted: 3 errors during collection !!!!!!!!!!!!!!!!!!!!
============================== 3 errors in 0.50s ===============================
```

</details>

### npm run lint

- 命令：`npm run lint`（目录 `frontend`）
- 时间：2026-12-04T21:32:55+08:00 → 2026-12-04T21:32:55+08:00
- 退出码：0
- 日志：`/tmp/mdr-baseline/npm-run-lint.log`
- 结果：通过

### npm run build

- 命令：`npm run build`（目录 `frontend`）
- 时间：2026-12-04T21:32:55+08:00 → 2026-12-04T21:32:59+08:00
- 退出码：0
- 日志：`/tmp/mdr-baseline/npm-run-build.log`
- 结果：通过

### cdk synth

- 命令：`npx --yes aws-cdk@2 synth -q`（目录 `.`）
- 时间：2026-12-04T21:32:59+08:00 → 2026-12-04T21:33:04+08:00
- 退出码：0
- 日志：`/tmp/mdr-baseline/cdk-synth.log`
- 结果：通过

## 已知差异（登记，不在 Phase 0 基线中修复）

- **C14**：`TEST_PHASE1_CHECK.md` 使用 Windows 路径 `d:\code_repos\smb-MDR` 与 PowerShell 命令，与当前仓库不一致；文档更新不阻塞代码任务
- **C5**：`cleanup.py` 的 `STACKS_TO_DELETE` 含已废弃的 `mdr-response`、`mdr-detection`，缺 `mdr-asr-orchestrator`；Phase 1 统一为 `CLEANUP_STACKS`
- **C10**：Orchestrator 与 Compliance Lambda 多项服务 `resources=["*"]`，API Lambda 可 AssumeRole 任意账户的 `MDR-CrossAccount-Role`；Phase 0 不修改 IAM
