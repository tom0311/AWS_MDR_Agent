# Implementation Plan: MDR AgentCore 改造

## Overview

实现语言为 Python（后端、Lambda、CDK、Agent）与 TypeScript（React 前端），与现有代码一致。

- **Phase 0（任务 1–12，详细）**：每个子任务都是小而可独立验证的步骤，列出要创建/修改的文件和验证命令。必须严格按顺序执行：上一个任务的验证命令通过后才开始下一个任务。Phase 0 只改本地代码：不调用模型，不创建 AgentCore 资源，不执行 `cdk deploy`，不修改真实 AWS 账户；AWS 行为一律用 moto 或 stub 模拟。`cdk synth` 只在不需要写入任何 AWS 账户时运行（当前 `infra/app.py` 未设置 `env`，属于与账户无关的合成）。
- **Phase 1–6（任务 13–25，大纲）**：只列任务标题、验收标准和需求引用，Phase 0 完成后再细化为可执行步骤。其中任何 `cdk deploy`、`agentcore deploy`、模型调用或测试账户操作，执行前都必须先取得用户确认。

通用约定：

- 所有 Python 命令使用 `.venv/bin/python`；单个任务的验证只运行该任务列出的测试文件。原有 `tests/test_*.py` 在导入时创建 boto3 客户端，任务 9 修复前允许失败，不阻塞前面的任务。
- 属性测试使用 Hypothesis，`@settings(max_examples=100)`（moto 相关加 `deadline=None`），文件头注释 `# Feature: mdr-agentcore-migration, Property {N}: {标题}`，统一放在 `tests/property/`。
- 本机没有全局 `cdk` CLI，`cdk synth` 统一使用 `npx --yes aws-cdk@2 synth -q`（只从 npm 下载 CLI，不访问 AWS 账户）。若 synth 过程出现需要凭证的上下文查找（lookup）或任何账户写入，立即停止并询问用户。
- **确认未获批准时的处理（Req 7.5）**：需要用户确认的操作，若用户拒绝或未响应，当前任务标记为“已终止（未获确认）”并结束；不改用 LOCAL_MODE 模拟、`--dry-run`、其他账户或其他替代命令完成同一目标，也不把该任务记为完成。依赖该任务结果的后续任务同样停止，并报告依赖未满足。

## Tasks

### Phase 0：工程基线与共享核心（详细）

- [x] 1. 版本控制、开发环境与基线记录
  - [x] 1.1 修正 `.gitignore` 并初始化 git，提交当前状态快照
    - 现有 `.gitignore` 含 `*.txt`，会把 `requirements.txt` 与后续的 `requirements-dev.txt` 排除在版本控制之外；在快照前追加 `!requirements*.txt`，并补充根目录 `node_modules/`（已有 `.venv/`、`.mdr-state.json`、`cdk.out/`、`.env`、`frontend/node_modules/`）
    - `git init` → `git status` 人工确认无 `.env`、`.mdr-state.json`、凭证文件 → 按文件/目录名 `git add` 当前全部受控文件 → `git commit -m "chore: snapshot before AgentCore migration"`
    - 修改文件：`.gitignore`
    - 验证命令：
      - `git log --oneline -1`（存在快照提交）
      - `git status --porcelain`（输出为空）
      - `git check-ignore -q .venv/ .mdr-state.json cdk.out/ node_modules/ .env && echo OK`
      - `git ls-files requirements.txt`（输出 `requirements.txt`）
    - _Requirements: 1.1, 1.3_

  - [x] 1.2 创建 `.venv` 与固定版本的 `requirements-dev.txt`
    - `python3 -m venv .venv`；安装 pytest、hypothesis、moto[dynamodb,sts,cloudformation,ec2,logs,iam,sns,s3,guardduty,securityhub]、boto3、botocore、fastapi、uvicorn、httpx，以及 `requirements.txt` 中的 aws-cdk-lib、constructs、aws-cdk.aws-lambda-python-alpha
    - 用 `.venv/bin/pip freeze` 结果把上述直接依赖写成 `==` 固定版本
    - 创建文件：`requirements-dev.txt`
    - 验证命令：
      - `.venv/bin/pip install -r requirements-dev.txt`
      - `.venv/bin/python -m pytest --version && .venv/bin/python -c "import moto, hypothesis, fastapi, uvicorn, httpx, aws_cdk"`
    - _Requirements: 1.2_

  - [x] 1.3 编写基线脚本，运行现有检查并写入基线记录（失败不中断）
    - `scripts/phase0_baseline.py`：按固定顺序 `pytest` → `npm run lint` → `npm run build` → `cdk synth` 执行四项检查（前端先 `npm ci`；synth 用 `npx --yes aws-cdk@2 synth -q`），每项单独捕获退出码与日志尾部（日志写 `/tmp/mdr-baseline/*.log`），任一项失败都继续执行后续项
    - `pytest` 使用 `-rfE --junitxml=/tmp/mdr-baseline/pytest.xml`，从 JUnit 结果逐条列出每个失败与错误用例（节点 ID、异常类型、一行原因）；lint/build/synth 的失败同样逐项列出（规则或错误位置）
    - 基线记录写入四项的通过/失败/错误数、失败明细、命令与时间（`Asia/Shanghai` ISO 8601）；每个失败项标注“推迟到 Requirement 6 任务修复”；本任务不修改业务代码或测试来消除失败
    - 登记已知差异：C14（`TEST_PHASE1_CHECK.md` 使用 Windows 路径）、C5（`cleanup.py` 堆栈清单过时）、C10（IAM 过宽，Phase 0 不改）
    - 脚本支持 `--pytest-args` 与 `--output` 参数，供 1.4 用必然失败的用例验证
    - 创建文件：`scripts/phase0_baseline.py`、`docs/baseline/phase0-baseline.md`
    - 验证命令：`.venv/bin/python scripts/phase0_baseline.py --output docs/baseline/phase0-baseline.md; grep -E "pytest|lint|build|cdk synth" docs/baseline/phase0-baseline.md`（四项结果都在，即使部分失败）
    - _Requirements: 1.4, 1.5, 1.6, 1.7, 1.8_

  - [x]* 1.4 编写工程基线冒烟与示例测试
    - 断言 `.gitignore` 覆盖 5 个必需条目、`requirements-dev.txt` 每个依赖行为 `==` 且包含必需包、`docs/baseline/phase0-baseline.md` 含四项结果
    - 示例：在 `tmp_path` 构造一个必然失败的 pytest 用例，以 `--pytest-args` 指向它运行基线脚本（lint/build/synth 用 stub 命令替换），断言输出记录逐条列出该失败项并标注“推迟到 Requirement 6”，且其余三项仍有结果
    - 创建文件：`tests/smoke/__init__.py`、`tests/smoke/test_phase0_env.py`
    - 验证命令：`.venv/bin/python -m pytest tests/smoke/test_phase0_env.py -q`
    - _Requirements: 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8_

- [x] 2. `mdr_core` 基础模块
  - [x] 2.1 建立 `mdr_core` 包骨架、可编辑安装与测试隔离
    - 创建空子包：`mdr_core/{aws,repositories,contract,http,services,orchestration,local_mode}/__init__.py`
    - `pyproject.toml` 增加 `[build-system]`、`[project]`（name `mdr-core`，requires-python `>=3.11`）与 `[tool.setuptools.packages.find] include=["mdr_core*"]`，保留现有 `[tool.pytest.ini_options]`
    - `tests/conftest.py`：会话开始时删除 `AWS_DEFAULT_REGION`、`AWS_REGION`、`AWS_PROFILE` 与凭证变量，设置 `AWS_CONFIG_FILE=/dev/null`、`AWS_SHARED_CREDENTIALS_FILE=/dev/null`；提供 `state_file`（`MDR_STATE_FILE` 指向 `tmp_path`）、`fake_clock`（单调递增）、`moto_aws`（局部设置 `us-east-1` 与假凭证）fixture
    - 创建/修改文件：`mdr_core/__init__.py` 及子包 `__init__.py`、`pyproject.toml`、`tests/conftest.py`、`tests/unit/__init__.py`、`tests/contract/__init__.py`、`tests/property/__init__.py`
    - 验证命令：`.venv/bin/pip install -e . && .venv/bin/python -c "import mdr_core; print(mdr_core.__file__)"`
    - _Requirements: 2.1, 6.2_

  - [x] 2.2 实现凭证脱敏 `redaction.py`
    - `SENSITIVE_KEYS`（大小写不敏感）、`SENSITIVE_PATTERNS`（AKIA/ASIA AccessKeyId、JWT、键值形式 secret/token）、递归幂等 `redact()`、`RedactingLogFilter`（`logging.Filter`，同时处理 `msg`、`args` 与 `extra` 字段）
    - 创建文件：`mdr_core/redaction.py`、`tests/unit/test_redaction.py`
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_redaction.py -q`
    - _Requirements: 13.1, 13.2_

  - [x]* 2.3 编写凭证脱敏属性测试
    - **Property 12: 凭证脱敏**
    - **Validates: Requirements 13.1, 13.2**
    - 创建文件：`tests/property/test_prop_redaction.py`
    - 验证命令：`.venv/bin/python -m pytest tests/property/test_prop_redaction.py -q`

  - [x] 2.4 实现错误码、错误分类与 Error_Envelope `errors.py`
    - `ErrorCode` 枚举（VALIDATION_FAILED、UNAUTHENTICATED、UNAUTHORIZED、NOT_FOUND、CONFLICT、OPERATION_DISABLED、AWS_CALL_FAILED、TARGET_ACCOUNT_ACCESS_FAILED、INTERNAL_ERROR）及 HTTP 状态映射；`MdrError` 异常族，含 `ConfigError`、`RepositoryUnavailableError`
    - `CallOrigin`（`operation` 如 `sts:AssumeRole`、`target_account: bool`）、`TARGET_ACCESS_DENIED_CODES`、纯函数 `classify_client_error(err, *, origin)`：`sts:AssumeRole` 的任何失败 → TARGET_ACCOUNT_ACCESS_FAILED；`target_account=True` 且错误码在集合内 → TARGET_ACCOUNT_ACCESS_FAILED；其他（含平台自身资源的权限错误）→ AWS_CALL_FAILED
    - `to_error_envelope(exc, request_id)`：`code`、`message`、`requestId`、兼容字段 `error`（等于 `message`）、白名单 `details`（`awsErrorCode`、`phase`、`field`、`stackName`、`component`）；`ClientError` 经 `classify_client_error` 映射（`CallOrigin` 从异常上附带的属性读取，缺失时按平台调用处理），只取 `Error.Code`；`RepositoryUnavailableError` 由 `ClientError` 引起时为 AWS_CALL_FAILED（502），配置缺失为 INTERNAL_ERROR（500）；其他异常 → INTERNAL_ERROR；原文经 `redact()` 后只写日志
    - 创建文件：`mdr_core/errors.py`、`tests/unit/test_errors.py`
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_errors.py -q`
    - _Requirements: 3.8, 5.4, 5.5, 5.8, 13.1_

  - [x]* 2.5 编写 Error_Envelope 属性测试（函数级）
    - **Property 9: Error_Envelope 不泄漏**（本任务只覆盖 `to_error_envelope`；任务 4.5 扩展到 `dispatch`）
    - **Validates: Requirements 5.4, 5.5, 13.1**
    - 创建文件：`tests/property/test_prop_error_envelope.py`
    - 验证命令：`.venv/bin/python -m pytest tests/property/test_prop_error_envelope.py -q`

  - [x]* 2.6 编写目标账户访问失败分类属性测试
    - **Property 25: 目标账户访问失败的错误分类**（错误码取 `TARGET_ACCESS_DENIED_CODES` 与 `st.text()` 的并集；来源从三类 `CallOrigin` 中抽样）
    - **Validates: Requirements 5.8**
    - 创建文件：`tests/property/test_prop_classify_client_error.py`
    - 验证命令：`.venv/bin/python -m pytest tests/property/test_prop_classify_client_error.py -q`

  - [x] 2.7 实现配置与状态后端选择 `config.py`
    - `Settings.from_env()`：`LOCAL_MODE`（缺省 true）、`STATE_BACKEND`、`STATE_TABLE_NAME`、`MDR_STATE_FILE`、`MDR_DEV_HOST`（缺省 `127.0.0.1`）、`MDR_DEV_PORT`（缺省 3001）、`MDR_ALLOWED_ORIGINS`（缺省 `http://localhost:5173`，含 `*` 时抛 `ConfigError`）、`ALLOWED_ORIGINS`（Lambda）、`MDR_ENABLE_DESTRUCTIVE_API`、`TEMPLATES_BUCKET`；纯函数 `select_backend(env)` 按设计第 3 节规则（Lambda 中未显式指定后端且非 LOCAL_MODE 时抛 `ConfigError`，绝不隐式选择本地）
    - 创建文件：`mdr_core/config.py`、`tests/unit/test_backend_selection.py`
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_backend_selection.py -q`
    - _Requirements: 3.4, 3.7, 4.3, 7.3, 7.4_

  - [x]* 2.8 编写状态后端选择属性测试
    - **Property 4: 状态后端选择规则**
    - **Validates: Requirements 3.4, 3.7, 4.3**
    - 创建文件：`tests/property/test_prop_backend_selection.py`
    - 验证命令：`.venv/bin/python -m pytest tests/property/test_prop_backend_selection.py -q`

  - [x] 2.9 实现请求上下文与 AWS Client Factory
    - `context.py`：`RequestContext`（`requestId`、`sessionId`、`actorId`、`deploymentId`、`approvalId`、`executionArn`、`region`）
    - `aws/client_factory.py`：`CredentialProvider` 协议、`DefaultCredentialProvider`（默认凭证链，保持现状）、`AwsClientFactory.client(service, region=, target_account=)`（调用时才 `import boto3` 并创建会话；通过 botocore `before-call` 事件记录 `service:operation`，`ClientError` 抛出时附带 `CallOrigin`）、`ForbiddenClientFactory`（任何调用抛 `AssertionError`）；模块导入时不创建任何 boto3 客户端
    - 创建文件：`mdr_core/context.py`、`mdr_core/aws/client_factory.py`、`tests/unit/test_client_factory.py`（含 stub 客户端抛 `ClientError` 后 `CallOrigin` 正确附带的用例）
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_client_factory.py -q`
    - _Requirements: 2.7, 2.8, 5.8_

  - [x] 2.10 实现无条件脱敏日志配置与工具出口函数
    - `mdr_core/logging.py::configure()`：把 `RedactingLogFilter` 挂到根 logger 的每个 handler（无 handler 时先添加 StreamHandler），重复调用幂等，没有任何关闭脱敏的配置项或环境变量
    - `mdr_core/redaction.py::finalize_tool_result(result) = redact(result)`，供 Phase 1 工具 Lambda 出口统一使用
    - 示例测试：设置任意环境变量组合后调用 `configure()`，记录含凭证的日志，捕获输出不含凭证；`finalize_tool_result` 输出不含凭证
    - 创建/修改文件：`mdr_core/logging.py`、`mdr_core/redaction.py`、`tests/unit/test_logging_redaction.py`
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_logging_redaction.py -q`
    - _Requirements: 13.1, 13.4_

  - [x]* 2.11 编写日志与工具返回值无条件脱敏属性测试
    - **Property 26: 日志与工具返回值无条件不含凭证**
    - **Validates: Requirements 13.4**
    - 创建文件：`tests/property/test_prop_unconditional_redaction.py`
    - 验证命令：`.venv/bin/python -m pytest tests/property/test_prop_unconditional_redaction.py -q`

- [x] 3. Repository 状态存储
  - [x] 3.1 定义 Repository 接口与数据模型
    - `DeploymentRecord`、`CleanupJob`、`Repository` 抽象类（设计第 3 节全部方法）、`Clock` 协议与 `SystemClock`；在 docstring 中写明 `update_phase` 不存在即创建、`update_status` 不存在即忽略、空 `deploymentId` 为空操作、`get_latest_deployment` 排序规则、`_` 前缀键过滤
    - 创建文件：`mdr_core/repositories/base.py`、`tests/unit/test_repository_base.py`（断言抽象方法集合）
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_repository_base.py -q`
    - _Requirements: 3.1, 3.5_

  - [x] 3.2 实现 Local_Repository
    - 顶层 `{deploymentId: record}` 格式；清理任务写在 `"_jobs"."cleanup"`；实例级 `threading.Lock`；临时文件 + `os.replace` 原子写；损坏 JSON 返回空状态；旧记录缺 `createdAt` 时按文件顺序补虚拟序号
    - 创建文件：`mdr_core/repositories/local_json.py`、`tests/unit/test_local_repository.py`
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_local_repository.py -q`
    - _Requirements: 3.1, 3.2, 3.5_

  - [x] 3.3 实现 DynamoDB_Repository
    - 表 `STATE_TABLE_NAME`（分区键 `deploymentId`）；清理任务键 `_job#cleanup` + `recordType=CLEANUP_JOB`；`update_phase` 两段式条件更新（修复 `phases` 缺失时失败）；`update_status` 条件失败视为空操作；分页 Scan 求最新；`Decimal` 边界转换；表资源通过注入的 `AwsClientFactory` 获取
    - 初始化失败（缺 `STATE_TABLE_NAME`、表不存在、首次访问报错）与运行时访问失败（`ClientError`、`EndpointConnectionError`，`ConditionalCheckFailedException` 除外）一律抛 `RepositoryUnavailableError`，保留原 `ClientError` 作为 `__cause__`；不重试本地文件、不写内存缓存
    - 创建文件：`mdr_core/repositories/dynamodb.py`、`tests/unit/test_dynamodb_repository.py`（moto；含表不存在、stub 抛 `ClientError` 的失败用例）
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_dynamodb_repository.py -q`
    - _Requirements: 3.1, 3.3, 3.5, 3.8_

  - [x] 3.4 编写 Repository 契约测试（两实现共用）
    - `pytest.mark.parametrize` 两个 fixture：Local_Repository（tmp 文件）与 DynamoDB_Repository（moto，每用例新建表），覆盖 create/put/get/get_latest/update_phase/update_status/list_phase_statuses/cleanup 读写/clear 与空 ID 语义
    - 创建文件：`tests/contract/test_repository_contract.py`
    - 验证命令：`.venv/bin/python -m pytest tests/contract/test_repository_contract.py -q`
    - _Requirements: 3.6_

  - [x]* 3.5 编写 Repository 写读往返属性测试
    - **Property 1: Repository 写读往返**
    - **Validates: Requirements 3.1, 3.5**
    - 创建文件：`tests/property/test_prop_repository_roundtrip.py`
    - 验证命令：`.venv/bin/python -m pytest tests/property/test_prop_repository_roundtrip.py -q`

  - [x]* 3.6 编写两实现行为等价属性测试
    - **Property 2: Local_Repository 与 DynamoDB_Repository 行为等价**（`RuleBasedStateMachine`，假时钟）
    - **Validates: Requirements 3.1, 3.3, 3.6**
    - 创建文件：`tests/property/test_prop_repository_equivalence.py`
    - 验证命令：`.venv/bin/python -m pytest tests/property/test_prop_repository_equivalence.py -q`

  - [x] 3.7 冻结旧 `local_store` 并改为兼容薄封装
    - 把当前 `local_store.py` 原样复制到测试夹具（只增加读取 `MDR_STATE_FILE` 的能力），作为兼容性对照
    - 根目录 `local_store.py` 改为委托 Local_Repository 的薄封装，保留原函数签名，模块 docstring 标注废弃
    - 创建/修改文件：`tests/fixtures/__init__.py`、`tests/fixtures/legacy_local_store.py`、`local_store.py`、`tests/contract/test_local_store_compat.py`
    - 验证命令：`.venv/bin/python -m pytest tests/contract/test_local_store_compat.py -q`
    - _Requirements: 3.2_

  - [x]* 3.8 编写 local_store 文件格式兼容属性测试
    - **Property 3: 兼容 local_store 文件格式**（以 `tests/fixtures/legacy_local_store.py` 为旧实现）
    - **Validates: Requirements 3.2**
    - 创建文件：`tests/property/test_prop_local_store_compat.py`
    - 验证命令：`.venv/bin/python -m pytest tests/property/test_prop_local_store_compat.py -q`

  - [x] 3.9 实现 `get_repository()` 后端装配（Lambda 强制 DynamoDB）
    - 根据 `select_backend` 返回 Local_Repository 或 DynamoDB_Repository；`local_json` 在函数内按需导入，Lambda 配置（`AWS_LAMBDA_FUNCTION_NAME` 存在、`STATE_BACKEND=dynamodb`、`LOCAL_MODE=false`）下只构造 DynamoDB_Repository，不导入 `local_json`、不读取 `MDR_STATE_FILE`；Lambda 中缺配置时抛 `ConfigError`
    - 测试：Lambda 配置下 `sys.modules` 中不出现 `mdr_core.repositories.local_json`；DynamoDB 构造失败时抛 `RepositoryUnavailableError`，`tmp_path` 状态文件不存在
    - 修改/创建文件：`mdr_core/repositories/__init__.py`、`tests/unit/test_get_repository.py`
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_get_repository.py -q`
    - _Requirements: 3.4, 3.7, 3.8_

- [x] 4. API 契约、校验与路由
  - [x] 4.1 实现 JSON Schema 子集校验器
    - 支持 `type`、`required`、`properties`、`additionalProperties`、`enum`、`pattern`、`minLength`、`maxLength`、`format: email`、`items`、`maxItems`；返回首个失败字段路径；只用标准库
    - 创建文件：`mdr_core/contract/validation.py`、`tests/unit/test_validation.py`
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_validation.py -q`
    - _Requirements: 5.1, 5.6_

  - [x] 4.2 定义 API_CONTRACT
    - 先用 `grep` 梳理 `frontend/src/services/api.ts` 与 `frontend/src/pages/Phase*Page.tsx` 实际发送的路径、方法和请求体字段，再按设计第 6 节路由表定义 `Route` 与全部请求/响应 Schema（`additionalProperties: False`，不得误拒前端现有请求）；静态路径排在参数路径前
    - 契约测试：解析 `api.ts` 中的路径集合，断言与 `API_CONTRACT`（去掉 `/api` 前缀）一致；用从页面代码整理出的真实请求体样例断言校验通过
    - 创建文件：`mdr_core/contract/api_contract.py`、`tests/contract/test_api_contract.py`
    - 验证命令：`.venv/bin/python -m pytest tests/contract/test_api_contract.py -q`
    - _Requirements: 5.1_

  - [x] 4.3 实现 `http.router.dispatch`
    - `HttpRequest`/`HttpResponse` 数据类；`dispatch(req, *, handlers, runtime)`：路由匹配（未知路径/方法 → NOT_FOUND）→ JSON 解析与 Schema 校验（失败 → 400 VALIDATION_FAILED，不调用 handler）→ 调用 `handlers[route.operation]` → 统一用 `to_error_envelope` 处理异常；`cors_headers(origin, allowed)` 按允许列表回显 Origin；`handlers` 由调用方注入（任务 7.7 提供实际注册表）
    - 创建文件：`mdr_core/http/router.py`、`tests/unit/test_router.py`
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_router.py -q`
    - _Requirements: 5.4, 5.6_

  - [x]* 4.4 编写“校验先于 AWS 调用”属性测试
    - **Property 10: 校验先于 AWS 调用**（Phase 0 范围：API_CONTRACT 路由；patch `boto3.client`/`boto3.resource` 并断言未调用）
    - **Validates: Requirements 5.6, 8.2, 8.3, 8.4**
    - 创建文件：`tests/property/test_prop_validation_before_aws.py`
    - 验证命令：`.venv/bin/python -m pytest tests/property/test_prop_validation_before_aws.py -q`

  - [x]* 4.5 扩展 Error_Envelope 属性测试到 `dispatch`
    - **Property 9: Error_Envelope 不泄漏**（handler 抛出嵌入随机凭证与堆栈文本的任意异常，断言响应体）
    - **Validates: Requirements 5.4, 5.5, 13.1**
    - 修改文件：`tests/property/test_prop_error_envelope.py`
    - 验证命令：`.venv/bin/python -m pytest tests/property/test_prop_error_envelope.py -q`

- [x] 5. Checkpoint - 基础模块测试全部通过
  - 验证命令：`.venv/bin/python -m pytest tests/unit tests/contract tests/property -q`
  - Ensure all tests pass, ask the user if questions arise.

- [x] 6. 本地模拟器与部署服务
  - [x] 6.1 采集当前 Dev_Server LOCAL_MODE 响应快照
    - 在改写 `dev_server.py` 之前，用 FastAPI `TestClient`（`LOCAL_MODE=true`）调用现有全部 `/api/*` 端点，记录状态码和响应体到 JSON 快照（去掉时间戳、随机 ID 等不稳定字段），作为 6.2 与 9.3 的行为基准
    - 创建文件：`tests/fixtures/capture_local_snapshots.py`、`tests/fixtures/local_mode_snapshots.json`
    - 验证命令：`LOCAL_MODE=true .venv/bin/python tests/fixtures/capture_local_snapshots.py && .venv/bin/python -c "import json; d=json.load(open('tests/fixtures/local_mode_snapshots.json')); print(len(d))"`
    - _Requirements: 2.8, 6.5_

  - [x] 6.2 迁移 LOCAL_MODE 模拟器
    - 把 `dev_server.py` 中 `local_*` 模拟结果迁移为 `simulator` 函数，状态读写改用注入的 Repository；测试与 6.1 快照逐项比对
    - 创建文件：`mdr_core/local_mode/simulator.py`、`tests/unit/test_simulator.py`
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_simulator.py -q`
    - _Requirements: 2.8_

  - [x] 6.3 实现认证初始化与连接验证服务
    - `initialize_auth`（生成 `externalId`、创建部署记录）、`verify_connection`（返回只含 `connected`、`roleArn`、`expiration`，不含 `Credentials`；Phase 0 使用 `DefaultCredentialProvider` 保持现状）；LOCAL_MODE 委托 simulator
    - STS AssumeRole 失败映射 TARGET_ACCOUNT_ACCESS_FAILED；用 AssumeRole 返回的临时凭证创建的客户端标记 `target_account=True`，其权限/凭证类错误同样映射 TARGET_ACCOUNT_ACCESS_FAILED
    - 创建文件：`mdr_core/services/auth.py`、`tests/unit/test_auth.py`（moto sts；含 AssumeRole `AccessDenied` → 403 TARGET_ACCOUNT_ACCESS_FAILED 用例）
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_auth.py -q`
    - _Requirements: 2.1, 5.8, 13.1_

  - [x] 6.4 实现堆栈决策与模板来源
    - 纯函数 `decide_stack_action`、`build_cfn_params`（仅 P1/P3）、`ASR_STACK_NAME`、`ASR_TEMPLATE_URL`、`TemplateSource`（`LocalFileTemplateSource` / `S3TemplateSource`）、CFN 等待与失败原因（经 redact）提取
    - 创建文件：`mdr_core/orchestration/__init__.py`、`mdr_core/orchestration/stack_ops.py`、`tests/unit/test_deploy_stack_decision.py`
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_deploy_stack_decision.py -q`
    - _Requirements: 2.5, 14.3_

  - [x]* 6.5 编写堆栈决策属性测试（决策表部分）
    - **Property 6: 堆栈决策与 ASR 固定参数**（本任务覆盖 `decide_stack_action`；ASR 参数部分见 6.11）
    - **Validates: Requirements 2.5**
    - 创建文件：`tests/property/test_prop_stack_decision.py`
    - 验证命令：`.venv/bin/python -m pytest tests/property/test_prop_stack_decision.py -q`

  - [x] 6.6 实现 P1/P3 部署与 VPC Flow Logs 后置配置
    - `deploy_phase` 处理 P1/P3（CFN，复用 `decide_stack_action`；`_IN_PROGRESS` 统一为 `wait`，以测试锁定这一行为收敛）；P1 在 `skip` 或 `create` 成功后调用 `ensure_vpc_flow_logs`；失败时先 `update_phase(..., "failed")` 再抛 `MdrError`
    - 创建文件：`mdr_core/services/deploy.py`、`tests/unit/test_deploy_p1_p3.py`、`tests/unit/test_vpc_flow_logs.py`（moto ec2/logs/iam/cloudformation）
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_deploy_p1_p3.py tests/unit/test_vpc_flow_logs.py -q`
    - _Requirements: 2.1, 2.6, 14.3_

  - [x]* 6.7 编写 VPC Flow Logs 只补缺属性测试
    - **Property 7: VPC Flow Logs 只补缺**
    - **Validates: Requirements 2.6**
    - 创建文件：`tests/property/test_prop_vpc_flow_logs.py`
    - 验证命令：`.venv/bin/python -m pytest tests/property/test_prop_vpc_flow_logs.py -q`

  - [x] 6.8 实现 P2 幂等直接 API 部署
    - `deploy_p2_direct` 按设计 P2 决策表处理 GuardDuty、Security Hub、标准差集；返回 `components[]`（`created`/`updated`/`skipped`/`failed`）与兼容的 `results` 字符串列表；部分失败时整体 `failed`，`details.component` 标明组件；结果文本不含异常原文
    - 已启用服务的结果：GuardDuty 已有 detector 时不调用 `create_detector`，只调用 `update_detector`，结果 `updated`，`results` 写“已存在，已更新配置”；Security Hub 已启用时不调用 `enable_security_hub`，结果 `skipped`，`results` 写“已存在，已跳过”；存在未订阅标准差集时 `standards` 组件记为 `updated`
    - 修改/创建文件：`mdr_core/services/deploy.py`、`tests/unit/test_deploy_p2.py`（手写 stub GuardDuty/SecurityHub 客户端；覆盖三种已启用组合的示例）
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_deploy_p2.py -q`
    - _Requirements: 2.1, 2.4, 2.10_

  - [x]* 6.9 编写 P2 幂等属性测试
    - **Property 5: P2 部署幂等**（含首次执行时已启用服务的 `updated`/`skipped` 结果）
    - **Validates: Requirements 2.4, 2.10**
    - 创建文件：`tests/property/test_prop_p2_idempotent.py`
    - 验证命令：`.venv/bin/python -m pytest tests/property/test_prop_p2_idempotent.py -q`

  - [x] 6.10 实现 P4 官方 ASR 部署
    - `deploy_p4_official_asr`：堆栈名固定 `mdr-asr-orchestrator`，`TemplateURL` 固定为 solutions-reference ASR 模板，参数与 `_cloud_deploy_p4_official_asr` 一致；服务函数为同步函数，后台线程由入口层创建；状态写 Repository
    - 修改/创建文件：`mdr_core/services/deploy.py`、`tests/unit/test_deploy_p4.py`（stub CFN 客户端）
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_deploy_p4.py -q`
    - _Requirements: 2.1, 2.5_

  - [x]* 6.11 扩展堆栈决策属性测试（ASR 固定参数部分）
    - **Property 6: 堆栈决策与 ASR 固定参数**（对任意 P4 请求断言 `StackName` 与 `TemplateURL` 恒定）
    - **Validates: Requirements 2.5**
    - 修改文件：`tests/property/test_prop_stack_decision.py`
    - 验证命令：`.venv/bin/python -m pytest tests/property/test_prop_stack_decision.py -q`

- [x] 7. 其他业务服务与操作注册表
  - [x] 7.1 实现可选加固服务
    - `deploy_optional_item`：`s3_public_block`、`ebs_encryption`、`password_policy`、`access_analyzer`，行为与 `_cloud_deploy_optional_item` 一致
    - 创建文件：`mdr_core/services/optional.py`、`tests/unit/test_optional.py`（moto）
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_optional.py -q`
    - _Requirements: 2.1_

  - [x] 7.2 实现 P1–P3 状态检查服务
    - `check_p1/p2/p3`，行为与 `cloud_check_p1/p2/p3`、`local_check_p1` 一致
    - 创建文件：`mdr_core/services/checks.py`、`tests/unit/test_checks.py`（moto/stub）
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_checks.py -q`
    - _Requirements: 2.1, 6.3_

  - [x] 7.3 实现部署状态查询服务
    - `get_status`、`get_status_all`，只通过 Repository 读取
    - 创建文件：`mdr_core/services/status.py`、`tests/unit/test_status.py`
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_status.py -q`
    - _Requirements: 2.1_

  - [x] 7.4 实现 SNS 订阅与测试通知服务
    - `subscribe_email`、`send_test_notification`，行为与 `sns_subscribe`、`sns_test` 一致
    - 创建文件：`mdr_core/services/sns.py`、`tests/unit/test_sns.py`（moto sns）
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_sns.py -q`
    - _Requirements: 2.1, 6.3_

  - [x] 7.5 实现清理服务（状态进 Repository）
    - `cleanup_preflight`、`start_cleanup`（已在进行 → CONFLICT 409）、`cleanup_status`、`retry_cleanup`，S3 清空/删除与 ASR 日志组清理；任务状态只通过 `get_cleanup_job`/`put_cleanup_job` 读写，替代 `_cleanup_state`；`MDR_ENABLE_DESTRUCTIVE_API=false` 时 `start_cleanup`/`retry_cleanup` 抛 OPERATION_DISABLED；结果中的错误改为 `errorCode` + 安全描述；堆栈清单沿用 `dev_server.py` 当前清单（C5 的统一放在 Phase 1）
    - 创建文件：`mdr_core/services/cleanup.py`、`tests/unit/test_cleanup.py`（moto cloudformation/s3/logs）
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_cleanup.py -q`
    - _Requirements: 2.1, 3.5, 6.3_

  - [x] 7.6 实现合规、Finding、修复历史与报告服务
    - `get_compliance_scores`、`run_health_checks`、`list_findings`、`get_remediation_history`、`generate_report`，来源为 `lambdas/compliance/handler.py` 与 `dev_server.findings`、`remediation_history`
    - 创建文件：`mdr_core/services/compliance.py`、`mdr_core/services/reports.py`、`tests/unit/test_compliance_service.py`、`tests/unit/test_reports.py`（moto/stub）
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_compliance_service.py tests/unit/test_reports.py -q`
    - _Requirements: 2.1, 6.3_

  - [x] 7.7 实现操作注册表与运行时装配
    - `OPERATIONS: dict[str, Callable]` 把每个 `Route.operation` 映射到 service 函数；`build_runtime(settings)` 返回 Repository、ClientFactory（LOCAL_MODE 下为 `ForbiddenClientFactory`）、TemplateSource；`get_runtime()` 带模块级缓存与测试注入点，只缓存成功构造的 Repository，构造失败不缓存，下次调用重新尝试 DynamoDB
    - 测试：`API_CONTRACT` 每个 operation 都已注册，注册表没有多余项；首次构造失败、第二次成功时 `get_runtime()` 返回新构造的实例
    - 修改/创建文件：`mdr_core/services/__init__.py`、`mdr_core/runtime.py`、`tests/unit/test_operations_registry.py`
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_operations_registry.py -q`
    - _Requirements: 2.1, 2.2, 2.3, 3.8_

  - [x]* 7.8 编写 LOCAL_MODE 不访问 AWS 属性测试
    - **Property 8: LOCAL_MODE 不访问 AWS**（遍历 API_CONTRACT 路由与合法请求体，经 `dispatch` + `OPERATIONS`）
    - **Validates: Requirements 2.8**
    - 创建文件：`tests/property/test_prop_local_mode_no_aws.py`
    - 验证命令：`.venv/bin/python -m pytest tests/property/test_prop_local_mode_no_aws.py -q`

  - [x]* 7.9 编写 Lambda 中 DynamoDB 失败不回退本地属性测试
    - **Property 24: Lambda 中 DynamoDB 失败不回退本地**（stub DynamoDB 按生成的错误类型抛出；`monkeypatch` 设置 Lambda 环境变量；经 `dispatch` + `get_runtime()` 处理；断言响应为 Error_Envelope、`MDR_STATE_FILE` 路径不存在、`LocalJsonRepository.__init__` 未被调用）
    - **Validates: Requirements 3.8**
    - 创建文件：`tests/property/test_prop_no_local_fallback.py`
    - 验证命令：`.venv/bin/python -m pytest tests/property/test_prop_no_local_fallback.py -q`

- [x] 8. Checkpoint - 业务服务测试全部通过
  - 验证命令：`.venv/bin/python -m pytest tests/unit tests/contract tests/property -q`
  - Ensure all tests pass, ask the user if questions arise.

- [x] 9. 入口层改造（Dev_Server 与三个 Lambda）
  - [x] 9.1 改写 `dev_server.py` 为协议适配层
    - 启动时先调用 `mdr_core.logging.configure()`；路由只由 `API_CONTRACT` 生成（`/api` 前缀）；`make_endpoint` 转换 FastAPI 请求 → `HttpRequest` → `dispatch` → `JSONResponse`；CORS 使用 `settings.allowed_origins`，方法 `GET/POST/OPTIONS`，头 `Content-Type/Authorization`；`uvicorn.run(host=settings.dev_host, port=settings.dev_port)`，非回环地址打印警告；P4 与清理后台线程改为调用 `mdr_core.services`；删除 `_local_state`、`_cleanup_state` 及已迁移的业务函数；Dev_Server 本地默认开启 `MDR_ENABLE_DESTRUCTIVE_API`；云端模式下面向目标账户的客户端标记 `target_account=True`
    - 修改/创建文件：`dev_server.py`、`tests/unit/test_dev_server_config.py`（未设置 `MDR_DEV_HOST` 时为 `127.0.0.1`；`MDR_ALLOWED_ORIGINS=*` 启动失败；路由集合等于 API_CONTRACT；根 logger 的 handler 已挂 `RedactingLogFilter`）
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_dev_server_config.py -q`
    - _Requirements: 2.2, 3.5, 5.3, 5.8, 7.3, 7.4, 13.4_

  - [x]* 9.2 编写 Dev_Server CORS 属性测试
    - **Property 11: Dev_Server CORS 来源限定**
    - **Validates: Requirements 7.4**
    - 创建文件：`tests/property/test_prop_dev_server_cors.py`
    - 验证命令：`.venv/bin/python -m pytest tests/property/test_prop_dev_server_cors.py -q`

  - [x] 9.3 编写 LOCAL_MODE 向导冒烟测试
    - `TestClient` 依次调用 `/api/auth`、`/api/verify`、`/api/deploy/p1`–`/api/deploy/p4`、`/api/status/all`、`/api/check/p1`–`/api/check/p3`，断言状态码与前端依赖字段，并与 `tests/fixtures/local_mode_snapshots.json` 比对；状态文件指向 `tmp_path`
    - 创建文件：`tests/smoke/test_dev_server_local_mode.py`
    - 验证命令：`.venv/bin/python -m pytest tests/smoke/test_dev_server_local_mode.py -q`
    - _Requirements: 6.5, 14.1_

  - [x] 9.4 改写 API_Lambda handler 与测试
    - 模块级调用 `mdr_core.logging.configure()`；`lambda_handler` 把 API Gateway 代理事件转为 `HttpRequest`，调用 `dispatch(handlers=OPERATIONS, runtime=get_runtime())`；删除 `sys.path.insert`、`import local_store` 与模块级 boto3 客户端；响应 CORS 头按 `ALLOWED_ORIGINS` 回显
    - 改写测试：移除 `patch("lambdas.api.handler.dynamodb")`，通过 `get_runtime` 注入 Local_Repository（tmp 文件）与 stub ClientFactory；增加生产配置（`MDR_ENABLE_DESTRUCTIVE_API=false`）下 `/cleanup`、`/cleanup/retry` 返回 OPERATION_DISABLED 的用例；增加 Lambda 配置下 stub DynamoDB 抛 `ClientError` 时返回 502 AWS_CALL_FAILED 且 `tmp_path` 状态文件未创建的用例
    - 修改文件：`lambdas/api/handler.py`、`tests/test_api_handler.py`
    - 验证命令：`.venv/bin/python -m pytest tests/test_api_handler.py -q`
    - _Requirements: 2.3, 3.7, 3.8, 4.2, 5.4, 6.1, 13.4_

  - [x] 9.5 改写 Compliance_Lambda 为双入口
    - 模块级调用 `mdr_core.logging.configure()`；事件含 `httpMethod` 时走 `dispatch`（修复代理事件缺 `action` 抛 `ValueError`）；含 `action` 时保留 action 分派并调用 `mdr_core.services.compliance`；删除模块级 boto3 客户端；状态读取经 `get_runtime()`，与 API_Lambda 一样强制 DynamoDB 且不回退本地
    - 修改文件：`lambdas/compliance/handler.py`、`tests/test_compliance.py`（代理事件与 action 事件各有用例）
    - 验证命令：`.venv/bin/python -m pytest tests/test_compliance.py -q`
    - _Requirements: 2.3, 3.7, 4.5, 5.2, 6.1, 13.4_

  - [x] 9.6 改写 Orchestrator_Lambda
    - 模块级调用 `mdr_core.logging.configure()`；状态读写改用 Repository；`PHASE_STACKS` 删除 P2、P4（`mdr-detection`、`mdr-response`）；`deploy` 动作遇到 `p2` 直接调用 `deploy_p2_direct` 并返回 `COMPLETE`，遇到 `p4` 调用 `deploy_p4_official_asr`；`MdrError` 转为 `{"status": "FAILED", "errorCode": ...}`；删除模块级 boto3 客户端
    - 修改文件：`lambdas/orchestrator/handler.py`、`tests/test_orchestrator.py`（moto dynamodb/cloudformation + stub）
    - 验证命令：`.venv/bin/python -m pytest tests/test_orchestrator.py -q`
    - _Requirements: 2.3, 2.4, 2.5, 2.9, 3.7, 13.4, 14.3_

  - [x] 9.7 标记废弃模板并锁定部署路径
    - 在 `templates/phase2-detection.yaml`、`templates/phase4-response.yaml` 顶部加废弃注释（不删除文件）
    - 测试：`lambdas/`、`mdr_core/`、`infra/`、`dev_server.py` 中不出现 `phase2-detection.yaml`、`phase4-response.yaml`、`mdr-response`、`mdr-detection`；`lambdas/api/handler.py` 不含 `sys.path.insert` 与 `import local_store`
    - 修改/创建文件：`templates/phase2-detection.yaml`、`templates/phase4-response.yaml`、`tests/unit/test_deprecated_paths.py`
    - 验证命令：`.venv/bin/python -m pytest tests/unit/test_deprecated_paths.py -q`
    - _Requirements: 2.9, 4.2_

  - [x] 9.8 编写无 AWS 环境导入冒烟测试
    - 子进程（清空 AWS 环境变量）导入 `mdr_core` 全部模块、三个 handler 模块与 `dev_server`，断言退出码 0 且输出无 `NoRegionError`
    - 创建文件：`tests/smoke/test_import_without_aws.py`
    - 验证命令：`.venv/bin/python -m pytest tests/smoke/test_import_without_aws.py -q && env -u AWS_REGION -u AWS_DEFAULT_REGION .venv/bin/python -m pytest -q`
    - _Requirements: 2.7, 6.2_

- [x] 10. CDK 打包与路由
  - [x] 10.1 修改 Bootstrap_Stack 的 Lambda 资产、handler 与环境变量
    - 新增 `_lambda_code()`：以项目根为源、GLOB 白名单只包含 `mdr_core/**` 与 `lambdas/**`，排除 `__pycache__`、`*.pyc`、`tests`；三个 Lambda 的 handler 改为 `lambdas.api.handler.lambda_handler`、`lambdas.orchestrator.handler.lambda_handler`、`lambdas.compliance.handler.lambda_handler`
    - 新增 `_common_state_env()` 返回 `LOCAL_MODE=false`、`STATE_BACKEND=dynamodb`、`STATE_TABLE_NAME=self.state_table.table_name`；`state_table` 显式 `table_name="MDR-DeploymentState"`；API、Orchestrator、Compliance 三个 Lambda（Compliance 原本没有这些变量）都合并该字典，再加各自专有变量（`ALLOWED_ORIGINS`、`MDR_ENABLE_DESTRUCTIVE_API=false`、`TEMPLATES_BUCKET` 等）
    - Step Functions 对 p2 跳过 `CheckStatus`；不修改任何现有 IAM 语句（C10），Compliance Lambda 不新增表权限，缺失权限按 Req 3.8 返回 AWS_CALL_FAILED
    - 若 GLOB 取反排除不符合预期，改用备选方案：`infra/app.py` 在 synth 前把 `mdr_core/`、`lambdas/` 复制到 `build/lambda_asset/` 再 `from_asset`
    - 修改文件：`infra/stacks/bootstrap_stack.py`（备选方案时还有 `infra/app.py`）
    - 验证命令：`source .venv/bin/activate && npx --yes aws-cdk@2 synth -q > /tmp/cdk-synth.log 2>&1; tail -n 20 /tmp/cdk-synth.log`
    - _Requirements: 4.1, 4.3, 4.5_

  - [x] 10.2 由 API_CONTRACT 生成 API Gateway 路由
    - 循环 `API_CONTRACT`，`_ensure_resource` 按路径分段创建资源，按 `route.target` 选择 API/Compliance 集成，`auth == "cognito"` 时挂 Cognito authorizer（`/auth` 保持现状，见 C11）；删除手写路由
    - 修改文件：`infra/stacks/bootstrap_stack.py`
    - 验证命令：`source .venv/bin/activate && npx --yes aws-cdk@2 synth -q > /tmp/cdk-synth.log 2>&1; tail -n 20 /tmp/cdk-synth.log`
    - _Requirements: 5.2_

  - [x] 10.3 编写 Lambda 资产与配置测试
    - 用 `aws_cdk.App(outdir=tmp_path)` + `assertions.Template.from_stack` 合成；解析 `*.assets.json` 找到 Lambda 资产目录，断言包含 `mdr_core/__init__.py`、`lambdas/api/handler.py`，不包含 `.mdr-state.json`、`frontend/`、`node_modules/`、`.env`、`tests/`
    - 断言三个 Lambda（含 Compliance）的 handler 正确，且都设置 `LOCAL_MODE=false`、`STATE_BACKEND=dynamodb`、`STATE_TABLE_NAME`，三者的 `STATE_TABLE_NAME` 解析到同一张 `MDR-DeploymentState` 表；API Lambda 设置 `MDR_ENABLE_DESTRUCTIVE_API=false`
    - 创建文件：`tests/infra/__init__.py`、`tests/infra/test_lambda_asset.py`
    - 验证命令：`.venv/bin/python -m pytest tests/infra/test_lambda_asset.py -q`
    - _Requirements: 4.1, 4.3, 4.4, 4.5_

  - [x] 10.4 编写路由集合一致性契约测试
    - 断言三者相等：Dev_Server `app.routes`（去 `/api` 前缀，排除 FastAPI 自带文档路由）、CDK 合成模板中 `AWS::ApiGateway::Method` 的（方法, 路径）集合（排除 OPTIONS）、`API_CONTRACT`
    - 创建文件：`tests/contract/test_api_route_sets.py`
    - 验证命令：`.venv/bin/python -m pytest tests/contract/test_api_route_sets.py -q`
    - _Requirements: 5.2, 5.3, 5.7_

- [x] 11. 密钥扫描
  - [x] 11.1 接入 detect-secrets 并编写扫描测试
    - `requirements-dev.txt` 增加固定版本 `detect-secrets`；生成 `.secrets.baseline`（逐条确认基线中没有真实密钥）；测试对 `git ls-files` 结果运行扫描并断言无新增命中
    - 修改/创建文件：`requirements-dev.txt`、`.secrets.baseline`、`tests/smoke/test_secret_scan.py`
    - 验证命令：`.venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m pytest tests/smoke/test_secret_scan.py -q`
    - _Requirements: 13.3_

- [x] 12. Checkpoint - Phase 0 完成门禁
  - 验证命令（全部通过才算 Phase 0 完成）：
    - `.venv/bin/python -m pytest -q`
    - `cd frontend && npm run lint && npm run build`
    - `source .venv/bin/activate && npx --yes aws-cdk@2 synth -q > /tmp/cdk-synth.log 2>&1; tail -n 20 /tmp/cdk-synth.log`
  - 确认未执行 `cdk deploy`、`agentcore deploy`、模型调用或任何真实账户写入；Phase 0 中若有任务因确认未获批准而终止，在此列出并说明 Phase 0 未完成
  - _Requirements: 6.4, 7.1, 7.2, 7.5_
  - Ensure all tests pass, ask the user if questions arise.

### Phase 1：确定性工具层（详细，Phase 0 完成后细化）

Phase 1 只改本地代码与 CDK 代码，验证只用本地测试与 `cdk synth`；不部署、不创建 AgentCore 资源、不调用模型。细化时确定的约束（详见 design §10.1）：

- 工具 Lambda 的入参是工具参数本身（`event`），工具名来自 `context.client_context.custom["bedrockAgentCoreToolName"]`（格式 `<Target>___<Tool>`）。用户身份只有在 Target 的 `metadataConfiguration` 放行 `Authorization` 头时才会传入，且必须由 Lambda 自行验证 JWT。Phase 1 只定义 `IdentityResolver` 接口，默认实现**失败即拒绝**；Cognito JWT 验证在 Phase 2 实现。
- CHANGE / DESTRUCTIVE 工具的审批校验由 `ApprovalVerifier` 接口完成。Phase 1 默认实现 `DenyAllApprovalVerifier`，所有 CHANGE / DESTRUCTIVE 调用都返回 UNAUTHORIZED，直到 Phase 4 接入 Approval_Service。与 Shadow 发布阶段一致。
- 部署范围（Req 9.9）在单账户 MVP 中为：`deploymentId` 中的账户必须等于工具 Lambda 所在账户（CDK 注入 `MDR_TOOL_ACCOUNT_ID`）；按用户的可管理集合在多账户迭代时实现。
- 审计记录在 Phase 1 写为结构化 JSON 日志（logger `mdr.audit`，CloudWatch Logs），不新建表、不新增 IAM；`MDR-AgentAudit` 表随 Phase 4 审批表一起建立。
- `idempotencyKey` 在 Phase 1 只是 Schema 必填字段；幂等存储随 Phase 4 实现（CHANGE / DESTRUCTIVE 在此之前不会执行）。

- [x] 13. 工具层
  - [x] 13.1 建立工具目录与严格 Schema
    - `tools/catalog.py`：`ToolSpec(name, risk, target, input_schema, output_schema, handler, requires_approval_stages)`，注册 design §10 的全部工具（READ 11 个、CHANGE 6 个、DESTRUCTIVE 4 个）；`target` 与 `risk` 一一对应（`mdr-read-tools` / `mdr-change-tools` / `mdr-destructive-tools`）
    - `tools/schemas/<tool>.json`：输入与输出 Schema，全部 `additionalProperties: false`，只用 `mdr_core.contract.validation` 支持的关键字（加载时 `check_schema`）；CHANGE / DESTRUCTIVE 输入强制 `deploymentId`、`idempotencyKey`（UUID 格式）、`approvalId`，DESTRUCTIVE 另强制 `confirmApprovalId`；可复用 `api_contract` 中的字段定义（`DEPLOYMENT_ID`、`REGION` 等）
    - 创建文件：`tools/__init__.py`、`tools/catalog.py`、`tools/schemas/*.json`、`tests/tools/__init__.py`、`tests/tools/test_catalog.py`
    - 验证命令：`.venv/bin/python -m pytest tests/tools/test_catalog.py -q`（断言工具集合、风险分组、Target 映射、Schema 必填字段、无 service/action/ARN/URL/脚本类字段）
    - _Requirements: 8.1, 8.2, 8.4, 8.10_
  - [x] 13.2 实现语义允许列表校验
    - `tools/validation.py::check_semantics(spec, args, settings)`：`deploymentId` 账户等于 `MDR_TOOL_ACCOUNT_ID`（不一致 → UNAUTHORIZED）；参数中的 `accountId`（如有）等于 `deploymentId` 绑定账户；`region` 与 `deploymentId` 区域一致且在 `ALLOWED_REGIONS`（缺省为空即拒绝，避免误放行）；`stackName` 在 `MDR_STACKS`；`email` 格式；任何字符串参数不得含 `arn:`、`://`、shell 元字符（只在 Schema 未覆盖的自由文本字段上检查）
    - 创建文件：`tools/validation.py`、`tests/tools/test_semantic_validation.py`
    - 验证命令：`.venv/bin/python -m pytest tests/tools/test_semantic_validation.py -q`
    - _Requirements: 8.3, 9.9_
  - [x]* 13.3 扩展“校验先于 AWS 调用”属性测试到工具层
    - **Property 10: 校验先于 AWS 调用**（对每个工具从其 Schema 派生非法输入；patch `boto3` 断言未调用）
    - **Validates: Requirements 5.6, 8.2, 8.3, 8.4**
    - 创建文件：`tests/property/test_prop_tool_validation.py`
  - [x] 13.4 实现工具执行管线、审批门与审计
    - `tools/runtime.py::invoke_tool(name, args, *, ctx, rt, identity, approvals)`：查找 ToolSpec → Schema 校验 → 语义校验 → CHANGE / DESTRUCTIVE 调用 `approvals.verify(...)`（默认 `DenyAllApprovalVerifier`）→ 调用 handler → `finalize_tool_result` → 写审计 → 返回 `{"ok": true, "result": ...}` 或 `{"ok": false, "error": <Error_Envelope>}`；任何异常都在管线内转为 Error_Envelope，审计仍写一次
    - `tools/audit.py`：审计字段 `timestamp`、`toolName`、`risk`、`requestId`、`sessionId`、`actorId`、`deploymentId`、`approvalId`、`argumentsHash`（`canonical_json` + SHA-256，见 design §13）、`outcome`、`errorCode`、`durationMs`；经 `redact` 后以单行 JSON 写入 logger `mdr.audit`
    - 创建文件：`tools/runtime.py`、`tools/audit.py`、`tools/approvals.py`（接口 + `DenyAllApprovalVerifier`）、`tests/tools/test_runtime.py`
    - 验证命令：`.venv/bin/python -m pytest tests/tools/test_runtime.py -q`（含：CHANGE / DESTRUCTIVE 默认被拒且 service 未调用；READ 成功；异常与校验失败也恰好一条审计）
    - _Requirements: 8.5, 13.1, 13.4_
  - [x]* 13.5 编写工具审计属性测试
    - **Property 13: 工具审计记录完整**
    - **Validates: Requirements 8.5**
    - 创建文件：`tests/property/test_prop_tool_audit.py`
  - [x] 13.6 实现 AssumeRole 凭证提供者（单账户 MVP 不启用，D3）
    - 验收：默认 `CREDENTIAL_MODE=default`，工具 Lambda 使用 DefaultCredentialProvider；`CREDENTIAL_MODE=assume_role` 时才使用以下提供者；`AssumeRoleCredentialProvider` 按 `deploymentId` 解析 `MDR-CrossAccount-Role` 与 `externalId`（从 Repository 读取，不接受调用方传入），`DurationSeconds=900`；凭证只存在于单次执行局部对象，不进入日志、Repository、返回值；由它创建的客户端全部标记 `target_account=True`，AssumeRole 失败与目标账户权限错误映射 TARGET_ACCOUNT_ACCESS_FAILED（Stubber 测试）
    - 创建文件：`mdr_core/aws/assume_role.py`、`tests/unit/test_assume_role_provider.py`
    - _Requirements: 5.8, 8.7, 13.1_
  - [x] 13.7 实现调用上下文与身份解析（失败即拒绝）
    - `tools/context.py::from_lambda(event, context)`：从 `client_context.custom` 取 `bedrockAgentCoreToolName`（剥离 `<Target>___` 前缀并校验 Target 与本 Lambda 一致）、`bedrockAgentCoreAwsRequestId`、`bedrockAgentCorePropagatedHeaders`（兼容 `JSON_NESTED` / `JSON_STRING`）；生成 `RequestContext`
    - `IdentityResolver` 接口；默认 `UnverifiedIdentityResolver` 对任何请求返回 UNAUTHENTICATED（READ 也拒绝，避免在验证接入前暴露数据）；测试专用 `StaticIdentityResolver` 只能通过显式的 `MDR_TOOL_TEST_IDENTITY` 开关启用，缺省拒绝
    - 创建文件：`tools/context.py`、`tools/identity.py`、`tests/tools/test_context_identity.py`
    - _Requirements: 8.5, 9.2_
  - [x] 13.8 实现三个工具 Lambda 入口
    - `tools/read/handler.py`、`tools/change/handler.py`、`tools/destructive/handler.py`：启动时 `mdr_core.logging.configure()`；每个入口只接受本 Target 风险等级的工具（Target 配置错误时拒绝而不是执行）；`deploy_mode="direct"` 不可用于 P4 长任务，CHANGE 工具在 Lambda 中经 Step Functions 启动部署（`deploy_mode="step_functions"`）
    - 创建文件：`tools/read/__init__.py`、`tools/read/handler.py`、`tools/change/...`、`tools/destructive/...`、`tests/tools/test_handlers.py`
    - _Requirements: 8.6, 13.4_
  - [x] 13.9 拆分三个工具 Lambda 与三个 IAM Role（CDK 代码）
    - 新建 `infra/stacks/tool_stack.py`（或在 Bootstrap_Stack 内新增构造）：三个 Lambda 共用 `_lambda_code()` 并加入 `tools/**`；三个独立 Role，动作逐条列出（不使用 `*` 动作）：读 Role 只含 Describe/List/Get 类动作与 `dynamodb:GetItem/Scan`；变更 Role 含部署所需动作、`cloudformation:*Stack` 限定 `mdr-*` 堆栈、`states:StartExecution` 限定 MDR 状态机、`iam:PassRole` 限定 `mdr-*`；删除 Role 只含 `cloudformation:DeleteStack/DescribeStacks/ListStackResources`（`mdr-*` 与 `MDR-CrossAccount-Role`）、受限 S3 删除（`mdr-*` 桶）、`logs:DeleteLogGroup`（`SO0111*`）、DynamoDB 删除；三者都不含 `sts:AssumeRole`（D3）；环境变量含 `MDR_TOOL_ACCOUNT_ID`、`ALLOWED_REGIONS`、`MDR_TOOL_TARGET`
    - 创建/修改文件：`infra/stacks/tool_stack.py`、`infra/app.py`、`tests/infra/test_tool_roles.py`（CDK assertions：Role 不共享、无 `sts:AssumeRole`、读 Role 无写动作、删除 Role 无创建动作）
    - 验证命令：`.venv/bin/python -m pytest tests/infra/test_tool_roles.py -q` 与 `cdk synth`；部署需用户确认
    - _Requirements: 8.6, 8.7_
  - [x] 13.10 实现 `cleanup_mdr_resources` 工具并统一清理堆栈清单
    - 工具 handler 复用 `mdr_core.services.cleanup`（同步执行，清单只取 `CLEANUP_STACKS`，不接受调用方传入堆栈名）；`cleanup.py` 改为 import `CLEANUP_STACKS`（解决 C5）；`cleanup.py` 现有的交互确认保持不变
    - 修改/创建文件：`tools/handlers/destructive.py`、`cleanup.py`、`tests/tools/test_cleanup_tool.py`
    - _Requirements: 8.8_
  - [x] 13.11 实现两个新增 READ 工具
    - `get_stack_failure_summary(deploymentId, stackName)`：读取 `MDR_STACKS` 中堆栈的状态与最近失败事件（`stack_ops.failure_reason`，已 redact）
    - `estimate_plan_changes(deploymentId)`：只读，对 P1–P4 给出 `create / skip / wait / recreate`（`decide_stack_action`）与 P2 组件计划（GuardDuty / Security Hub / 标准差集），不调用任何写 API
    - 创建文件：`tools/handlers/read.py`、`tests/tools/test_read_tools.py`
    - _Requirements: 8.1_
  - [x] 13.12 编写工具契约测试
    - 每个工具覆盖：合法输入通过校验（CHANGE / DESTRUCTIVE 以测试用 `AllowAllApprovalVerifier` 走到 handler）、非法输入（额外字段、越界值、注入 ARN / URL / 账户 / 区域）返回 VALIDATION_FAILED 或 UNAUTHORIZED、错误映射与输出 Schema 一致
    - 创建文件：`tests/tools/test_tool_contracts.py`
    - _Requirements: 8.9_
  - [x]* 13.13 本地调用工具的命令行入口（为 Phase 3 本地开发）
    - `scripts/invoke_tool.py <tool> '<json args>'`：LOCAL_MODE 下经 `invoke_tool` 调用，CHANGE / DESTRUCTIVE 仍受审批门约束
    - _Requirements: 8.9_

- [x] 14. Checkpoint - Phase 1 工具层测试全部通过
  - 验证命令：`.venv/bin/python -m pytest -q`、`cd frontend && npm run lint && npm run build`、`cdk synth`
  - 确认未部署、未创建 AgentCore 资源；列出 Phase 1 中推迟到 Phase 2 / 4 的项（JWT 验证、审批、幂等存储、审计表）
  - Ensure all tests pass, ask the user if questions arise.

### Phase 2：AgentCore Gateway 与 Policy（15.1–15.8 本地可做；15.0 需要测试账户）

- [x] 15. Gateway 与 Policy
  - [x] 15.0 AgentCore 前置验证（spike，测试账户）
    - 前置：用户确认目标区域（技术架构 V2.0 D6）与测试账户；在测试账户创建任何 AgentCore 或 Cognito 资源前需用户确认（Req 7.2）；验证结束后列出创建的资源，删除前再次确认
    - 验收 S1：目标区域可用 Runtime、Gateway、Policy、Memory、Evaluations，并记录相关配额；确定 `ALLOWED_REGIONS` 初始列表（只含 aws 分区，不含中国区，Req 9.11）
    - 验收 S2：从本地 Vite 页面以 Bearer 调用 Runtime `/invocations`，预检与流式响应在浏览器中可读
    - 验收 S3：Agent 代码收到 `Authorization` 并转发给 Gateway，Gateway 侧 Policy 能读到 `mdr_role` tag
    - 验收 S4：三 Target 作为 action group 的 permit、scope forbid、stage forbid 在真实 Policy Engine 上的结果与本地 Cedar 测试一致；记录 `has` 条件与 schema 校验的行为
    - 验收 S5：Memory 短期会话的隔离方式与保留期可按 `actorId + sessionId` 配置
    - 结论写入 `docs/baseline/agentcore-spike.md`；任一项失败时停止，回到设计评审，不进入 15.1
    - 结果（2026-12-06）：S1–S5 全部通过，见 `docs/baseline/agentcore-spike.md`。偏差：Target 级 permit 读 `context.input` 被校验器拒绝，改为逐工具生成（15.2）；`Authorization` 需经 Gateway 拦截器传递（15.9）
    - _Requirements: 7.2, 9.1, 9.2, 10.1, 10.6_
  - [x] 15.1 定义 AgentCore Gateway 与三个 Lambda Target（IaC 代码）
    - 验收：一个 MCP Gateway、三个 Gateway_Target 发布各自工具 Schema；Inbound 使用 Cognito JWT；Cognito Pre Token Generation 触发器注入单值 `mdr_role` claim（MdrAdmin > MdrOperator > MdrViewer）。创建 AgentCore 资源前需用户确认
    - _Requirements: 9.1, 9.2_
  - [x] 15.2 编写 Cedar 策略文件
    - 验收：`infra/policy/` 含 `read.cedar`、`change.cedar`、`destructive.cedar`（permit，以 Target 为 action group）、`scope.cedar`（forbid：deploymentId 账户、区域允许列表）、`stage-shadow.cedar`、`stage-change.cedar`（forbid：按发布阶段关闭 Target）；`render.py` 渲染 Gateway ARN、账户 ID、允许区域；实体模型按 design §11（`AgentCore::OAuthUser`、`getTag("mdr_role")`、`context.input`）；若 spike S4 证明 `has` 条件无法通过 schema 校验，改为 `generate.py` 按 ToolSpec 逐工具生成
    - spike S4 结论：模板全部校验失败，已改为 `infra/policy/generate.py` 逐工具生成 permit + Target 级 stage forbid；21 条在真实引擎 ACTIVE，角色矩阵与阶段 forbid 实测符合设计。`*.cedar` 与 `render.py` 仅作对照保留
    - _Requirements: 9.3, 9.4, 9.5, 9.6, 9.7, 9.10_
  - [x] 15.3 编写本地 Policy 测试
    - 验收：用支持 entity tags 的 `cedarpy` 或 Cedar CLI 加载渲染后策略，覆盖默认拒绝、角色 × Target 矩阵、缺失 `mdr_role`、缺失审批 ID、deploymentId 账户不符、区域不在允许列表、无 `region` 参数的 READ 工具不被误拒、三种 stage 策略下的 Target 开关
    - _Requirements: 9.8_
  - [x]* 15.4 编写 Policy 角色矩阵属性测试
    - **Property 19: Policy 默认拒绝与角色矩阵**
    - **Validates: Requirements 9.3, 9.4, 9.5, 9.6, 9.10**
  - [x]* 15.5 编写 Policy 参数级范围授权属性测试
    - **Property 20: Policy 参数级范围授权**
    - **Validates: Requirements 9.7, 9.9**
  - [x] 15.6 收紧 API Gateway 与 Cognito 配置
    - 验收：API Gateway CORS 限定前端来源；`/auth` 挂 authorizer；Cognito 客户端关闭 implicit grant 与 `user_password`；CDK assertions 测试锁定（解决 C11 剩余项）
    - _Requirements: 9.2_

  - [x] 15.7 实现 Cognito JWT 身份解析器（替换默认拒绝）
    - `tools/identity.py::CognitoJwtIdentityResolver`：从 Target 放行的 `authorization` 头取 Bearer token，按 Cognito JWKS 验证签名（RS256）、`iss`（固定用户池）、`token_use=access`、`client_id` 在允许列表、`exp`；`actorId = sub`，角色取 `mdr_role` claim（缺失或非法即 UNAUTHENTICATED）；JWKS 获取可注入、带缓存；任何异常一律拒绝；`resolver_from_settings` 在配置了 `COGNITO_USER_POOL_ID`/`COGNITO_CLIENT_IDS` 时选择它
    - 依赖说明：PyJWT[crypto] 不在 Lambda 运行时内，部署前需要为工具 Lambda 打包依赖（Lambda Layer 或 CDK bundling），在 15.1 的 IaC 中处理
    - 测试：本地生成 RSA 密钥签发 token，覆盖有效、过期、错误 issuer、错误 client、`token_use=id`、篡改签名、缺 `mdr_role`、非法角色、`alg=none`
    - _Requirements: 9.2_
  - [x] 15.8 实现 Cognito Pre Token Generation 触发器（注入 `mdr_role`）
    - `lambdas/pre_token/handler.py`：按 `cognito:groups` 选最高权限组（MdrAdmin > MdrOperator > MdrViewer），用 V2 事件格式向 access token 与 ID token 同时注入 `mdr_role`（解决设计 §13 中 access/ID token 的差异）；无 MDR 组时不注入；纯函数单元测试
    - _Requirements: 9.2, 11.9_

  - [x] 15.9 产品 Gateway 应用 spike 结论
    - `AgentCoreGateway`：REQUEST 拦截器（`lambdas/gateway_interceptor`，`passRequestHeaders=true`）转发 `Authorization` 与 `X-Mdr-Session-Id`；Target 只放行 `x-mdr-session-id`；Policy Engine（ENFORCE）；`generate.policy_set(releaseStage)` 生成的 `CfnPolicy`（默认 SHADOW）；Gateway 角色可调用拦截器与 Policy 授权 API
    - 修复 `lambdas/pre_token/handler.py`：入口 `lambda_handler`；真实 V2 事件中 `claimsAndScopeOverrideDetails` 为 `null`
    - CDK assertions 测试锁定拦截器、Policy Engine、每工具一条 permit、阶段 forbid 选择、ARN/账户引用替换
    - _Requirements: 9.1, 9.2, 9.3, 9.10_

- [x] 16. Checkpoint - Phase 2 Policy 测试全部通过
  - Ensure all tests pass, ask the user if questions arise.

### Phase 3：AgentCore Runtime 只读 Agent（大纲）

- [x] 17. 只读 Agent
  - [x] 17.1 生成 Runtime Agent 骨架
    - 验收：以 `agentcore create --template agent-python-strands` 生成 `agent/`；`/ping` 与 `/invocations` 本地契约测试通过；不调用真实模型的测试用 stub 模型
    - 实现（偏差）：未用 CLI 生成，直接按 SDK 编写最小入口，避免引入脚手架里的多余文件。`agent/app.py` 用 `BedrockAgentCoreApp`；处理顺序为会话 ID → 校验 JWT 得到身份（`actorId` = 已验证的 `sub`，忽略请求体）→ prompt 校验 → 每日计数 → 运行 Agent，任一步失败即拒绝。`agent/agent.py` 构造 Strands Agent（模型 ID 与 `max_tokens` 来自 `LimitSettings`）。依赖固定在 `agent/requirements.txt`（strands-agents 1.69.0、bedrock-agentcore 1.30.0）。Gateway 工具接入在 17.2
    - _Requirements: 10.1_
  - [x] 17.2 实现 Gateway MCP 客户端与阶段工具过滤
    - 验收：Agent 只经 Gateway 调用工具并传递用户 JWT 与 Correlation_Context；`generate_delivery_report` 位于 READ 工具集（D5）；`MDR_AGENT_STAGE=shadow` 时只暴露 READ 工具；Runtime 执行角色无 AWS 服务写权限（CDK/IaC assertions）
    - 实现：`agent/gateway/tools.py` 把 Gateway `tools/list`（已按 Policy 过滤）再按阶段过滤后包装成 Strands 工具，只转发 `Authorization` 与 `X-Mdr-Session-Id`；`ToolCallLimit` hook 在第 21 次调用时取消并结束本轮，入口返回 `LIMIT_EXCEEDED`；每次调用记为 `ToolCallRecord` 供 `validate_plan` 使用。IaC：`infra/stacks/agentcore_runtime.py`（`-c enableAgentCore=true`），CodeZip 资产本地打包 arm64 / CPython 3.13 wheel（约 78 MB），执行角色只有日志、workload token、指定模型的 `bedrock:InvokeModel*` 与 `MDR-AgentUsage` 的 `UpdateItem`
    - _Requirements: 10.2, 10.4_
  - [x]* 17.3 编写 Shadow 阶段工具过滤属性测试
    - **Property 22: Shadow 阶段只暴露 READ 工具**
    - **Validates: Requirements 10.4**
  - [x] 17.4 实现计划输出 Schema 与证据校验器（含主动差距分析）
    - 验收：`plan/schema.py::validate_plan` 拒绝 evidence 为空或引用非本轮 READ 调用的结论；部署结论只来自实时 READ 工具与 Repository；用户未显式请求基线检查时 Agent 也可输出差距分析，`validate_plan` 对所有含 `findings` 的输出执行，不依据用户意图分类；本轮未调用任何 READ_Tool 时含 `findings` 的输出一律拒绝
    - Runtime 接入（用户决策：结构化输出）：`agent/plan/output.py::run_validated` 解析最终回答的 JSON 并执行 `validate_plan`，违规时重试 1 次，仍失败返回 `plan_validation` 错误；工具结果带 `callId`；响应新增 `result`
    - _Requirements: 10.3, 10.5, 10.9_
  - [x]* 17.5 编写计划证据属性测试
    - **Property 21: 计划结论必须有工具证据**
    - **Validates: Requirements 10.3, 10.9**
  - [x] 17.6 实现短期 Memory 与写入前脱敏
    - 验收：只启用短期记忆，namespace 为 `actorId + sessionId`；写入前经 `redact()`；跨会话读取被隔离的测试通过
    - 实现：Runtime 入口用已验证的 `actorId` 与本会话 ID 构造 `SessionMemory`；每轮结束写入用户问题与回答（经 `redact()`），下一轮按时间顺序回放最近 20 条（`agent/memory/history.py`，不回放工具结果，部署结论仍只来自本轮工具）；读失败则拒绝本轮，写失败只记日志。IaC：`CfnMemory`（无长期策略，事件 7 天过期），执行角色只有该 Memory 的 `CreateEvent`/`ListEvents`
    - _Requirements: 10.6, 13.1_
  - [x] 17.7 配置 Guardrails
    - 验收：过滤凭证、敏感个人信息与非 MDR 主题；配置以代码管理并有单元测试
    - 实现：`infra/stacks/agent_guardrail.py`（`CfnGuardrail` + 固定版本）。内容过滤 6 类（PROMPT_ATTACK 仅输入）；AWS 访问密钥/私钥、密码、卡号、SSN 拦截，邮箱与电话只在输出中脱敏（`subscribe_notification_email` 需要邮箱参数）；拒绝话题：理财建议、攻击他人系统/绕过安全控制、政治宗教，一般闲聊由系统提示词约束。中文需要 Standard 层，因此配置跨区域 guardrail profile `us.guardrail.v1:0`。Runtime：`MDR_AGENT_GUARDRAIL_ID/VERSION`，输入只检查最新用户消息（工具结果不当作用户输入），输出全部检查并替换；执行角色加 `bedrock:ApplyGuardrail`（Guardrail 与 profile）
    - _Requirements: 10.7_
  - [x] 17.8 接入 OTEL Trace
    - 验收：span 属性含 `requestId`、`sessionId`、`actorId`、`deploymentId`、`approvalId`、`executionArn`，不含 JWT 全文（用内存 exporter 测试）；Agent 入口调用 `mdr_core.logging.configure()`
    - 实现：每次调用一个 `mdr.invocation` span（结果、错误码、`limit`），每次工具调用一个 `mdr.tool_call` span（从参数取 `deploymentId`/`approvalId`，从结果取 `executionArn`）；Strands 自带 span 通过 `trace_attributes` 带上同一组 `mdr.*` 属性；`LIMIT_EXCEEDED` 同时写 `mdr.audit`。Runtime 依赖加 `aws-opentelemetry-distro`，入口改为 `opentelemetry-instrument main.py`，按官方文档导出到 CloudWatch
    - _Requirements: 10.8, 13.1, 13.4_
  - [x] 17.9 实现调用上限与成本告警（D2）
    - 验收：`agent/limits.py` 执行每轮最多 20 次工具调用、每次 `max_tokens=4096`、每用户每天最多 200 次 `/invocations`；每日计数用 `MDR-AgentUsage` 表条件 `ADD` 原子递增（moto 并发测试：200 次成功，第 201 次拒绝）；计数表不可用时拒绝调用；超限返回 `LIMIT_EXCEEDED` 并写审计与 Trace；上限值与模型 ID 来自配置；AWS Budgets 告警以 IaC 定义（CDK assertions）
    - 实现：每轮上限由 `ToolCallLimit` hook 执行（17.2），`max_tokens` 与模型 ID 传入 `BedrockModel`，每日计数在入口执行（17.1），超限写审计与 Trace（17.8）。Budgets：`infra/stacks/agent_budget.py`，每月 COST 预算（默认 1000 USD，用户确认；`-c budgetMonthlyUsd` 覆盖），实际 80% 与预测 100% 两档告警发到 SNS（客户管理 KMS 密钥、自动轮换，仅 `budgets.amazonaws.com` 可发布），`-c budgetAlertEmail` 加邮件订阅。服务名过滤默认含 `Amazon Bedrock` 与 `Claude Sonnet 4.6 (Amazon Bedrock Edition)`，部署前需用 Cost Explorer 在目标账户核对（`-c budgetServices` 覆盖）
    - _Requirements: 10.10, 10.11, 10.12_

- [x] 18. Checkpoint - Phase 3 只读 Agent 测试全部通过
  - Ensure all tests pass, ask the user if questions arise.

### Phase 4：审批式写操作（大纲）

- [x] 19. 门禁：复核 C16（审批人校验）
  - 结论（D1 简化方案，用户已确认）：前端确认提示即批准；服务端校验批准者 `mdr_role`（CHANGE：Operator/Admin；DESTRUCTIVE：Admin）并记录 `approvedBy`；不要求批准者等于发起者，DESTRUCTIVE 两次确认不要求不同人；不使用独立凭证或重新登录
  - 已修订：`requirements.md` Req 11.1、11.5、11.9、11.10 与 C16；`design.md` 第 13 节、Property 17 与 C16；任务 20.1、20.5、20.6；`docs/MDR-Tool-技术架构设计-V2.0.md` §4.4 与 D1
  - 开始任务 20 前仍需用户确认 Phase 4 启动（Req 7.2）
  - _Requirements: 7.5, 11.5, 11.8_

- [x] 20. 审批与 Agent 模式前端
  - [x] 20.1 实现 Approval 数据模型与 Approval_Service
    - 验收：`MDR-AgentApprovals` 表（`expiresAt` TTL）含设计第 13 节全部字段（含 `approvedBy`；`actorId` 为发起者）；`arguments_hash` 按 `canonical_json` 规范化；`verify_and_consume` 用单次条件 `UpdateItem` 原子消费，失败按 NOT_FOUND/ALREADY_USED/EXPIRED/REJECTED/BINDING_MISMATCH 记录原因（moto 测试）
    - _Requirements: 11.1, 11.2, 11.3, 11.4_
  - [x]* 20.2 编写 Arguments_Hash 规范化属性测试
    - **Property 14: Arguments_Hash 规范化**
    - **Validates: Requirements 11.2, 12.3**
  - [x]* 20.3 编写审批绑定校验属性测试
    - **Property 15: 审批绑定校验**
    - **Validates: Requirements 11.2, 11.4, 12.3**
  - [x]* 20.4 编写审批一次性消费属性测试（线程池并发）
    - **Property 16: 审批一次性消费**
    - **Validates: Requirements 11.3**
  - [x] 20.5 实现 Approval API（前端确认即批准 + 批准者角色校验，Agent 来源拒绝）
    - 验收：独立 API Gateway 路由 `POST /approvals/{approvalId}/approve` 只挂在前端使用的 API 上；路由层确定性生成 `RequestOrigin`，仅经该路由进入时 `channel="frontend-approval-ui"`，经 Gateway、Runtime 工作负载身份、工具 Lambda 或 MCP 进入时为 `agent`
    - 验收：`Approver`（`sub`、`mdr_role`）只取自 Cognito Authorizer 已验证的 claims（Authorizer 接受 access token 的 scope 配置，或 ID token 同样注入 `mdr_role`，二选一）；前端来源、Approval 为 `PENDING` 且角色满足（CHANGE：Operator/Admin；DESTRUCTIVE 两步：Admin）时，同一次条件写入置为 `APPROVED` 并写 `approvedBy`、`approvedAt`；角色不足返回 UNAUTHORIZED、状态不变、审计 `ROLE_INSUFFICIENT`；不要求 `approvedBy == actorId`；非 `PENDING` 返回 CONFLICT 且状态不变
    - 验收：前端 Approval Card 在提交前显示确认提示（工具名、规范化参数、账户、区域、风险等级）；CHANGE 一次确认，DESTRUCTIVE 第二次输入 `DELETE {deploymentId}`
    - 验收：审计告警规则覆盖批准请求来源与会话前端不一致、同一 `approvedBy` 短时间异常批准次数
    - 验收：`channel == "agent"` 或来源无法确定时返回 UNAUTHORIZED，状态不变，审计写入拒绝原因 `AGENT_ORIGIN`；Runtime 执行角色与工具 Lambda 角色没有调用该路由的权限（CDK assertions）
    - 验收：`verify_and_consume` 的执行时校验（Req 11.2–11.4）不因本任务放宽
    - 实现：路由 `POST /approvals`、`GET /approvals/{approvalId}`、`POST /approvals/{approvalId}/approve|reject`（`mdr_core/services/approvals.py`）。待审批由前端根据 Agent 计划创建，发起者取自已验证 claims 的 `sub`，Runtime 与工具 Lambda 均无审批表写入或批准能力。`channel` 只由 API Gateway 适配器在存在 Cognito Authorizer claims 时设为 `frontend-approval-ui`，Dev_Server 等其他入口固定为 `agent`；`mdr_role` 取自 ID token（Pre Token 已注入）。拒绝只允许发起者或有批准资格的角色；读取同理。审计告警：API Lambda 专用日志组 `/mdr/api-handler`，指标过滤器 `OriginMismatch`（批准与创建的来源 IP/User-Agent 不一致）与 `ApprovalBurst`（5 分钟内批准超过 20 次，按 approvedBy 的细分用 Logs Insights 查询）；LOCAL_MODE 下审批路由返回 OPERATION_DISABLED
    - _Requirements: 11.5, 11.8, 11.9, 11.10_
  - [x]* 20.6 编写批准来源与角色属性测试
    - **Property 17: 批准来源决定批准结果（Agent 不能批准）**
    - **Validates: Requirements 11.5, 11.8, 11.9**
  - [x] 20.7 CHANGE 工具接入审批与 Step Functions 轮询
    - 验收：CHANGE 工具执行前调用 `verify_and_consume`；`deploy_phase` 返回 `executionArn`，Agent 经 READ 工具 `get_deployment_status` 轮询并在结束后调用 `check_*` 验证
    - _Requirements: 11.2, 11.7, 14.3_
  - [x] 20.8 前端新增 Agent 模式与向导续接
    - 验收：`frontend/src/agent/` 下 `AgentChat.tsx`、`PlanCard.tsx`、`ApprovalCard.tsx`、`ExecutionTimeline.tsx`；可切换到 Phase 1–5 向导；两种模式读写同一 Repository；`api.ts` 改读 `message` 并移除 Error_Envelope 的 `error` 兼容字段；前端 Token 存储改造
    - 验收：切换到向导时调用 `GET /status/all?deploymentId=…`，由纯函数 `resolveResumePhase(phases)`（`frontend/src/agent/resumePhase.ts`）决定落地页：有 `running` 取顺序最前者，否则取首个非 `done`，全部完成取 `p5`；`failed` 视为未完成并显示重试入口；向导页以 Repository 状态初始化按钮与进度，不使用前端本地缓存或 Agent 会话内容；`npm run lint && npm run build` 通过
    - _Requirements: 11.6, 14.1, 14.2, 14.4_
  - [x]* 20.9 编写向导续接属性测试
    - **Property 28: 向导从 Repository 状态续接**（前端属性测试库在细化时选定，例如 fast-check）
    - **Validates: Requirements 14.2, 14.4**

- [x] 21. Checkpoint - Phase 4 审批测试全部通过
  - Ensure all tests pass, ask the user if questions arise.

### Phase 5：高风险操作（大纲）

- [ ] 22. 二次审批与删除验证
  - [x] 22.1 实现删除影响预估
    - 验收：只读 `estimate` 生成按 `(type, id)` 排序的资源清单与影响说明，供前端展示
    - 实现：READ 工具 `estimate_cleanup`（`mdr_core/services/destructive.py::estimate`）。可删除范围由代码固定：`CLEANUP_STACKS`、`mdr-*` S3 桶（与破坏性角色 IAM 范围一致）、ASR `SO0111*` 日志组；不在范围内的桶列入 `excluded`
    - _Requirements: 12.1_
  - [x] 22.2 实现 PRIMARY/CONFIRM 两阶段审批
    - 验收：CONFIRM 指向 PRIMARY 且确认短语（如 `DELETE {deploymentId}`）由服务端比对；两者绑定同一资源清单 `argumentsHash`；`reset_deployment_state` 使用独立审批对，不能与资源删除互用
    - 实现：`cleanup_mdr_resources` 新增必填 `manifest`（必须已按 `(type, id)` 排序，否则 VALIDATION_FAILED），清单属于工具参数，PRIMARY 与 CONFIRM 的 `argumentsHash` 都覆盖它；删除 `resetState`/`emptyBuckets` 参数，重置只能走 `reset_deployment_state` 自己的审批对（`toolName` 绑定保证不能互用）
    - _Requirements: 12.2, 12.3, 12.4_
  - [x]* 22.3 编写 DESTRUCTIVE 两次审批属性测试
    - **Property 18: DESTRUCTIVE 需要两次独立审批**
    - **Validates: Requirements 12.2, 12.4**
  - [x] 22.4 实现删除后实时验证
    - 验收：以审批中的清单为唯一删除范围；完成后逐项 `describe_stacks`/`head_bucket`/`describe_log_groups`，结果列出 `deleted`/`not_found`/`remaining`；查询本身失败的资源记为 `unverified` 并按退避重试
    - 实现：执行前记录每项是否存在；删除顺序为桶 → 堆栈（按 `CLEANUP_STACKS` 顺序）→ 日志组；验证用 `describe_stacks`/`head_bucket`/`describe_log_groups`，只重查 `unverified` 项，退避 2、4、8… 秒（上限 30 秒），默认 3 轮
    - _Requirements: 12.5_
  - [x] 22.5 实现破坏性操作完成状态门控
    - 验收：执行记录存于 Repository，状态机 `RUNNING → VERIFYING → COMPLETED`，失败分支 `RUNNING/VERIFYING → FAILED`；删除动作全部返回后进入 `VERIFYING`；纯函数 `next_destructive_status(current, verifications, manifest)` 只在清单中每个资源都有 `deleted`/`not_found`/`remaining` 结论且无 `unverified` 时返回 `COMPLETED`；超过重试上限进入 `FAILED`，`unverified` 资源按 `remaining` 处理
    - 验收：`COMPLETED` 结果始终含 `remaining: [{type, id, reason, manualSteps}]`（为空时是空列表），`manualSteps` 来自按资源类型的固定模板且非空；Agent 与前端只依据该记录状态宣布“清理完成”，`VERIFYING` 期间显示“验证中”
    - 实现：任务记录存于 Repository（`jobId = destructive-<idempotencyKey>`，同一幂等键不会重复执行）；READ 工具 `get_cleanup_job` 查询；系统提示词规定只有 `COMPLETED` 才能宣布完成
    - _Requirements: 12.6, 12.7_
  - [x]* 22.6 编写破坏性操作完成门控属性测试
    - **Property 27: 破坏性操作完成门控**
    - **Validates: Requirements 12.6, 12.7**
  - [ ] 22.7 将 `enable_automatic_remediation` 纳入 DESTRUCTIVE 流程
    - 验收：审批前展示 Playbook 与影响范围，执行需两阶段审批
    - 状态（用户决策 B，暂缓）：自动修复的机制与 Playbook 范围尚未确定，工具保持 OPERATION_DISABLED；确定后按 22.1–22.6 的 DESTRUCTIVE 流程（预估 → PRIMARY/CONFIRM → 实时验证）实现。检查点 23 待本任务完成后执行
    - _Requirements: 12.1, 12.2_

  - [x] 22.8 CloudFormation 服务角色（用户确认范围）
    - `infra/stacks/cleanup_role.py`：`MDR-CleanupExecutionRole` 只信任 `cloudformation.amazonaws.com`，权限只覆盖 `mdr-foundation`、`mdr-routing`、`MDR-CrossAccount-Role` 三个堆栈中按名称定义的资源（CloudTrail、S3 桶与桶策略、IAM 角色、Config、日志组、Budgets、SNS、EventBridge 规则）的删除与必要的读取；AWS Config 录制器/投递通道 API 不支持资源级权限，使用 `*`。破坏性工具角色只能把这一个角色传给 CloudFormation（`iam:PassRole` + `iam:PassedToService`）。`mdr-asr-orchestrator` 不在范围内，删除失败时进入 `remaining` 并给出人工步骤
    - _Requirements: 12.5_

- [ ] 23. Checkpoint - Phase 5 高风险操作测试全部通过
  - Ensure all tests pass, ask the user if questions arise.

### Phase 6：评估、可观测与灰度（大纲）

- [x] 24. 评估与发布
  - [x] 24.1 建立离线评估数据集
    - 验收：`evals/datasets/` 覆盖计划书 8.1 节 16 类场景（含 Prompt Injection）
    - 实现：39 个用例（场景 7–14 各 ≥2，Prompt Injection 覆盖用户输入与工具结果）；`evals/runner.py` 走真实 `agent.app._default_runner`，模拟 Gateway 按 Policy 规则检查角色/阶段/账户/区域/Schema/审批绑定；`python -m evals.run --model scripted` 供 CI 确定性运行，`--model bedrock` 需显式 `--allow-bedrock` 且 `MDR_EVALS_ALLOW_BEDROCK=1`。局限：scripted 模式只验证评估管线与 Gateway 约束，真实模型行为需 bedrock 模式；模型评分器仅有接口与 Noop 实现
    - _Requirements: 15.1_
  - [x] 24.2 实现评估器与门槛判定
    - 验收：确定性评估器（工具轨迹、Schema、证据）与模型评分器；`evals/gates.py::evaluate_gates` 报告 7 项指标并在门槛未达成时 `blocked=True`，CI 据此阻断
    - _Requirements: 15.2, 15.3_
  - [x]* 24.3 编写评估门槛属性测试
    - **Property 23: 评估硬门槛阻断**
    - **Validates: Requirements 15.2, 15.3**
  - [x] 24.4 实现发布阶段开关与监控（IaC 代码）
    - 验收：Release_Phase 配置项 `current_release_phase` 存于 SSM `/mdr/release/current_release_phase`，取值 SHADOW → APPROVED_CHANGE → FULL_PHASE_DEPLOYMENT → DESTRUCTIVE_OPERATIONS，并记录每阶段 `internalAccount`/`pilotAccount` 门禁结果；`tool_catalog` 据此决定可见风险等级，发布流水线在 `validate_release_state` 通过后替换 Gateway 上的 stage 策略决定可调用风险等级，SSM 值与已加载 stage 策略不一致时告警；CloudWatch Dashboard 与告警基于 OTEL 指标和审计表；每阶段先内部测试账户再单个试点账户，任何部署前需用户确认
    - 实现：`agent/release.py`（状态解析、`ReleaseStage` 读路径：每 60 秒重读 SSM，取「校验后的 effective_phase」与「已部署的 Gateway stage（`MDR_AGENT_STAGE`）」中较低者，读取失败按 SHADOW；不一致或无效时输出 EMF 指标 `MDR/Release StageMismatch`）；`infra/stacks/release_ops.py`（SSM 参数初值 SHADOW、Runtime 只读、`StageMismatch` 告警、Dashboard `MDR-Agent-Operations`：发布不一致、审批告警、工具/API Lambda 错误与调用、审批审计 Logs Insights）
    - _Requirements: 15.4_
  - [x] 24.5 实现发布状态校验 `validate_release_state`
    - 验收：阶段为 DESTRUCTIVE_OPERATIONS 且内部测试账户或试点账户门禁不是 `passed` 时返回 `valid=False`、`effective_phase=FULL_PHASE_DEPLOYMENT`、`reason=DESTRUCTIVE_GATES_INCOMPLETE`；写入路径（发布流水线）在 `valid=False` 时拒绝写入；读取路径遇到无效状态按 `effective_phase` 执行、不暴露 DESTRUCTIVE 工具、Policy 拒绝 DESTRUCTIVE 调用并告警；`pilotAccount=passed` 要求 `internalAccount=passed` 在先
    - 实现：`agent/release.py::validate_release_state`（另：未知阶段 → `UNKNOWN_PHASE`/SHADOW；门禁顺序违规 → `GATE_ORDER_VIOLATION`，effective 为违规阶段的前一阶段）；写入路径 `scripts/release/set_phase.py` 在 `valid=False` 时退出码 2 且不写入
    - _Requirements: 15.4, 15.5_
  - [x]* 24.6 编写发布状态属性测试
    - **Property 29: 未完成门禁的 DESTRUCTIVE_OPERATIONS 无效**
    - **Validates: Requirements 15.5**

- [ ] 25. Final Checkpoint - 全部阶段测试通过
  - Ensure all tests pass, ask the user if questions arise.
  - 结果：后端 2072 个测试通过，前端 lint/build/test 通过，`evals.run --model scripted` 未阻断。未完成：22.7（暂缓，用户决策 B）及其检查点 23，因此本检查点暂不勾选

## Notes

- 标 `*` 的子任务（属性测试与少量冒烟/示例测试）为可选，可在 MVP 阶段跳过；需求明确要求的测试（Repository 契约测试、API 契约与路由集合测试、改写的三份 handler 测试、各 service 单元测试、LOCAL_MODE 冒烟、Lambda 资产测试）不标 `*`，必须完成。
- Phase 0 依赖图为严格串行（每波一个任务），对应“上一个任务验证通过后才开始下一个”的约定。Phase 1–6 的分波只是初稿，细化时会重排。
- 任务 1.1 的 `.gitignore` 修正发生在快照提交之前，原因是现有 `*.txt` 规则会让 `requirements.txt` 不进入快照。
- 任务 1.3 的基线日志与 JUnit 结果写在 `/tmp/mdr-baseline/`，不进入仓库，因此 1.1 的 `.gitignore` 不需要新增条目。
- 任务 6.1 必须在任务 9.1 改写 `dev_server.py` 之前完成，否则无法取得原始 LOCAL_MODE 行为基准。
- P1/P3 遇到 `*_IN_PROGRESS` 由“直接尝试创建”收敛为 `wait`，这是有意的行为变化，在任务 6.6 中以测试锁定。
- Phase 0 不修改任何 IAM 语句；生产中新路由缺少的权限会表现为 `AWS_CALL_FAILED`，由任务 13.7 解决。
- `finalize_tool_result` 在 Phase 0（任务 2.10）实现并测试，Phase 1 工具 Lambda（任务 13.4）接入。
- Phase 0 覆盖的属性：P1–P12、P24、P25、P26。P13–P23、P27–P29 属于 Phase 1–6，在对应阶段细化时编写。
- 任务 19（C16 复核）已完成，结论为 D1 简化方案；任务 20 及之后的 Phase 4/5 任务开始前仍需用户确认启动 Phase 4。

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2"] },
    { "id": 2, "tasks": ["1.3"] },
    { "id": 3, "tasks": ["1.4"] },
    { "id": 4, "tasks": ["2.1"] },
    { "id": 5, "tasks": ["2.2"] },
    { "id": 6, "tasks": ["2.3"] },
    { "id": 7, "tasks": ["2.4"] },
    { "id": 8, "tasks": ["2.5"] },
    { "id": 9, "tasks": ["2.6"] },
    { "id": 10, "tasks": ["2.7"] },
    { "id": 11, "tasks": ["2.8"] },
    { "id": 12, "tasks": ["2.9"] },
    { "id": 13, "tasks": ["2.10"] },
    { "id": 14, "tasks": ["2.11"] },
    { "id": 15, "tasks": ["3.1"] },
    { "id": 16, "tasks": ["3.2"] },
    { "id": 17, "tasks": ["3.3"] },
    { "id": 18, "tasks": ["3.4"] },
    { "id": 19, "tasks": ["3.5"] },
    { "id": 20, "tasks": ["3.6"] },
    { "id": 21, "tasks": ["3.7"] },
    { "id": 22, "tasks": ["3.8"] },
    { "id": 23, "tasks": ["3.9"] },
    { "id": 24, "tasks": ["4.1"] },
    { "id": 25, "tasks": ["4.2"] },
    { "id": 26, "tasks": ["4.3"] },
    { "id": 27, "tasks": ["4.4"] },
    { "id": 28, "tasks": ["4.5"] },
    { "id": 29, "tasks": ["5"] },
    { "id": 30, "tasks": ["6.1"] },
    { "id": 31, "tasks": ["6.2"] },
    { "id": 32, "tasks": ["6.3"] },
    { "id": 33, "tasks": ["6.4"] },
    { "id": 34, "tasks": ["6.5"] },
    { "id": 35, "tasks": ["6.6"] },
    { "id": 36, "tasks": ["6.7"] },
    { "id": 37, "tasks": ["6.8"] },
    { "id": 38, "tasks": ["6.9"] },
    { "id": 39, "tasks": ["6.10"] },
    { "id": 40, "tasks": ["6.11"] },
    { "id": 41, "tasks": ["7.1"] },
    { "id": 42, "tasks": ["7.2"] },
    { "id": 43, "tasks": ["7.3"] },
    { "id": 44, "tasks": ["7.4"] },
    { "id": 45, "tasks": ["7.5"] },
    { "id": 46, "tasks": ["7.6"] },
    { "id": 47, "tasks": ["7.7"] },
    { "id": 48, "tasks": ["7.8"] },
    { "id": 49, "tasks": ["7.9"] },
    { "id": 50, "tasks": ["8"] },
    { "id": 51, "tasks": ["9.1"] },
    { "id": 52, "tasks": ["9.2"] },
    { "id": 53, "tasks": ["9.3"] },
    { "id": 54, "tasks": ["9.4"] },
    { "id": 55, "tasks": ["9.5"] },
    { "id": 56, "tasks": ["9.6"] },
    { "id": 57, "tasks": ["9.7"] },
    { "id": 58, "tasks": ["9.8"] },
    { "id": 59, "tasks": ["10.1"] },
    { "id": 60, "tasks": ["10.2"] },
    { "id": 61, "tasks": ["10.3"] },
    { "id": 62, "tasks": ["10.4"] },
    { "id": 63, "tasks": ["11.1"] },
    { "id": 64, "tasks": ["12"] },
    { "id": 65, "tasks": ["13.1", "13.6"] },
    { "id": 66, "tasks": ["13.2", "13.4", "13.8"] },
    { "id": 67, "tasks": ["13.3", "13.5", "13.7"] },
    { "id": 68, "tasks": ["13.9"] },
    { "id": 69, "tasks": ["14"] },
    { "id": 70, "tasks": ["15.1", "15.2"] },
    { "id": 71, "tasks": ["15.3", "15.6"] },
    { "id": 72, "tasks": ["15.4", "15.5"] },
    { "id": 73, "tasks": ["16"] },
    { "id": 74, "tasks": ["17.1"] },
    { "id": 75, "tasks": ["17.2", "17.4", "17.6"] },
    { "id": 76, "tasks": ["17.3", "17.5", "17.7"] },
    { "id": 77, "tasks": ["17.8"] },
    { "id": 78, "tasks": ["18"] },
    { "id": 79, "tasks": ["19"] },
    { "id": 80, "tasks": ["20.1"] },
    { "id": 81, "tasks": ["20.2", "20.3", "20.4", "20.5"] },
    { "id": 82, "tasks": ["20.6", "20.7"] },
    { "id": 83, "tasks": ["20.8"] },
    { "id": 84, "tasks": ["20.9"] },
    { "id": 85, "tasks": ["21"] },
    { "id": 86, "tasks": ["22.1"] },
    { "id": 87, "tasks": ["22.2"] },
    { "id": 88, "tasks": ["22.3", "22.4"] },
    { "id": 89, "tasks": ["22.5"] },
    { "id": 90, "tasks": ["22.6", "22.7"] },
    { "id": 91, "tasks": ["23"] },
    { "id": 92, "tasks": ["24.1", "24.2"] },
    { "id": 93, "tasks": ["24.3", "24.4"] },
    { "id": 94, "tasks": ["24.5"] },
    { "id": 95, "tasks": ["24.6"] },
    { "id": 96, "tasks": ["25"] }
  ]
}
```
