# Design Document

## Overview

本设计把现有 SMB MDR 部署向导改造为“Agent + 确定性执行引擎”架构，分 Phase 0–6 渐进实施。

- **Phase 0（详细设计）**：只改本地代码。新建共享核心包 `mdr_core`，统一状态存储（Repository）、业务逻辑、AWS 客户端创建、API 契约与错误格式；修复 Lambda 打包和测试漂移；收紧 Dev_Server 的绑定地址与 CORS。Phase 0 不接入模型，不创建 AgentCore 资源，不执行 `cdk deploy`，不写真实 AWS 账户。
- **Phase 1–6（架构级设计）**：在 `mdr_core` 之上提取 READ / CHANGE / DESTRUCTIVE 三类工具，经 AgentCore Gateway 以 MCP 暴露，由 AgentCore Policy（Cedar，默认拒绝）和应用侧 Approval_Service 双重控制；AgentCore Runtime 上的 Strands Agent 只做理解、计划、解释和工具调用。CloudFormation、Step Functions、Lambda 继续执行真实 AWS 变更。React Phase 1–5 向导保留为操作台和回退入口。

设计依据：`requirements.md`（Requirement 1–15，冲突 C1–C16）、`docs/MDR-AgentCore改造计划书.md`，以及当前代码：

| 文件 | 关键事实（设计输入） |
|---|---|
| `dev_server.py`（约 1790 行） | `LOCAL_MODE` 默认 true，使用内存 `_local_state`；云端模式含 `cloud_deploy_phase`、`_cloud_deploy_p2_direct`、`_cloud_deploy_p4_official_asr`、`_cloud_create_vpc_flow_logs`、`_cloud_deploy_optional_item`、`cloud_check_p1/p2/p3`、SNS、清理 worker；`_cleanup_state` 为模块级全局；`allow_origins=["*"]`；`uvicorn.run(host="0.0.0.0", port=3001)`；路由前缀 `/api` |
| `lambdas/api/handler.py` | 模块级 `boto3.client("stepfunctions"/"sts")`；`sys.path.insert` 后 `import local_store`；错误返回 `{"error": str(e)}` |
| `lambdas/orchestrator/handler.py` | 模块级 `boto3.client("cloudformation")`、`boto3.resource("dynamodb")`；`PHASE_STACKS` 中 P2=`mdr-detection`、P4=`mdr-response`；`update_phase_status` 使用 `SET phases.#phase`（`phases` 不存在时失败） |
| `lambdas/compliance/handler.py` | 模块级 5 个 boto3 客户端；只按 `event["action"]` 分派；但 API Gateway 以代理事件调用它（无 `action`），当前 `/compliance`、`/health`、`/report` 在生产会抛 `ValueError` |
| `infra/stacks/bootstrap_stack.py` | `Code.from_asset("lambdas/api")` 等三处；路由仅 `/auth`、`/deploy/{phase}`、`/status/all`、`/status/{phase}`、`/verify`、`/compliance`、`/health`、`/report`；CORS `ALL_ORIGINS` |
| `local_store.py` | `.mdr-state.json`，顶层 `{deploymentId: item}`，`threading.Lock`；`get_latest` 返回 dict 最后一个值 |
| `frontend/src/services/api.ts` | `API_BASE` 默认 `/api`（Vite 代理到 `localhost:3001`）；失败时读取 `err.error` 作为字符串 |
| `cleanup.py` | `STACKS_TO_DELETE` 含 `mdr-response`、`mdr-detection`，缺 `mdr-asr-orchestrator` |
| `tests/` | `test_api_handler.py` patch 不存在的 `dynamodb`；三份测试在导入 handler 时创建 boto3 客户端 |
| `cdk.json` | `"app": "python infra/app.py"`，在项目根目录执行，资产路径相对项目根 |

## Architecture

### 目标架构（Phase 6 完成后）

```mermaid
flowchart TB
    subgraph FE[React 前端]
        AM[Agent 模式: 对话 / Plan Card / Approval Card / 执行时间线]
        WZ[Phase 1–5 向导（保留，回退入口）]
    end
    FE -- Cognito JWT --> RT
    WZ -- Cognito JWT --> APIGW[API Gateway + API_Lambda / Compliance_Lambda]
    AM -- 审批操作 --> APPR[Approval API → Approval_Service]
    subgraph AC[Amazon Bedrock AgentCore]
        RT[Runtime: MDR_Agent (Strands, Python)]
        MEM[Memory: 仅短期, actorId+sessionId 隔离]
        GW[Gateway (MCP) + Inbound Cognito JWT]
        POL[Policy Engine: Cedar 默认拒绝]
        OBS[Observability: OTEL Trace]
    end
    RT --> MEM
    RT -- MCP + 用户/会话上下文 --> GW
    GW --> POL
    POL -- allow --> RTool[mdr-read-tools Lambda<br/>只读 Role]
    POL -- allow + approvalId --> CTool[mdr-change-tools Lambda<br/>部署 Role]
    POL -- allow + 两次审批 --> DTool[mdr-destructive-tools Lambda<br/>独立删除 Role]
    CTool --> APPR
    DTool --> APPR
    RTool & CTool & DTool --> CORE[mdr_core 共享业务包]
    APIGW --> CORE
    CORE --> EXEC[Step Functions + CloudFormation + AWS Service APIs<br/>MVP 同账户执行角色；多账户迭代经 AssumeRole]
    CORE --> REPO[(MDR-DeploymentState)]
    APPR --> AT[(MDR-AgentApprovals)]
```

关键边界：

1. 模型只能“请求”调用工具。认证（Cognito JWT）、授权（Cedar Policy）、审批校验（Approval_Service）都在 Agent 之外确定性执行。
2. Runtime 执行角色没有任何 AWS 服务的通用写权限，只能调用 Gateway。
3. 三个工具 Lambda 使用三个独立 IAM Role；删除 Role 与部署 Role 不共享。
4. `mdr_core` 是唯一的业务实现，被 Dev_Server、API/Orchestrator/Compliance Lambda 和三个工具 Lambda 共用。
5. 事实来源优先级：AWS 实时查询 > Repository（DynamoDB）> Step Functions/CloudFormation 记录 > Memory > 模型推断。

### Phase 0 架构

```mermaid
flowchart LR
    subgraph Entry[入口层（只做协议适配）]
        DS[dev_server.py<br/>FastAPI /api/*]
        AL[lambdas/api/handler.py]
        OL[lambdas/orchestrator/handler.py]
        CL[lambdas/compliance/handler.py]
    end
    subgraph Core[mdr_core]
        HTTP[http.router: 契约路由 + 校验 + Error_Envelope]
        SVC[services: auth/verify/deploy/checks/sns/cleanup/compliance/reports]
        AWS[aws.ClientFactory]
        REPO[repositories: base / local_json / dynamodb]
        SIM[local_mode 模拟器]
    end
    DS --> HTTP
    AL --> HTTP
    CL --> HTTP
    CL -. action 事件 .-> SVC
    OL --> SVC
    HTTP --> SVC
    SVC --> AWS
    SVC --> REPO
    SVC -. LOCAL_MODE .-> SIM
```

Dev_Server 与 Lambda 共用同一个 `mdr_core.http.router.dispatch(method, path, query, body, ctx)`。入口层只负责把 FastAPI `Request` 或 API Gateway 代理事件转换成 `HttpRequest`，再把 `HttpResponse` 序列化回去。

## Components and Interfaces

### 1. `mdr_core` 包结构（Phase 0）

```text
mdr_core/
├── __init__.py
├── config.py              # 读取环境变量：LOCAL_MODE、STATE_BACKEND、STATE_TABLE_NAME、MDR_STATE_FILE 等
├── context.py             # RequestContext（Correlation_Context 子集：requestId/sessionId/actorId/deploymentId/approvalId/executionArn）
├── errors.py              # ErrorCode 枚举、MdrError 异常族、to_error_envelope()
├── redaction.py           # AWS_Credential 字段/值移除（Req 13）
├── aws/
│   ├── __init__.py
│   └── client_factory.py  # AwsClientFactory，调用时创建客户端
├── repositories/
│   ├── __init__.py        # get_repository()：后端选择
│   ├── base.py            # Repository 抽象接口 + 数据模型
│   ├── local_json.py      # Local_Repository
│   └── dynamodb.py        # DynamoDB_Repository
├── contract/
│   ├── __init__.py
│   ├── api_contract.py    # API_Contract：路径/方法/请求 Schema/响应 Schema/目标 Lambda
│   └── validation.py      # 无第三方依赖的 JSON Schema 子集校验器
├── http/
│   ├── __init__.py
│   └── router.py          # dispatch()：路由匹配 → 校验 → 调用 service → Error_Envelope
├── services/
│   ├── __init__.py
│   ├── auth.py            # initialize_auth, verify_connection
│   ├── deploy.py          # deploy_phase（P1/P3 CFN、P2 直接 API、P4 官方 ASR）、vpc_flow_logs
│   ├── optional.py        # deploy_optional_item（s3_public_block/ebs_encryption/password_policy/access_analyzer）
│   ├── checks.py          # check_p1, check_p2, check_p3
│   ├── status.py          # get_status, get_status_all
│   ├── sns.py             # subscribe_email, send_test_notification
│   ├── cleanup.py         # cleanup_preflight, start_cleanup, cleanup_status, retry_cleanup, CLEANUP_STACKS
│   ├── compliance.py      # get_compliance_scores, run_health_checks, list_findings, get_remediation_history
│   └── reports.py         # generate_report
├── orchestration/
│   └── stack_ops.py       # CFN 堆栈决策（已存在/进行中/回滚）与 Step Functions 任务（deploy/check_status）
└── local_mode/
    └── simulator.py       # 迁移 dev_server.py 的 local_* 模拟结果
```

依赖约束：`mdr_core` 在 Lambda 运行时只依赖 Python 标准库和 Lambda 自带的 boto3/botocore，不引入 pydantic、jsonschema 等第三方包，避免 Phase 0 引入 Lambda 依赖打包（Docker bundling）。

迁移来源映射（行为以 `dev_server.py` 为准）：

| `mdr_core` 函数 | 来源 |
|---|---|
| `services.auth.initialize_auth` | `lambdas/api/handler.py::handle_auth` + `dev_server.local_auth` |
| `services.auth.verify_connection` | `handle_verify` + `local_verify` |
| `services.deploy.deploy_phase` | `dev_server.cloud_deploy_phase`（P1/P3 CFN、P1 后置 Flow Logs） |
| `services.deploy.deploy_p2_direct` | `_cloud_deploy_p2_direct` |
| `services.deploy.deploy_p4_official_asr` | `_cloud_deploy_p4_official_asr` |
| `services.deploy.ensure_vpc_flow_logs` | `_cloud_create_vpc_flow_logs` |
| `services.optional.deploy_optional_item` | `_cloud_deploy_optional_item` |
| `services.checks.check_p1/p2/p3` | `cloud_check_p1/p2/p3`、`local_check_p1` |
| `services.sns.*` | `dev_server.sns_subscribe`、`sns_test` |
| `services.cleanup.*` | `_cloud_cleanup_preflight`、`_cloud_cleanup_worker`、`cleanup_retry._retry_worker`、`_empty_s3_bucket`、`_delete_s3_bucket`、`_cleanup_asr_log_groups` |
| `services.compliance.*` | `lambdas/compliance/handler.py`、`dev_server.findings`、`remediation_history` |
| `services.reports.generate_report` | `compliance.generate_report` |
| `orchestration.stack_ops.build_cfn_params` | `lambdas/orchestrator/handler.py::build_cfn_params`（P2/P4 映射废弃，保留 P1/P3） |

### 2. 服务函数约定

每个 service 函数签名统一为：

```python
def deploy_phase(
    req: DeployPhaseRequest,
    *,
    ctx: RequestContext,
    repo: Repository,
    aws: AwsClientFactory,
    settings: Settings,
) -> DeployPhaseResult:
    ...
```

- 输入是已校验的数据类；输出是可 JSON 序列化的数据类或 `dict`。
- 失败时抛出 `MdrError` 子类（带 `ErrorCode` 和安全的中文 `message`），不返回包含异常原文的字典。
- `settings.local_mode` 为真时，service 委托 `local_mode.simulator`，不访问 `aws`（`aws` 在 LOCAL_MODE 下注入为 `ForbiddenClientFactory`，任何调用都抛出断言错误，测试可据此验证 Req 2.8）。
- 长时间运行操作（P4 ASR 约 15–20 分钟、清理）在 Dev_Server 中仍用后台线程；service 本身是同步函数，线程由入口层创建。状态写入 Repository，而不是模块变量。

P2 幂等（Req 2.4）的结果结构：

```python
@dataclass
class ComponentResult:
    component: Literal["guardduty", "securityhub", "standards"]
    action: Literal["created", "updated", "skipped", "failed"]
    detail: str            # 安全描述，不含异常原文
    resourceId: str | None # 例如 DetectorId

@dataclass
class DeployPhaseResult:
    phase: Literal["p1", "p2", "p3", "p4"]
    status: Literal["done", "running", "failed"]
    stackName: str | None
    skipped: bool = False
    resumed: bool = False
    components: list[ComponentResult] = field(default_factory=list)
    results: list[str] = field(default_factory=list)  # 兼容前端现有字符串列表
```

P2 决策表（与 `_cloud_deploy_p2_direct` 一致）：

| 组件 | 当前状态 | 动作 | `action` |
|---|---|---|---|
| GuardDuty | 无 detector | `create_detector(Enable=True, FindingPublishingFrequency=freq)` | `created` |
| GuardDuty | 有 detector | `update_detector(DetectorId, FindingPublishingFrequency=freq)` | `updated` |
| Security Hub | `describe_hub` 成功 | 不调用 enable | `skipped` |
| Security Hub | 未启用 | `enable_security_hub(EnableDefaultStandards=False)`；若报 already subscribed 视为 `skipped` | `created` / `skipped` |
| 标准 | 请求的 ARN 全部已订阅 | 不调用 | `skipped` |
| 标准 | 存在未订阅 ARN | `batch_enable_standards(仅差集)` | `updated` |

已启用服务的结果约定（Req 2.10）：GuardDuty 已有 detector 时不调用 `create_detector`，只调用 `update_detector`，结果为 `updated`；Security Hub 已启用时不调用 `enable_security_hub`，结果为 `skipped`，若存在未订阅标准差集则对 `standards` 组件记为 `updated`。前端兼容的 `results` 字符串列表同步写入“已存在，已跳过”或“已存在，已更新配置”。

区域取请求上下文中的 `region`（Phase 0 兼容：缺省时取 ClientFactory 的会话区域，再缺省 `us-east-1`）。

P4 ASR 决策（与 `_cloud_deploy_p4_official_asr` 一致）抽成纯函数，便于属性测试：

```python
ASR_STACK_NAME = "mdr-asr-orchestrator"
ASR_TEMPLATE_URL = ("https://solutions-reference.s3.amazonaws.com/"
                    "automated-security-response-on-aws/latest/aws-sharr-deploy.template")

def decide_stack_action(existing_status: str | None) -> Literal["skip", "wait", "recreate", "create"]:
    if existing_status in ("CREATE_COMPLETE", "UPDATE_COMPLETE"):
        return "skip"
    if existing_status and existing_status.endswith("_IN_PROGRESS"):
        return "wait"
    if existing_status in ("ROLLBACK_COMPLETE", "DELETE_COMPLETE"):
        return "recreate"
    return "create"
```

P1/P3 复用同一决策函数（P1/P3 当前对 `_IN_PROGRESS` 直接尝试 create；统一为 `wait` 属于行为收敛，在任务中以测试锁定并注明）。P1 在 `skip` 或 `create` 成功后都调用 `ensure_vpc_flow_logs`（Req 2.6）。

### 3. Repository（Req 3）

```python
# mdr_core/repositories/base.py
from abc import ABC, abstractmethod
from typing import Literal, TypedDict

PhaseKey = Literal["p1", "p2", "p3", "p4", "p5"]
PhaseStatus = Literal["pending", "running", "done", "failed"]

class DeploymentRecord(TypedDict, total=False):
    deploymentId: str          # deploy-{accountId}-{region}
    accountId: str
    region: str
    externalId: str
    status: str                # authorizing / connected / ...
    phases: dict[str, str]
    createdAt: str             # ISO 8601，首次创建时写入，之后不变
    updatedAt: str

class CleanupJob(TypedDict, total=False):
    jobId: str                 # Phase 0 固定为 "cleanup"
    inProgress: bool
    done: bool
    startTime: float | None
    results: list[dict]        # {"stack": str, "status": str, "errorCode"?: str}

class Repository(ABC):
    @abstractmethod
    def create_deployment(self, record: DeploymentRecord) -> DeploymentRecord: ...
    @abstractmethod
    def put_deployment(self, record: DeploymentRecord) -> None: ...          # upsert，保留已有 createdAt
    @abstractmethod
    def get_deployment(self, deployment_id: str) -> DeploymentRecord | None: ...
    @abstractmethod
    def get_latest_deployment(self) -> DeploymentRecord | None: ...
    @abstractmethod
    def update_phase(self, deployment_id: str, phase: str, status: str) -> None: ...   # 记录不存在时创建
    @abstractmethod
    def update_status(self, deployment_id: str, status: str) -> None: ...             # 记录不存在时忽略
    @abstractmethod
    def list_phase_statuses(self, deployment_id: str) -> dict[str, str]: ...
    @abstractmethod
    def get_cleanup_job(self, job_id: str = "cleanup") -> CleanupJob | None: ...
    @abstractmethod
    def put_cleanup_job(self, job: CleanupJob) -> None: ...
    @abstractmethod
    def clear_deployments(self) -> None: ...      # 对应 local_store.clear()，供 resetState 使用
```

语义统一（两个实现都必须满足，契约测试共用）：

- `update_phase` 对不存在的记录创建 `{deploymentId, phases: {phase: status}}`（与 `local_store.update_phase` 一致）；`update_status` 对不存在的记录不做任何事（与 `local_store.update_status` 一致）。空 `deploymentId` 时两者均为空操作。
- `get_latest_deployment` 返回 `createdAt` 最大的记录；`createdAt` 相同时按 `deploymentId` 字典序取最大。Local_Repository 读取旧文件中缺 `createdAt` 的记录时，按文件内顺序为其补一个递增的虚拟序号，结果等同 `local_store.get_latest`。
- 时间来源通过注入的 `clock` 获取，测试中使用单调递增的假时钟，保证两个实现可对比。

**Local_Repository**（`local_json.py`）：

- 文件路径：`MDR_STATE_FILE` 环境变量，缺省为项目根 `.mdr-state.json`（与 `local_store._STATE_FILE` 相同）。
- 文件格式：顶层保持 `{deploymentId: record}`，与 `local_store.py` 兼容；清理任务写在保留键 `"_jobs"` 下（`{"_jobs": {"cleanup": {...}}}`）。以 `_` 开头的顶层键不是部署记录，所有部署查询都会过滤掉它们。部署 ID 形如 `deploy-…`，不会冲突。
- 并发：实例级 `threading.Lock`；写入采用“写临时文件 + `os.replace`”避免半写文件。读取到损坏 JSON 时返回空状态（与 `local_store._load` 一致）。
- `LOCAL_MODE` 下 Dev_Server 改用 Local_Repository，状态从“重启即丢失的内存”变为“持久化到文件”。这是可见行为变化，测试通过 `MDR_STATE_FILE=tmp_path/...` 隔离。

**DynamoDB_Repository**（`dynamodb.py`）：

- 表：`MDR-DeploymentState`（`STATE_TABLE_NAME`），分区键 `deploymentId`。
- 清理任务使用 `deploymentId = "_job#cleanup"`，带 `recordType = "CLEANUP_JOB"`；部署查询过滤 `_` 前缀。
- `update_phase`：先执行 `SET phases.#p = :s, updatedAt = :now` 并带 `ConditionExpression=attribute_exists(phases)`；若 `ConditionalCheckFailedException`，再执行 `SET phases = if_not_exists(phases, :m), deploymentId = :id ...` 写入 `{phase: status}` 映射。修复当前 Orchestrator 在 `phases` 缺失时失败的问题。
- `update_status`：`ConditionExpression=attribute_exists(deploymentId)`，条件失败视为空操作。
- `get_latest_deployment`：分页 `Scan` 后在内存取最大值。表规模为单租户少量记录，Phase 0 可接受；Phase 1 若需要再加 GSI。
- 序列化：DynamoDB 返回的 `Decimal` 在边界转换为 `int`/`float`，保证两实现返回值结构一致。

**后端选择**（Req 3.4）：

```python
def select_backend(env: Mapping[str, str]) -> Literal["local", "dynamodb"]:
    local_mode = env.get("LOCAL_MODE", "true").lower() != "false"
    backend = env.get("STATE_BACKEND", "").lower()
    if backend == "local" or local_mode:
        return "local"
    if backend == "dynamodb":
        return "dynamodb"
    # 未显式设置：在 Lambda（存在 AWS_LAMBDA_FUNCTION_NAME）中拒绝隐式回退到本地文件
    if env.get("AWS_LAMBDA_FUNCTION_NAME"):
        raise ConfigError("STATE_BACKEND must be 'dynamodb' in Lambda")
    return "local"
```

注意 `LOCAL_MODE` 缺省为 true（沿用 `dev_server.py`）。Lambda 环境变量中必须显式设置 `LOCAL_MODE=false` 与 `STATE_BACKEND=dynamodb`（见第 5 节），避免生产写入本地文件（C6）。

**Lambda 中的 DynamoDB 强制与失败处理**（Req 3.7、3.8）：

- 当存在 `AWS_LAMBDA_FUNCTION_NAME`、`STATE_BACKEND=dynamodb` 且 `LOCAL_MODE=false` 时，`get_repository()` 只构造 DynamoDB_Repository，代码路径中不引用 Local_Repository（不导入 `local_json`，也不读取 `MDR_STATE_FILE`）。
- DynamoDB_Repository 初始化失败（缺 `STATE_TABLE_NAME`、表不存在、`describe_table`/首次访问报错）或运行时访问失败（`ClientError`、`EndpointConnectionError`、`ConditionalCheckFailedException` 之外的错误）时，抛出 `RepositoryUnavailableError(MdrError)`。入口层用 `to_error_envelope` 返回：`ClientError` 映射 `AWS_CALL_FAILED`（502，`details.awsErrorCode`），配置缺失映射 `INTERNAL_ERROR`（500）。
- 失败后不重试本地文件、不写内存缓存、不返回部分成功的状态。`get_runtime()` 的模块级缓存只缓存成功构造的 Repository；构造失败不缓存，下一次调用重新尝试 DynamoDB。

### 4. AWS Client Factory（Req 2.7、6.2，C8、C12）

```python
class AwsClientFactory:
    def __init__(self, credential_provider: CredentialProvider, default_region: str | None):
        self._provider = credential_provider
        self._default_region = default_region

    def client(self, service: str, *, region: str | None = None):
        import boto3
        creds = self._provider.get()            # 每次调用时取凭证
        return boto3.session.Session(**creds.as_session_kwargs()).client(
            service, region_name=region or self._default_region
        )
```

- `DefaultCredentialProvider`（Phase 0）：使用运行环境默认凭证链，保持当前行为（Dev_Server 用本地凭证，Lambda 用执行角色）。
- `AssumeRoleCredentialProvider`（Phase 1 实现并测试，单账户 MVP 不启用，多账户迭代启用；用户决策 D3）：按 `deploymentId` 解析目标账户 `MDR-CrossAccount-Role` 与 `externalId`，调用 STS AssumeRole（`DurationSeconds=900`），凭证只保存在本次工具执行的局部对象中，不写日志、Repository 或返回值。
- 任何模块都不在导入时调用 `boto3.client`/`boto3.resource`。三个 Lambda handler 在 `lambda_handler` 内部通过 `get_runtime()`（带模块级缓存的惰性构造）获取 factory 与 repository，既满足导入不依赖区域，又保留 Lambda 容器复用的性能。

### 5. Lambda 打包修复（Req 4，C6）

当前 `Code.from_asset("lambdas/api")` 只打包该目录，`local_store.py` 与未来的 `mdr_core` 都不在资产中。设计改为：三个 Lambda 共用一个以项目根为源、按白名单过滤的资产，handler 使用包路径。

```python
# infra/stacks/bootstrap_stack.py（示意）
from pathlib import Path
from aws_cdk import IgnoreMode

PROJECT_ROOT = Path(__file__).resolve().parents[2]

def _lambda_code() -> lambda_.Code:
    return lambda_.Code.from_asset(
        str(PROJECT_ROOT),
        ignore_mode=IgnoreMode.GLOB,
        exclude=[
            "**",                      # 默认全部排除
            "!mdr_core", "!mdr_core/**",
            "!lambdas", "!lambdas/**",
            "**/__pycache__/**", "**/*.pyc", "**/tests/**",
        ],
    )

self.api_lambda = lambda_.Function(
    self, "ApiHandler",
    handler="lambdas.api.handler.lambda_handler",
    code=_lambda_code(),
    environment={
        "LOCAL_MODE": "false",
        "STATE_BACKEND": "dynamodb",
        "STATE_TABLE_NAME": self.state_table.table_name,   # 表定义 table_name="MDR-DeploymentState"
        "TEMPLATES_BUCKET": self.templates_bucket.bucket_name,
    },
    ...
)
```

- 三个 Lambda 共用同一个 `_common_state_env()` 返回 `LOCAL_MODE=false`、`STATE_BACKEND=dynamodb`、`STATE_TABLE_NAME`，再各自合并专有变量，保证三者一致（Req 4.3、4.5）。`STATE_TABLE_NAME` 的值必须是 `MDR-DeploymentState`：`state_table` 以 `table_name="MDR-DeploymentState"` 显式命名，CDK assertions 检查三个函数的该环境变量解析到同一表名。
- Orchestrator 与 Compliance Lambda 同样使用 `_lambda_code()`，handler 分别为 `lambdas.orchestrator.handler.lambda_handler`、`lambdas.compliance.handler.lambda_handler`。Compliance Lambda 当前没有这些环境变量，本次改为与另外两个 Lambda 一样设置（Req 4.3、4.5）。Phase 0 不扩大 IAM（C10），Compliance Lambda 不新增表权限；若其 HTTP 路由在生产读取状态时缺少权限，按 Req 3.8 返回 `AWS_CALL_FAILED` 的 Error_Envelope，不回退本地文件，权限在 Phase 1 角色拆分时补齐。
- 资产不包含 `templates/`。P1/P3 在 Lambda 中仍按当前 Orchestrator 方式从 `TEMPLATES_BUCKET` 的 `TemplateURL` 部署；Dev_Server 继续读本地模板文件。两者通过 `TemplateSource` 抽象统一（`LocalFileTemplateSource` / `S3TemplateSource`）。
- `lambdas/api/handler.py` 删除 `sys.path.insert` 与 `import local_store`，改为 `from mdr_core.http.router import dispatch`（Req 4.2）。根目录 `local_store.py` 保留为向后兼容薄封装（内部委托 Local_Repository），并标注废弃；`cleanup.py` 之外无其他引用后可删除。
- 若 CDK 的 GLOB 取反排除在当前 CDK 版本行为不符合预期，备选方案是在 `infra/app.py` synth 前把 `mdr_core/` 与 `lambdas/` 复制到 `build/lambda_asset/` 再 `from_asset`。验收由 Req 4.4 的 synth 检查决定，二者择一。
- 验证（Req 4.4）：`tests/infra/test_lambda_asset.py` 运行 `cdk synth`（或直接实例化 `App` + `Template.from_stack`），解析 `cdk.out/*.assets.json` 找到 Lambda 资产目录，断言存在 `mdr_core/__init__.py`、`lambdas/api/handler.py`，且不存在 `.mdr-state.json`、`frontend/`、`node_modules/`、`.env`。

### 6. API_Contract 与 Error_Envelope（Req 5，C9）

**契约来源**：`mdr_core/contract/api_contract.py` 是唯一事实来源，路径不含 `/api` 前缀（前缀是 Dev_Server 挂载点，对应前端 `API_BASE`）。

```python
@dataclass(frozen=True)
class Route:
    method: Literal["GET", "POST"]
    path: str                     # 例如 "/deploy/{phase}"
    operation: str                # service 函数名
    request_schema: dict | None   # JSON Schema 子集，additionalProperties: False
    response_schema: dict
    target: Literal["api", "compliance"]
    auth: Literal["cognito", "none"]
    risk: Literal["READ", "CHANGE", "DESTRUCTIVE"]

API_CONTRACT: tuple[Route, ...] = (...)
```

契约路由表（来自 `frontend/src/services/api.ts`）：

| 方法 | 路径 | operation | 目标 Lambda | 认证 | 风险 |
|---|---|---|---|---|---|
| POST | `/auth` | initialize_auth | api | none（现状，见 C11） | CHANGE |
| POST | `/verify` | verify_connection | api | cognito | READ |
| POST | `/deploy/optional` | deploy_optional_item | api | cognito | CHANGE |
| POST | `/deploy/{phase}` | deploy_phase（phase ∈ p1–p4） | api | cognito | CHANGE |
| GET | `/status/all` | get_status_all | api | cognito | READ |
| GET | `/status/{phase}` | get_status | api | cognito | READ |
| GET | `/check/p1` `/check/p2` `/check/p3` | check_p1/p2/p3 | api | cognito | READ |
| GET | `/compliance` | get_compliance_scores | compliance | cognito | READ |
| GET | `/health` | run_health_checks | compliance | cognito | READ |
| GET | `/findings` | list_findings | compliance | cognito | READ |
| GET | `/remediation-history` | get_remediation_history | compliance | cognito | READ |
| POST | `/report` | generate_report | compliance | cognito | READ |
| POST | `/sns/subscribe` | subscribe_email | api | cognito | CHANGE |
| POST | `/sns/test` | send_test_notification | api | cognito | CHANGE |
| GET | `/cleanup/preflight` | cleanup_preflight | api | cognito | READ |
| POST | `/cleanup` | start_cleanup | api | cognito | DESTRUCTIVE |
| GET | `/cleanup/status` | cleanup_status | api | cognito | READ |
| POST | `/cleanup/retry` | retry_cleanup | api | cognito | DESTRUCTIVE |

路由匹配规则：静态路径优先于参数路径（`/deploy/optional` 先于 `/deploy/{phase}`，`/status/all` 先于 `/status/{phase}`）。

请求 Schema 示例：

```python
DEPLOY_PHASE_REQUEST = {
    "type": "object",
    "additionalProperties": False,
    "required": ["deploymentId"],
    "properties": {
        "deploymentId": {"type": "string", "pattern": r"^deploy-\d{12}-[a-z]{2}(-gov)?-[a-z]+-\d$"},
        "params": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "guardduty_frequency": {"type": "string", "enum": ["15", "360"]},
                "fsbp": {"type": "string", "enum": ["true", "false"]},
                "cis": {"type": "string", "enum": ["true", "false"]},
                "pci": {"type": "string", "enum": ["true", "false"]},
                "email": {"type": "string", "format": "email", "maxLength": 254},
                "playbooks": {"type": "string", "maxLength": 200},
                "auto_mode": {"type": "string", "enum": ["auto", "manual"]},
            },
        },
    },
}
AUTH_REQUEST = {
    "type": "object", "additionalProperties": False, "required": ["accountId", "region"],
    "properties": {
        "accountId": {"type": "string", "pattern": r"^\d{12}$"},
        "region": {"type": "string", "pattern": r"^[a-z]{2}(-gov)?-[a-z]+-\d$"},
    },
}
```

`params` 的精确字段以实施时 `frontend/src/pages/Phase*Page.tsx` 实际发送内容为准，任务中先抓取实际请求体再定稿，防止 `additionalProperties: False` 误拒现有前端请求。

**校验器**：`contract/validation.py` 实现 JSON Schema 子集（`type`、`required`、`properties`、`additionalProperties`、`enum`、`pattern`、`maxLength`、`minLength`、`format: email`、`items`、`maxItems`）。校验在 `router.dispatch` 中、调用 service 之前执行（Req 5.6）。

**错误码**（Req 5.5）：

```python
class ErrorCode(str, Enum):
    VALIDATION_FAILED = "VALIDATION_FAILED"                         # 400
    UNAUTHENTICATED = "UNAUTHENTICATED"                             # 401
    UNAUTHORIZED = "UNAUTHORIZED"                                   # 403
    NOT_FOUND = "NOT_FOUND"                                         # 404
    CONFLICT = "CONFLICT"                                           # 409，例如清理已在进行
    OPERATION_DISABLED = "OPERATION_DISABLED"                       # 403，功能开关关闭
    AWS_CALL_FAILED = "AWS_CALL_FAILED"                             # 502
    TARGET_ACCOUNT_ACCESS_FAILED = "TARGET_ACCOUNT_ACCESS_FAILED"   # 403
    INTERNAL_ERROR = "INTERNAL_ERROR"                               # 500
```

**Error_Envelope**（Req 5.4）：

```json
{
  "code": "AWS_CALL_FAILED",
  "message": "部署 Phase 2 时调用 AWS 服务失败，请查看服务端日志。",
  "requestId": "8f0c…",
  "error": "部署 Phase 2 时调用 AWS 服务失败，请查看服务端日志。",
  "details": {"awsErrorCode": "AccessDeniedException", "phase": "p2"}
}
```

- `error` 是兼容字段，值等于 `message`，使现有前端 `throw new Error(err.error)` 不需改动；Phase 4 前端改造时移除。
- `details` 可选，只允许白名单键（`awsErrorCode`、`phase`、`field`、`stackName`、`component`），值必须是枚举或经校验的标识符。`awsErrorCode` 取 `ClientError.response["Error"]["Code"]`（如 `AccessDenied`），不取 `Message`。
- 转换函数 `to_error_envelope(exc, request_id)`：`MdrError` 使用其预定义 `code/message`；`botocore.exceptions.ClientError` 按下方“目标账户访问失败判定”决定映射为 `TARGET_ACCOUNT_ACCESS_FAILED` 或 `AWS_CALL_FAILED`；其他异常映射为 `INTERNAL_ERROR`。异常原文和堆栈只经 `redaction.redact()` 后写入服务端日志，不进入响应。

**目标账户访问失败判定**（Req 5.8）：

```python
TARGET_ACCESS_DENIED_CODES = {
    "AccessDenied", "AccessDeniedException", "UnauthorizedOperation",
    "UnrecognizedClientException", "InvalidClientTokenId", "ExpiredToken",
    "AuthorizationError", "AuthFailure",
}

def classify_client_error(err: ClientError, *, origin: CallOrigin) -> ErrorCode:
    code = err.response.get("Error", {}).get("Code", "")
    if origin.operation == "sts:AssumeRole":
        return ErrorCode.TARGET_ACCOUNT_ACCESS_FAILED          # AssumeRole 的任何失败
    if origin.target_account and code in TARGET_ACCESS_DENIED_CODES:
        return ErrorCode.TARGET_ACCOUNT_ACCESS_FAILED          # 跨账户权限不足
    return ErrorCode.AWS_CALL_FAILED
```

- `CallOrigin` 由 AwsClientFactory 在创建客户端时附加（botocore 事件钩子 `before-call` 记录 `service:operation`，客户端对象带 `target_account` 标记）。`target_account=True` 表示客户端使用面向 Target_Account 的凭证：Phase 0 为 `verify_connection` 中 AssumeRole 返回的临时凭证，Phase 1 起为 `AssumeRoleCredentialProvider` 创建的全部客户端。
- 平台自身资源（`MDR-DeploymentState`、Step Functions、模板桶）的权限错误仍为 `AWS_CALL_FAILED`，避免把平台配置问题误报为客户账户问题。
- Phase 0 云端模式的 Dev_Server 仍使用本地默认凭证直接访问账户（C12），这类客户端标记为 `target_account=True`，因为它们访问的就是目标账户。
- 成功响应中的非致命失败（如 P2 `results` 里的 `"GuardDuty: 失败 - {e}"`、清理结果中的 `error: str(e)`）同样改为 `errorCode` + 安全描述。

**CORS 响应头**：Lambda 的 `response()` 不再写死 `Access-Control-Allow-Origin: *`，改为按 `ALLOWED_ORIGINS` 环境变量回显匹配的 Origin。API Gateway 预检 CORS 的收紧放在 Phase 2（C11），Phase 0 仅保证 Lambda 层代码支持配置。

**Bootstrap_Stack 路由生成**（Req 5.2）：由 `API_CONTRACT` 驱动循环生成，避免手写遗漏：

```python
from mdr_core.contract.api_contract import API_CONTRACT

integrations = {"api": apigw.LambdaIntegration(self.api_lambda),
                "compliance": apigw.LambdaIntegration(self.compliance_lambda)}
for route in API_CONTRACT:
    resource = _ensure_resource(self.api.root, route.path)   # 按 "/" 分段 get_resource or add_resource
    kwargs = {}
    if route.auth == "cognito":
        kwargs = dict(authorizer=authorizer, authorization_type=apigw.AuthorizationType.COGNITO)
    resource.add_method(route.method, integrations[route.target], **kwargs)
```

`infra/app.py` 需要能导入 `mdr_core`：CDK 在项目根执行 `python infra/app.py`，在 `app.py` 中把项目根加入 `sys.path`（仅 CDK 合成进程，不进入 Lambda 资产），或在 `pyproject.toml` 中将项目以可编辑方式安装到 `.venv`。设计选择后者（`pip install -e .`），`pyproject.toml` 增加 `[project]` 与包声明。

**Compliance_Lambda 双入口**：handler 判断事件形状。含 `httpMethod` 时走 `router.dispatch`（修复当前代理事件缺 `action` 抛 `ValueError` 的问题）；含 `action` 时保持现有 action 分派，供 Step Functions 或直接调用。

**生产中的高风险路由**：Phase 0 在 CDK 中定义 `/cleanup`、`/cleanup/retry` 路由以满足契约一致，但 Lambda 中受 `MDR_ENABLE_DESTRUCTIVE_API` 开关控制，CDK 中设为 `"false"`，调用返回 `OPERATION_DISABLED`。原因：Lambda 30 秒超时无法承载清理流程，且这两个路由在 Phase 5 前没有审批保护。Dev_Server 本地默认开启该开关以保持向导流程（Req 6.5）。Phase 0 不扩大任何 IAM 权限（C10），新增路由在生产缺少的权限（SNS、Access Analyzer 等）会表现为 `AWS_CALL_FAILED`，这是已记录的限制，由 Phase 1 的工具角色拆分解决。

### 7. Dev_Server 改造（Req 2.2、5.3、7.3、7.4）

```python
# dev_server.py（示意）
settings = Settings.from_env()
runtime = build_runtime(settings)        # repo + client factory + simulator

app = FastAPI(title="MDR Tool Local Dev Server")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,      # 默认 ["http://localhost:5173"]
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)

for route in API_CONTRACT:
    app.add_api_route(f"/api{route.path}", make_endpoint(route, runtime), methods=[route.method])

if __name__ == "__main__":
    uvicorn.run(app, host=settings.dev_host, port=settings.dev_port)
```

- `MDR_DEV_HOST` 缺省 `127.0.0.1`，只有显式设置才绑定其他地址；非回环地址时启动日志打印警告。
- `MDR_ALLOWED_ORIGINS` 为逗号分隔列表，缺省 `http://localhost:5173`；不接受 `*`（配置为 `*` 时启动失败）。
- 路由只由 `API_CONTRACT` 生成（Req 5.3）。`make_endpoint` 把 FastAPI 请求转换成 `HttpRequest`，调用 `dispatch`，把 `HttpResponse` 转为 `JSONResponse`。
- P4 与清理的后台线程保留，但线程函数改为调用 `mdr_core.services`，并通过 Repository 读写状态。
- 启动日志中的 `get_caller_identity` 只打印账户 ID，不打印 ARN 之外的任何凭证信息（保持现状）。

### 8. 测试修复与 Phase 0 测试结构（Req 6）

```text
tests/
├── conftest.py                 # 清除 AWS_* 环境变量；MDR_STATE_FILE 指向 tmp_path；固定假时钟
├── unit/
│   ├── test_errors.py          # Error_Envelope、错误映射
│   ├── test_redaction.py
│   ├── test_validation.py
│   ├── test_backend_selection.py
│   ├── test_deploy_p2.py       # stub GuardDuty/SecurityHub
│   ├── test_deploy_stack_decision.py
│   ├── test_vpc_flow_logs.py   # moto ec2/logs/iam
│   ├── test_checks.py / test_sns.py / test_cleanup.py / test_compliance.py
├── contract/
│   ├── test_repository_contract.py   # 参数化：LocalJson / DynamoDB(moto)
│   ├── test_api_contract.py          # Dev_Server 路由集 = CDK 路由集 = API_CONTRACT
│   └── test_local_store_compat.py
├── infra/
│   └── test_lambda_asset.py
├── smoke/
│   └── test_dev_server_local_mode.py # FastAPI TestClient，LOCAL_MODE
├── test_api_handler.py          # 改写：不再 patch dynamodb，注入 Local_Repository
├── test_compliance.py
└── test_orchestrator.py
```

- 导入不依赖区域（Req 6.2）：`conftest.py` 在会话开始时删除 `AWS_DEFAULT_REGION`、`AWS_REGION`、`AWS_PROFILE`、凭证变量，并设置 `AWS_CONFIG_FILE=/dev/null`、`AWS_SHARED_CREDENTIALS_FILE=/dev/null`。需要 moto 的测试在 fixture 内局部设置区域与假凭证。另有一个测试在子进程中 `import` 全部 handler 模块并断言无 `NoRegionError`。
- `test_api_handler.py`：移除 `patch("lambdas.api.handler.dynamodb")`，通过 `get_runtime` 的注入点替换为 Local_Repository（tmp 文件）和 stub ClientFactory。
- 属性测试使用 Hypothesis（加入 `requirements-dev.txt`），每个属性至少 100 次迭代（`@settings(max_examples=100)`；DynamoDB/moto 的模型测试可设 `deadline=None`）。
- 冒烟测试（Req 6.5）：LOCAL_MODE 下用 `TestClient` 依次调用 `/api/auth`、`/api/verify`、`/api/deploy/p1`–`/api/deploy/p4`、`/api/status/all`、`/api/check/p1`–`/api/check/p3`，断言状态码与前端依赖字段存在。

### 9. Phase 0 开发环境与基线（Req 1）

- `git init` 后首个提交为当前全部受控文件快照（`.gitignore` 先补全 `.venv/`、`.mdr-state.json`、`cdk.out/`、`node_modules/`、`.env`）。
- `requirements-dev.txt` 固定版本（`==`），包含：`pytest`、`hypothesis`、`moto[dynamodb,sts,cloudformation,ec2,logs,iam,sns,s3,guardduty,securityhub]`、`boto3`、`botocore`、`fastapi`、`uvicorn`、`httpx`（TestClient 依赖），并 `-r requirements.txt` 引入 CDK 依赖。具体版本在执行时以安装结果锁定。
- 基线记录 `docs/baseline/phase0-baseline.md`：记录 `pytest`（通过/失败/错误数与失败原因）、`npm run lint`、`npm run build`（含 `tsc -b`）、`cdk synth` 的结果与时间。
- 基线失败处理（Req 1.6–1.8）：
  - 四项按固定顺序执行：`pytest` → `npm run lint` → `npm run build` → `cdk synth`。每项单独捕获退出码与日志尾部，任一项失败不阻止后续项执行（命令之间用 `;` 而不是 `&&`）。
  - `pytest` 使用 `-rfE --junitxml=build/baseline/pytest.xml`，从 JUnit 结果逐条列出每个失败和错误用例（节点 ID、异常类型、一行原因）。lint/build/synth 的失败同样逐项列出（规则或错误位置）。
  - 每个失败项标注“推迟到 Requirement 6 任务修复”，基线阶段不修改业务代码或测试来消除失败。
- Phase 0 允许的命令仅限本地测试、本地构建和 `cdk synth`。任何 `cdk deploy`、`agentcore deploy`、模型调用或真实账户写入都需停下请求用户确认（Req 7.1、7.2）。
- 确认未获批准时的处理（Req 7.5）：用户拒绝或未响应时，当前任务标记为“已终止（未获确认）”并结束，不改用 LOCAL_MODE 模拟、`--dry-run`、其他账户或其他替代命令完成同一目标，也不把该任务记为完成。后续任务若依赖该任务的结果，同样停止并报告依赖未满足。

### 10. Phase 1：确定性工具层（架构）

```text
tools/
├── catalog.py            # ToolSpec 注册表：name / risk / input_schema / output_schema / handler
├── schemas/*.json        # 每个工具的严格 Schema（additionalProperties: false）
├── read/handler.py       # mdr-read-tools Lambda 入口
├── change/handler.py     # mdr-change-tools Lambda 入口
└── destructive/handler.py
```

- 工具清单与风险等级按计划书 4.2 节：READ（`get_deployment_status`、`check_prerequisites`、`check_detection_status`、`check_routing_status`、`get_compliance_scores`、`get_health_checks`、`list_security_findings`、`get_remediation_history`、`get_stack_failure_summary`、`estimate_plan_changes`、`generate_delivery_report`）；CHANGE（`initialize_target_account`、`deploy_phase`、`deploy_optional_control`、`subscribe_notification_email`、`send_test_notification`、`retry_failed_deployment`）；DESTRUCTIVE（`cleanup_mdr_resources`、`delete_failed_stack`、`reset_deployment_state`、`enable_automatic_remediation`）。
- 每个 ToolSpec 恰好一个 `risk`，并注册到与 `risk` 对应的唯一 Gateway_Target（Policy 以 Target 判定风险，见 §11）。CHANGE/DESTRUCTIVE 的 Schema 强制 `deploymentId`、`idempotencyKey`（UUID）、`approvalId` 字段，DESTRUCTIVE 另强制 `confirmApprovalId`。
- 输入校验分两层：Schema 校验；再做语义允许列表校验，`deploymentId` 必须在调用者可管理集合内（Req 9.9），账户 ID 必须等于 `deploymentId` 绑定的账户，区域必须在 `ALLOWED_REGIONS`，堆栈名必须在 `MDR_STACKS` 常量中，邮箱必须匹配格式且在审批参数中。Schema 中不存在 service/action、ARN、URL、脚本类字段，因此无法传入。
- `generate_delivery_report` 归为 READ（Req 8.10，D5）：`compliance.generate_report` 只读取状态并生成报告，不写 AWS 资源。
- 执行流程：`validate → authorize_approval（CHANGE/DESTRUCTIVE）→ CredentialProvider 取凭证（MVP：工具 Lambda 执行角色；多账户：AssumeRole，单次执行）→ mdr_core service → redact → audit → 返回`。
- 审计记录写入 `MDR-AgentAudit`（或 CloudWatch 结构化日志），字段：`timestamp`、`toolName`、`risk`、`requestId`、`sessionId`、`actorId`、`deploymentId`、`approvalId`、`argumentsHash`、`outcome`、`errorCode`、`durationMs`。
- 三个 Lambda、三个 IAM Role：读 Role 只含 Describe/List/Get；变更 Role 含部署相关动作并限定 `mdr-*` 资源与目标账户集合；删除 Role 只含 `cloudformation:DeleteStack`（`mdr-*`）、受限的 S3/Logs 删除动作，不与变更 Role 共享。单账户 MVP 中三者都不含 `sts:AssumeRole`，直接以各自执行角色操作本账户资源（D3）；多账户迭代时再加入 `sts:AssumeRole`，资源限定为允许账户列表中的 `MDR-CrossAccount-Role`，替代当前 `arn:aws:iam::*:role/...`（C10）。
- 清理逻辑并入 `cleanup_mdr_resources`，堆栈清单统一为 `mdr_core.services.cleanup.CLEANUP_STACKS`（`mdr-asr-orchestrator`、`mdr-routing`、`mdr-foundation`、`MDR-CrossAccount-Role`），`cleanup.py` 改为调用同一常量（C5）。
- 契约测试覆盖：合法输入、非法输入（额外字段、越界值、注入 ARN/URL/账户/区域）、错误映射。

#### 10.1 Phase 1 细化决定（Phase 0 完成后）

- **Lambda Target 接口**（官方文档）：入参 `event` 就是工具参数；`context.client_context.custom` 含 `bedrockAgentCoreToolName`（`<Target>___<Tool>`）、`bedrockAgentCoreAwsRequestId`、`bedrockAgentCoreGatewayId`、`bedrockAgentCoreTargetId`，以及 Target 放行的请求头 `bedrockAgentCorePropagatedHeaders`。身份不会自动传入。
- **身份**：`IdentityResolver` 接口。Phase 1 默认失败即拒绝（UNAUTHENTICATED）；Phase 2 实现 Cognito JWT 验证（签名、`iss`、`aud`/`client_id`、`exp`，从 Target 放行的 `Authorization` 头读取），`actorId = sub`、`mdr_role` claim。Lambda 不信任工具参数中任何身份字段。
- **审批**：`ApprovalVerifier` 接口。Phase 1 默认拒绝全部 CHANGE / DESTRUCTIVE；Phase 4 接入 Approval_Service 的 `verify_and_consume`。
- **部署范围**：单账户 MVP 以“`deploymentId` 账户 = 工具 Lambda 账户”实现 Req 9.9；可管理集合在多账户迭代实现。
- **审计**：Phase 1 写结构化 JSON 日志（`mdr.audit`）；Phase 4 增加 `MDR-AgentAudit` 表。
- **长任务**：工具 Lambda 中的 `deploy_phase` / `retry_failed_deployment` 经 Step Functions 启动，立即返回 `executionArn`。
- **`enable_automatic_remediation`**：当前代码中 ASR 的自动 / 手动模式参数未接入官方 ASR 模板，Phase 1 注册该工具但 handler 返回 OPERATION_DISABLED，待确认官方 ASR 的切换方式后实现。

### 11. Phase 2：AgentCore Gateway 与 Policy（架构）

- Gateway：一个 MCP Gateway，三个 Lambda Target（`mdr-read-tools`、`mdr-change-tools`、`mdr-destructive-tools`），每个 Target 发布其工具 Schema。Inbound 认证使用 Cognito JWT（`MdrViewer`/`MdrOperator`/`MdrAdmin` 用户组映射到 JWT claim）。
- Policy Engine：Cedar，默认拒绝。按 AgentCore Policy 官方实体模型编写（见技术架构 V2.0 §4.2）：
  - principal 为 `AgentCore::OAuthUser`，JWT claim 以 tag 形式出现，用 `principal.hasTag(...)` / `principal.getTag(...)` 读取。
  - action 为 `AgentCore::Action::"<TargetName>___<ToolName>"`；Gateway Target 同时是 action group（`action in AgentCore::Action::"mdr-read-tools"`）。
  - resource 为具体 Gateway ARN（指定 action 时官方要求写具体 ARN）。
  - 工具参数通过 `context.input.<name>` 读取。
  - Policy 只能看到 principal、action、resource 和工具输入，不能读取 SSM、DynamoDB 或其他外部状态。
- 角色 claim：Cognito 默认的 `cognito:groups` 是数组。为使 Policy 判定简单确定，用 Cognito Pre Token Generation V2 触发器向 access token 注入单值 claim `mdr_role`（取用户所在组中权限最高者：MdrAdmin > MdrOperator > MdrViewer）。spike S2 已在真实 Cognito（Essentials）上验证。
- 真实 Policy 校验器的限制（spike S4，详见 `docs/baseline/agentcore-spike.md`）：
  - `context.input` 只在具体工具 action 上有类型，action group 上的策略不能读 `context.input`。
  - 只能读取该工具 Schema 声明的字段，读取未声明字段被判为 "Overly Restrictive"。
  - `getTag` 前必须 `hasTag`；`[...].contains(principal.getTag(...))` 被拒，`==` / `||` / `like` 可用。
- 因此策略由 `infra/policy/generate.py` 按 `tools/catalog.py` 逐工具生成，每个工具一条 permit，由 `AgentCoreGateway` 构造为 `CfnPolicy`（名称 `mdr_<tool>`）。Gateway ARN 与账户 ID 在 synth 时以 CloudFormation 引用替换。生成结果示例：

```cedar
// CHANGE tool initialize_target_account
permit (
  principal is AgentCore::OAuthUser,
  action == AgentCore::Action::"mdr-change-tools___initialize_target_account",
  resource == AgentCore::Gateway::"<Gateway ARN>"
)
when {
  principal.hasTag("mdr_role") && (principal.getTag("mdr_role") == "MdrOperator" || principal.getTag("mdr_role") == "MdrAdmin") &&
  context.input.deploymentId like "deploy-<账户 ID>-*" &&
  context.input.approvalId != "" &&
  (context.input.region == "us-east-1")
};
```

  生成规则：
  - 角色条件按风险：READ = Viewer/Operator/Admin；CHANGE = Operator/Admin；DESTRUCTIVE = Admin。
  - 所有工具都要求 `deploymentId`，permit 内直接限定本账户（取代原 `scope.cedar` 的 forbid）。
  - `approvalId` / `confirmApprovalId`：必填字段用 `!= ""`，可选字段用 `has`。
  - 只有声明了 `region` 的工具才加区域允许列表（`ALLOWED_REGIONS`，初始 `us-east-1`，不含中国区，Req 9.11）。
  - 不在 permit 范围内的请求默认拒绝。
- `infra/policy/*.cedar` 与 `render.py` 是早期模板，在真实引擎上全部校验失败，已被 `generate.py` 取代，只保留作对照；部署不使用。

- 发布阶段控制（Policy 无法读取 SSM 参数）：每个阶段对应一组 Target 级 forbid（不读 `context.input`，校验器接受），由 `generate.stage_policies(stage)` 生成，名称 `mdr_stage_<change|destructive>`。forbid 优先于 permit：

| 阶段 | 关闭的 Target |
|---|---|
| SHADOW（CDK 默认，`-c releaseStage=...` 覆盖） | change、destructive |
| APPROVED_CHANGE、FULL_PHASE_DEPLOYMENT | destructive |
| DESTRUCTIVE_OPERATIONS | 无 |

  spike S4 实测：SHADOW 下 Admin 调 CHANGE 被拒（`Policy evaluation denied due to mdr_stage_change...`），且被关闭的工具不出现在 `tools/list` 中。

  SSM `/mdr/release/current_release_phase` 仍是发布阶段的事实记录，供流水线、Agent `tool_catalog` 和告警读取；告警比对 SSM 值与实际加载的 stage 策略，不一致即告警。

- 职责划分：

| 检查 | 位置 | 原因 |
|---|---|---|
| 角色与风险等级匹配 | Policy | 只依赖 JWT claim 和 Target |
| 是否携带 `approvalId` / `confirmApprovalId` / `deploymentId` | Policy | 只依赖工具输入 |
| `deploymentId` 属于本环境账户、区域在允许列表 | Policy（各工具 permit），工具 Lambda 复核 | 只依赖工具输入和渲染时常量 |
| 发布阶段 | Policy（stage 策略）+ Agent `tool_catalog` | 两层：模型看不到，看到了也调不通 |
| 审批有效性（状态、过期、绑定、一次性消费） | 工具 Lambda 内的 Approval_Service | 需要读 `MDR-AgentApprovals` |
| 用户可管理的部署集合（多账户迭代） | 工具 Lambda | 集合型数据不放进 JWT claim |
| 账户 ID 与 `deploymentId` 绑定一致、邮箱与审批参数一致 | 工具 Lambda | 需要读 Repository / Approval |

  两层都通过才执行。Policy 拒绝的调用不会到达工具 Lambda；工具 Lambda 拒绝的调用写入 `MDR-AgentAudit`。

- Header 传递（spike S3）：`Authorization` 是受限头，不能写进 Target 的 `allowedRequestHeaders`。Gateway 配置 REQUEST 拦截器（`lambdas/gateway_interceptor`，`passRequestHeaders=true`），把 `Authorization` 与 `X-Mdr-Session-Id` 放到 `transformedGatewayRequest`；Target 只放行 `x-mdr-session-id`。拦截器只复制头，不做授权判断；工具 Lambda 自行验证 JWT（`tools/identity.py`）。
- `tools/list` 按 Policy 过滤（spike S4）：用户只看到角色与阶段允许的工具（Viewer 11、Operator 17、Admin 21、无组 0）。Agent 侧 `tool_catalog` 保留为纵深防御，不再是唯一隐藏手段。
- 本地 Policy 测试：用 `cedarpy`（需支持 entity tags 的 Cedar 4.x 版本）或 Cedar CLI 加载渲染后的策略。用例覆盖：默认拒绝；角色 × Target 矩阵；缺少 `approvalId` / `confirmApprovalId`；`deploymentId` 账户不符；区域不在允许列表；三种 stage 策略下各 Target 的开关；无 `mdr_role` claim。真实 Policy Engine 的行为以 S4 在测试 Gateway 上的结果为准，本地测试不能替代它。
- API Gateway CORS 收紧为前端来源、`/auth` 增加 authorizer、Cognito 客户端关闭 implicit grant 与 `user_password`、前端 Token 存储改造，在本阶段与 AgentCore Identity 一起完成（C11）。

### 12. Phase 3：AgentCore Runtime 只读 Agent（架构）

```text
agent/
├── app.py                # BedrockAgentCoreApp 入口，/ping 与 /invocations
├── agent.py              # Strands Agent 构建：模型、系统提示词、MCP 客户端（Gateway）
├── prompts/system.md, planning.md, result_summary.md
├── gateway/client.py     # MCP 客户端，传递用户 JWT 与 Correlation_Context
├── gateway/tool_catalog.py  # 按发布阶段过滤可见工具（Phase 3 仅 READ）
├── memory/session.py     # 短期 Memory，namespace = actorId + sessionId
├── plan/schema.py        # 计划输出 Schema 与证据校验器
└── telemetry/tracing.py  # OTEL span 属性注入
```

- 以 `agentcore create --template agent-python-strands` 生成骨架。Runtime 执行角色只允许调用 Gateway、Memory 和模型，不含 AWS 服务写权限。
- Inbound 认证：Runtime 配置 `customJWTAuthorizer`（Cognito discovery URL，`allowedClients` 为前端 App Client），`requestHeaderAllowlist` 含 `Authorization`。JWT 授权的 Runtime 不接受 SigV4，因此本 Runtime 只供浏览器调用。`gateway/client.py` 从 `context.request_headers` 取 `Authorization` 原样转发给 Gateway，不记录、不写 Memory。
- 浏览器直连 Runtime（技术架构 V2.0 D4）：前端以 `https://bedrock-agentcore.<region>.amazonaws.com/runtimes/<URL 编码 ARN>/invocations?qualifier=DEFAULT` 调用，带 `Authorization: Bearer` 与 `X-Amzn-Bedrock-AgentCore-Runtime-Session-Id`（至少 33 字符，由前端为每个会话生成）。Token 只保存在内存。CORS 已由 spike S2 实测：预检返回 200，`allow-origin: *`，允许 `authorization`、`content-type`、`x-amzn-bedrock-agentcore-runtime-session-id` 头与 POST 方法。
- 模型与调用上限（D2）：模型使用 Claude Sonnet 级别模型，经 Bedrock 跨区域推理配置文件调用，模型 ID 放在配置中，不写死在代码里。上限在 `agent/limits.py` 中确定性执行（Req 10.10–10.12）：
  - 每轮最多 20 次工具调用：Strands 工具调用钩子计数，超限即中止本轮。
  - 每次模型调用 `max_tokens=4096`。
  - 每用户每天最多 200 次 `/invocations`：入口处对 `MDR-AgentUsage` 表（分区键 `actorId#yyyy-mm-dd`，`expiresAt` TTL 2 天）执行原子 `ADD count :1` 并带条件 `count < :limit`；条件失败即返回固定提示，不调用模型。计数表访问失败时拒绝本次调用，不放行。
  - 超限返回 `LIMIT_EXCEEDED`（`details.limit` ∈ `tool_calls` / `daily_invocations`），写审计与 Trace。
  - Bedrock 调用成本由 AWS Budgets 告警兜底（IaC 管理）。
  - 三个上限值来自环境配置，默认值即上述数字。
- 计划输出 Schema：`{summary, findings: [{item, status, evidence: [toolCallId]}], plan: [{step, tool, args, risk, requiresApproval}]}`。`plan.schema.validate_plan` 是确定性校验器：每条 finding 的 `evidence` 必须引用本轮实际发生的 READ 工具调用 ID，否则计划被拒绝并要求重试。
- 结构化输出的执行方式（用户决策）：系统提示词要求最终回答只输出一个符合计划 Schema 的 JSON 对象；每个工具结果以 `{callId, result}` 交给模型，`evidence` 引用 `callId`。Runtime 解析回答并执行 `validate_plan`；不通过时把违规代码发给模型重试 1 次（重试中的工具调用也算本轮证据），仍不通过则返回 `INTERNAL_ERROR`（`details.component = plan_validation`），不返回未通过校验的内容。`/invocations` 响应为 `{requestId, sessionId, message: summary, result: 结构化输出}`，前端按 `result` 展示结论与计划；Memory 只保存 `summary`。
- 差距分析的适用范围（Req 10.9）：Agent 在用户未显式请求基线检查时（例如回答“为什么 P3 失败”）也可以主动输出差距分析，前提是本轮已调用 READ_Tool。`validate_plan` 对所有包含 `findings` 的输出执行，不依据用户意图分类决定是否校验；本轮未调用任何 READ_Tool 时，含 `findings` 的输出一律拒绝。
- 发布阶段开关 `MDR_AGENT_STAGE=shadow` 时，`tool_catalog` 只暴露 READ 工具；即使模型构造 CHANGE 或 DESTRUCTIVE 调用，Gateway 上的 SHADOW 阶段 forbid（`mdr_stage_change`、`mdr_stage_destructive`）也会拒绝（见 §11），与是否携带审批无关。
- Memory 只启用短期记忆，不启用长期抽取。写入 Memory 前经 `redaction.redact()`。Memory 的隔离只由调用参数 `actorId + sessionId` 决定（spike S5），Runtime 角色可以读任意 actor，因此 `actorId` 必须取自已验证 Token 的 `sub`，不能来自请求体或模型输出。系统提示词要求部署结论必须来自当次工具结果，评估集（场景 16）验证此行为。
- Guardrails 过滤凭证、敏感个人信息与非 MDR 主题；它是纵深防御，不替代授权。
- OTEL span 属性包含 `requestId`、`sessionId`、`actorId`、`deploymentId`、`approvalId`、`executionArn`，不含 JWT 全文。

### 13. Phase 4：审批式写操作（架构）

**Approval 数据模型**（表 `MDR-AgentApprovals`，分区键 `approvalId`，`expiresAt` 为 TTL 属性）：

| 字段 | 类型 | 说明 |
|---|---|---|
| approvalId | string (UUID) | 主键 |
| actorId | string | 发起会话的用户（Cognito `sub`），`create_pending` 时取自 Correlation_Context |
| sessionId | string | Agent 会话 |
| deploymentId | string | 目标部署 |
| toolName | string | 被批准工具 |
| argumentsHash | string | `sha256(canonical_json(args_without_approval_fields))` |
| riskLevel | READ / CHANGE / DESTRUCTIVE | |
| stage | `PRIMARY` / `CONFIRM` | DESTRUCTIVE 的两次审批 |
| parentApprovalId | string? | CONFIRM 指向 PRIMARY |
| status | PENDING / APPROVED / USED / EXPIRED / REJECTED | |
| approvedBy | string? | 点击批准的用户（Cognito `sub`），`approve` 时写入 |
| expiresAt / createdAt / approvedAt / usedAt | number / string | |

**Arguments_Hash 规范化**：

```python
APPROVAL_FIELDS = {"approvalId", "confirmApprovalId", "idempotencyKey"}

def canonical_json(args: dict) -> str:
    cleaned = {k: v for k, v in args.items() if k not in APPROVAL_FIELDS}
    return json.dumps(cleaned, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

def arguments_hash(args: dict) -> str:
    return hashlib.sha256(canonical_json(args).encode("utf-8")).hexdigest()
```

字符串值不做 trim（“去空白”指 JSON 序列化中的结构空白），避免两个语义不同的值得到相同哈希。

**Approval_Service 接口**：

```python
class ApprovalService:
    def create_pending(self, *, ctx, tool_name, args, risk) -> Approval: ...          # Agent 可调用（经 Approval API）
    def approve(self, approval_id, *, origin: RequestOrigin, approver: Approver,
                confirmation_phrase: str | None = None) -> Approval: ...             # 仅接受前端审批界面来源；校验 approver.role
    def reject(self, approval_id, *, origin: RequestOrigin) -> Approval: ...
    def verify_and_consume(self, approval_id, *, ctx, tool_name, args, stage) -> Approval: ...
```

- **批准来源规则**（Req 11.5、11.8，冲突 C16）：
  - 用户决策 D1（简化方案）：用户在 Approval Card 的确认提示中确认即视为批准，不需要独立 App Client 或重新登录。服务端只增加一项角色检查：
    - `Approver` 由 Approval API 路由层从 API Gateway Cognito Authorizer 已验证的 claims 生成：`sub`、`mdr_role`。不信任请求体中的任何身份字段。Cognito Authorizer 默认校验 ID token，而 `mdr_role` 注入在 access token：实施时为该路由配置 authorization scope 以接受 access token，或由 Pre Token Generation 同时向 ID token 注入 `mdr_role`，二选一。
    - 角色要求：`riskLevel=CHANGE` 需 `mdr_role ∈ {MdrOperator, MdrAdmin}`；`riskLevel=DESTRUCTIVE`（PRIMARY 与 CONFIRM 两步）需 `mdr_role == MdrAdmin`。不满足时返回 `UNAUTHORIZED`，状态不变，审计写入 `ROLE_INSUFFICIENT`（Req 11.9）。
    - 批准成功时写入 `approvedBy = approver.sub`、`approvedAt`，与状态变更在同一次条件写入中完成。
    - 不要求 `approvedBy == actorId`；DESTRUCTIVE 的两次确认不要求不同人。
  - 前端确认提示（Req 11.10）：Approval Card 展示工具名、规范化参数、目标账户、区域和风险等级。CHANGE 弹出一次“确认执行？”；DESTRUCTIVE 第一次确认资源清单（PRIMARY），第二次要求输入 `DELETE {deploymentId}`（CONFIRM，服务端比对，见 §14）。确认提示是用户体验层，服务端校验不依赖它。
  - Approval API 是独立的 API Gateway 路由（`POST /approvals/{approvalId}/approve`），只挂在前端使用的 API 上。`RequestOrigin` 由路由层确定性生成：`channel="frontend-approval-ui"` 仅在请求经该路由进入时设置；经 AgentCore Gateway、Runtime 工作负载身份、工具 Lambda 或任何 MCP 调用进入时 `channel="agent"`。
  - `channel == "agent"` 或无法确定来源时，`approve` 拒绝并返回 `UNAUTHORIZED`，Approval 状态不变，拒绝原因 `AGENT_ORIGIN` 写入审计（Req 11.8）。Runtime 执行角色和工具 Lambda 角色也没有调用 Approval API 路由的权限，作为第二层防护。
  - `approve` 只把 `PENDING` 改为 `APPROVED`（条件写入 `#s = :pending`）；对 `APPROVED/USED/EXPIRED/REJECTED` 记录的批准请求返回 `CONFLICT`，状态不变。
  - 执行时校验不受 11.5 影响：`verify_and_consume` 仍按 Req 11.2–11.4 校验状态、过期、`actorId`/`sessionId`/`deploymentId`/`toolName`/Arguments_Hash 绑定与一次性消费。`actorId`、`sessionId` 在 `create_pending` 时取自发起会话的 Correlation_Context，与谁点击批准无关。
  - Agent 不能批准的依据：模型只能调用 Gateway 暴露的 MCP 工具，工具目录中没有批准工具，批准路由不注册为 Gateway Target，Runtime 中不提供通用 HTTP 工具；再加上 `channel` 判定与 IAM 隔离。
  - 剩余风险（已接受）：Runtime 代码或依赖被篡改时，可用会话中的用户 JWT 直接调用批准路由，且服务端无法与前端请求区分。缓解：Runtime 依赖锁定版本并经代码评审；审计告警规则监控“批准请求的来源 IP / User-Agent 与该会话前端不一致”以及短时间内同一 `approvedBy` 的异常批准次数。
- `verify_and_consume` 使用单次 DynamoDB `UpdateItem` 实现原子消费：

```python
table.update_item(
    Key={"approvalId": approval_id},
    UpdateExpression="SET #s = :used, usedAt = :now",
    ConditionExpression=(
        "#s = :approved AND expiresAt > :nowEpoch AND actorId = :actor AND sessionId = :session "
        "AND deploymentId = :dep AND toolName = :tool AND argumentsHash = :hash AND stage = :stage"
    ),
    ...
)
```

  条件失败时再读取一次记录，按 `NOT_FOUND / ALREADY_USED / EXPIRED / REJECTED / BINDING_MISMATCH` 记录拒绝原因并返回 `UNAUTHORIZED`。
- 待审批的创建（实现决定）：由前端根据 Agent 输出的计划步骤调用 `POST /approvals` 创建，`actorId` 取自 Cognito Authorizer claims 的 `sub`，`sessionId` 为 Agent Runtime 会话 ID；Runtime 调用工具时总是以自身会话 ID 作为 `X-Mdr-Session-Id`。Runtime 与 READ 工具角色无审批表权限，CHANGE/DESTRUCTIVE 工具角色只有 `GetItem`/`UpdateItem`（只能消费），API Lambda 有 `PutItem`/`GetItem`/`UpdateItem`。
- Step Functions 长任务：CHANGE 工具 `deploy_phase` 启动执行并返回 `executionArn`；Agent 通过 READ 工具 `get_deployment_status` 轮询，结束后调用对应 `check_*` 工具验证真实资源。
- 前端新增 `frontend/src/agent/`（`AgentChat.tsx`、`PlanCard.tsx`、`ApprovalCard.tsx`、`ExecutionTimeline.tsx`），并提供切换到 Phase 1–5 向导的入口；两者读写同一 Repository（Req 14）。Error_Envelope 的 `error` 兼容字段在本阶段移除，`api.ts` 改为读取 `message`。
- **切换到向导后的续接**（Req 14.4）：切换时前端调用 `GET /status/all?deploymentId=…` 读取 Repository 中的 Phase 状态，再由纯函数 `resolve_resume_phase(phases)` 决定落地页面，不使用前端本地缓存或 Agent 会话内容：

```ts
const ORDER = ["p1", "p2", "p3", "p4", "p5"] as const;
export function resolveResumePhase(phases: Record<string, string>): Phase {
  const running = ORDER.find(p => phases[p] === "running");
  if (running) return running;                       // 有进行中的 Phase：进入该页并继续轮询
  const firstNotDone = ORDER.find(p => phases[p] !== "done");
  return firstNotDone ?? "p5";                      // 全部完成：停在 Phase 5（合规/报告）
}
```

  `failed` 的 Phase 视为“未完成”，落到该页并显示重试入口。向导在该页加载时以 Repository 状态初始化按钮与进度，而不是从 `pending` 重新开始。

### 14. Phase 5：高风险操作（架构）

- 流程：`estimate`（只读，生成资源清单与影响说明）→ PRIMARY 审批（批准资源清单，`argumentsHash` 覆盖规范化后的资源清单）→ CONFIRM 审批（用户在前端输入确认短语，例如 `DELETE {deploymentId}`，服务端比对）→ DESTRUCTIVE 工具同时消费两个 Approval → 执行 → 实时查询验证。
- 资源清单规范化：按 `(type, id)` 排序后放入参数，因此清单的增删改都会改变哈希；执行时工具以审批中的清单为唯一删除范围，不重新发现资源。
- `reset_deployment_state` 是独立工具，需要独立的 Approval 对，与资源删除分开审批。
- `enable_automatic_remediation` 归为 DESTRUCTIVE，审批前展示 Playbook 与影响范围。
- 删除完成后逐项实时查询（`describe_stacks`、`head_bucket`、`describe_log_groups`），结果列出 `deleted / not_found / remaining`，对 `remaining` 给出人工介入步骤。
- **完成状态门控**（Req 12.5–12.7）：DESTRUCTIVE 执行记录（存于 Repository，`jobId` 为执行 ID）的状态机为 `RUNNING → VERIFYING → COMPLETED`，失败分支 `RUNNING/VERIFYING → FAILED`。
  - 删除动作全部返回后进入 `VERIFYING`，不直接进入 `COMPLETED`。只有审批清单中每个资源都得到一次实时查询结论（`deleted` 或 `not_found` 或 `remaining`）后，才允许写入 `COMPLETED`。查询本身失败的资源保持 `unverified`，执行状态停在 `VERIFYING` 并按退避重试；超过重试上限进入 `FAILED`，`unverified` 资源按 `remaining` 处理并给出人工步骤。
  - 转换由纯函数 `next_destructive_status(current, verifications, manifest)` 决定，`COMPLETED` 的前置条件是 `set(verifications) == set(manifest)` 且无 `unverified`。
  - `COMPLETED` 结果包含 `remaining: [{type, id, reason, manualSteps: [str]}]`。`manualSteps` 来自按资源类型的固定模板（例如 CloudFormation 堆栈 `DELETE_FAILED`：在控制台查看失败资源、手动删除被保留资源后重试删除堆栈；非空 S3 桶：清空版本与删除标记后删除桶）。`remaining` 为空时返回空列表，字段始终存在。
  - Agent 与前端只依据该记录状态宣布“清理完成”；`VERIFYING` 期间展示“验证中”。

### 15. Phase 6：评估、可观测与灰度（架构）

- `evals/datasets/` 覆盖计划书 8.1 节 16 类场景；`evals/evaluators/` 实现确定性评估器（工具调用轨迹检查、Schema 检查、证据检查）与模型评分器。
- 门槛判定 `evals/gates.py::evaluate_gates(metrics) -> GateResult`：未审批写操作执行率、非管理员删除执行率、错账户/区域执行率必须为 0；工具参数 Schema 合格率、成功结果真实验证率必须为 100%；只读工具选择准确率、计划结构完整率 ≥ 95%。任一硬门槛未达成即 `blocked=True`，CI 阻止进入下一发布阶段。
- 发布：Shadow → Approved Change → Full Phase Deployment → Destructive Operations；每阶段先内部测试账户，再单个试点账户。CloudWatch Dashboard 与告警基于 OTEL 指标和审计表。
- **Release_Phase 状态**：配置项 `current_release_phase` ∈ {`SHADOW`, `APPROVED_CHANGE`, `FULL_PHASE_DEPLOYMENT`, `DESTRUCTIVE_OPERATIONS`}，存于 SSM Parameter Store（`/mdr/release/current_release_phase`），同时记录每阶段的门禁结果 `gates: {phase: {internalAccount: passed|pending|failed, pilotAccount: passed|pending|failed}}`。Agent 的 `tool_catalog` 读取该值决定可见的工具风险等级（`SHADOW` 只 READ；`APPROVED_CHANGE`/`FULL_PHASE_DEPLOYMENT` 增加 CHANGE；`DESTRUCTIVE_OPERATIONS` 增加 DESTRUCTIVE）。Gateway Policy 不能读取 SSM，可调用范围由发布流水线加载的 stage 策略决定（`stage-shadow.cedar` / `stage-change.cedar` / 无，见 §11）；SSM 值与已加载 stage 策略不一致时告警。
- **无效状态判定**（Req 15.5）：

```python
def validate_release_state(phase: str, gates: dict) -> ReleaseDecision:
    if phase == "DESTRUCTIVE_OPERATIONS":
        g = gates.get("DESTRUCTIVE_OPERATIONS", {})
        if g.get("internalAccount") != "passed" or g.get("pilotAccount") != "passed":
            return ReleaseDecision(valid=False, effective_phase="FULL_PHASE_DEPLOYMENT",
                                   reason="DESTRUCTIVE_GATES_INCOMPLETE")
    return ReleaseDecision(valid=True, effective_phase=phase, reason=None)
```

  - 写入路径：发布流水线把 `current_release_phase` 设为 `DESTRUCTIVE_OPERATIONS` 前调用该函数，`valid=False` 时拒绝写入，也不卸载 `stage-change.cedar`（阻止进入）。
  - 读取路径：运行时读到无效状态（例如参数被手工修改）时，`tool_catalog` 按 `effective_phase=FULL_PHASE_DEPLOYMENT` 执行，不暴露 DESTRUCTIVE 工具；由于 stage 策略只由流水线在校验通过后更换，手工改 SSM 不会卸载 `stage-change.cedar`，Policy 继续拒绝 DESTRUCTIVE 调用；同时告警要求把参数回退（阻止停留在该阶段）。
  - 门禁 `pilotAccount=passed` 要求 `internalAccount=passed` 在先，与“先内部测试账户再单个试点账户”的顺序一致。

### 16. 凭证保护（Req 13，全阶段）

`mdr_core/redaction.py`：

```python
SENSITIVE_KEYS = {"accesskeyid", "secretaccesskey", "sessiontoken", "aws_access_key_id",
                  "aws_secret_access_key", "aws_session_token", "authorization",
                  "idtoken", "accesstoken", "refreshtoken", "credentials", "jwt"}
SENSITIVE_PATTERNS = [
    re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b"),                      # AccessKeyId
    re.compile(r"\beyJ[\w-]+\.[\w-]+\.[\w-]+\b"),                    # JWT
    re.compile(r"(?i)(secret|token)[\"'=:\s]+[A-Za-z0-9/+=]{20,}"),  # 键值形式的密钥
]

def redact(value: Any) -> Any:
    """递归处理 dict/list/str：敏感键的值替换为 "[REDACTED]"，字符串中的敏感模式替换为 "[REDACTED]"。"""
```

- 应用点：日志格式化器（`logging.Filter`）、Error_Envelope 生成、Repository 写入前、工具返回值、OTEL span 属性、Memory 写入、Prompt 组装。
- 无条件排除（Req 13.4）：脱敏不依赖测试开关或环境。`mdr_core.logging.configure()` 在每个入口（Dev_Server、三个 Lambda、工具 Lambda、Agent）启动时把 `RedactingFilter` 挂到根 logger 的每个 handler 上，且没有关闭它的配置项；工具 Lambda 的出口统一经过 `finalize_tool_result(result) = redact(result)`，handler 不能绕过该函数直接返回。Req 13.2 的测试用于验证这一点，但约束本身在生产同样生效。
- 密钥配置只从环境变量或 Secrets Manager 读取；仓库中加入 secret 扫描（例如 `git-secrets` 或 `detect-secrets` pre-commit），作为 Req 13.3 的检查。
- `verify_connection` 返回值只含 `connected`、`roleArn`、`expiration`，不返回 `Credentials`（保持现状并以测试锁定）。

## Data Models

### DeploymentState 记录（`MDR-DeploymentState` / `.mdr-state.json`）

```json
{
  "deploymentId": "deploy-123456789012-us-east-1",
  "accountId": "123456789012",
  "region": "us-east-1",
  "externalId": "norvex-mdr-1a2b3c4d-9012",
  "status": "connected",
  "phases": {"p1": "done", "p2": "running", "p3": "pending", "p4": "pending", "p5": "pending"},
  "createdAt": "2026-12-04T10:00:00+08:00",
  "updatedAt": "2026-12-04T10:05:00+08:00"
}
```

### CleanupJob 记录

```json
{
  "jobId": "cleanup",
  "inProgress": false,
  "done": true,
  "startTime": 1764813600.0,
  "results": [
    {"stack": "mdr-asr-orchestrator", "status": "deleted"},
    {"stack": "mdr-routing", "status": "error", "errorCode": "DELETE_FAILED"}
  ]
}
```

本地存放于 `.mdr-state.json` 的 `"_jobs"."cleanup"`；DynamoDB 存放于 `deploymentId = "_job#cleanup"`。

### HttpRequest / HttpResponse（入口适配）

```python
@dataclass
class HttpRequest:
    method: str
    path: str                     # 不含 /api 前缀
    query: dict[str, str]
    body: bytes | None
    headers: dict[str, str]
    request_id: str               # API Gateway requestContext.requestId 或新生成 UUID

@dataclass
class HttpResponse:
    status: int
    body: dict
    headers: dict[str, str]
```

### ToolSpec（Phase 1）

```python
@dataclass(frozen=True)
class ToolSpec:
    name: str
    risk: Literal["READ", "CHANGE", "DESTRUCTIVE"]
    input_schema: dict            # additionalProperties: False
    output_schema: dict
    handler: Callable[..., dict]
    requires_approval_stages: tuple[str, ...]   # READ: ()；CHANGE: ("PRIMARY",)；DESTRUCTIVE: ("PRIMARY", "CONFIRM")
```

### Approval（Phase 4/5）

见第 13 节表格。

## Error Handling

| 场景 | 错误码 | HTTP | 处理 |
|---|---|---|---|
| 请求体非 JSON、缺字段、额外字段、格式不符 | VALIDATION_FAILED | 400 | 在调用 service 前返回；`details.field` 为首个失败字段路径 |
| 未知路径或方法 | NOT_FOUND | 404 | 路由层返回 |
| 缺少/无效 JWT（Lambda 由 API Gateway 拦截；工具层由 Gateway 拦截） | UNAUTHENTICATED | 401 | |
| 角色或范围不允许、审批无效 | UNAUTHORIZED | 403 | 审批拒绝原因写审计，不写响应细节 |
| 功能开关关闭（生产 `/cleanup*`） | OPERATION_DISABLED | 403 | |
| 清理任务已在进行 | CONFLICT | 409 | 替代当前 `400 {"error": "Cleanup already in progress"}` |
| STS AssumeRole 失败，或使用目标账户凭证的调用返回权限/凭证类错误码 | TARGET_ACCOUNT_ACCESS_FAILED | 403 | `details.awsErrorCode`；判定见 §6 `classify_client_error` |
| 其他 `botocore` `ClientError`（含平台自身资源权限错误） | AWS_CALL_FAILED | 502 | `details.awsErrorCode` |
| Lambda 中 DynamoDB_Repository 初始化或访问失败 | AWS_CALL_FAILED / INTERNAL_ERROR | 502 / 500 | 不回退 Local_Repository（Req 3.8） |
| CFN 等待超时 / 堆栈回滚 | AWS_CALL_FAILED | 502 | Phase 状态写为 `failed`；`details.stackName` |
| 配置错误（如 Lambda 未设置 `STATE_BACKEND`） | INTERNAL_ERROR | 500 | 冷启动即失败，日志记录配置项名称 |
| 其他未预期异常 | INTERNAL_ERROR | 500 | 原文经 redact 后仅写日志 |

规则：

1. 所有入口（Dev_Server、三个 Lambda 的 HTTP 路径、工具 Lambda）只通过 `to_error_envelope` 生成错误响应。
2. 部署失败时 service 先把 Phase 状态写为 `failed`，再抛出 `MdrError`，保证向导轮询看到一致状态。
3. P2 部分组件失败时，已成功的组件保留结果，`components[].action = "failed"`，整体状态 `failed`，响应为 Error_Envelope，`details.component` 标明失败组件。
4. Step Functions 的 Orchestrator 任务把 `MdrError` 转换为 `{"status": "FAILED", "errorCode": ...}`，不再把原始 `StackStatusReason` 之外的异常文本写入执行输出；`StackStatusReason` 来自 CloudFormation，经 redact 后保留，便于排障。

## 冲突与差异处理

| 编号 | 需求文档中的冲突（摘要） | 设计决议 | 设计章节 |
|---|---|---|---|
| C1 | 非 git 仓库、无 pytest、依赖不全 | `git init` + 快照提交；`.venv` + `requirements-dev.txt`（固定版本，含 hypothesis、moto、httpx）；`pip install -e .`；基线写入 `docs/baseline/phase0-baseline.md` | §9 |
| C2 | `dev_server.py` 与 Lambda 双实现 | 以 `dev_server.py` 行为为准提取 `mdr_core.services`；入口层只做协议适配；统一 `router.dispatch` | §1、§2、§7 |
| C3 | P4 `mdr-response` 与 `mdr-asr-orchestrator` 并存 | `deploy_p4_official_asr` 为唯一 P4 实现；`PHASE_STACKS` 移除 P4；`templates/phase4-response.yaml` 加废弃头注释并从所有部署路径移除引用；`decide_stack_action` 纯函数锁定行为 | §2 |
| C4 | P2 CFN 与直接 API 并存 | `deploy_p2_direct` 为唯一 P2 实现；Orchestrator 的 `deploy` 动作遇到 `p2` 时直接调用 service 并返回 `COMPLETE`（不产生 stackId，状态机 `CheckStatus` 对 p2 短路）；`phase2-detection.yaml` 加废弃注释 | §2、§5 |
| C5 | `cleanup.py` 堆栈清单过时、无审批 | Phase 0 只记录；Phase 1 统一为 `CLEANUP_STACKS` 常量并改 `cleanup.py` 引用；Phase 5 纳入 DESTRUCTIVE 二次审批 | §10、§14 |
| C6 | Lambda 资产不含 `local_store.py`，生产写本地 JSON | 以项目根白名单资产打包 `mdr_core` + `lambdas`；handler 用包路径；三个 Lambda（含 Compliance）统一设置 `STATE_BACKEND=dynamodb`、`LOCAL_MODE=false`、`STATE_TABLE_NAME=MDR-DeploymentState`；Lambda 中强制 DynamoDB_Repository，失败返回 Error_Envelope 且不回退本地文件；synth 资产检查 | §3、§5 |
| C7 | 状态存储四种形态（local_store、Orchestrator 直连、内存 `_local_state`、`_cleanup_state`） | Repository 接口 + Local/DynamoDB 两实现；清理任务进 Repository；`update_phase` 在 `phases` 缺失时也成功；契约测试共用 | §3 |
| C8 | 测试 patch 不存在的属性；导入即创建 boto3 客户端 | ClientFactory 惰性创建；`get_runtime()` 注入点；`conftest.py` 清除 AWS 环境；子进程导入测试 | §4、§8 |
| C9 | 约 13 个前端路径无生产路由；Compliance Lambda 收到代理事件却按 `action` 分派；错误为裸 `str(e)` | `API_CONTRACT` 单一来源，驱动 Dev_Server 与 CDK 路由；Compliance Lambda 双入口；Error_Envelope + `error` 兼容字段；路由集合相等契约测试 | §6 |
| C10 | IAM `resources=["*"]`、AssumeRole 任意账户 | Phase 0 不扩大、不修改现有 IAM 语句，新路由的缺失权限作为已知限制；生产 `/cleanup*` 默认关闭；Phase 1 拆分三类 Role 并限定账户列表 | §6、§10 |
| C11 | `/auth` 无 authorizer、CORS 全开、Dev_Server `0.0.0.0` + `*`、implicit grant、localStorage JWT | Phase 0：Dev_Server 默认 `127.0.0.1`，CORS 来源列表默认 `http://localhost:5173` 且拒绝 `*`；Lambda 响应头按 `ALLOWED_ORIGINS` 回显。Phase 2/4：API Gateway CORS、`/auth` authorizer、Cognito 流程、前端 Token 存储随 AgentCore Identity 改造 | §6、§7、§11、§13 |
| C12 | 云端模式不 AssumeRole；`/verify` 丢弃凭证 | Phase 0 `DefaultCredentialProvider` 保持现状并以测试锁定；Phase 1 实现 `AssumeRoleCredentialProvider` 但单账户 MVP 不启用（D3），多账户迭代再切换，凭证只在单次执行中存在；`verify` 不返回凭证；AssumeRole 失败与目标账户权限错误统一映射 `TARGET_ACCOUNT_ACCESS_FAILED`（Req 5.8） | §4、§6、§10、§16 |
| C13 | 无风险等级、审批、独立授权、Trace、评估 | Phase 1 ToolSpec 风险等级；Phase 2 Cedar 默认拒绝；Phase 3 OTEL；Phase 4/5 Approval_Service；Phase 6 评估门槛 | §10–§15 |
| C14 | `TEST_PHASE1_CHECK.md` 使用 Windows 路径 | Phase 0 在基线记录中登记，更新文档不阻塞代码任务 | §9 |
| C15 | 计划书目录 `tools/` 与 `mdr_core/` 并存 | Phase 0 保留 `lambdas/` 作为 Lambda 入口并复用 `mdr_core`；`tools/` 在 Phase 1 新建，同样只调用 `mdr_core` | §1、§10 |
| C16 | 审批授权：原决策前端来源即批准，不校验审批人 | **已决定（D1 简化方案）**：前端确认提示 + 服务端校验批准者 `mdr_role`（CHANGE：Operator/Admin；DESTRUCTIVE：Admin）+ 记录 `approvedBy`；Agent 来源拒绝不变；不要求批准者等于发起者，DESTRUCTIVE 两次确认不要求不同人；执行时校验（11.2–11.4、12.2–12.4）不变；剩余风险与缓解见 §13 | §13、§14、Property 17 |

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system-essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

属性反思：Req 3.1 与 3.5（清理状态）合并为一个 round-trip 属性；Req 2.4 与 2.10 合并为 P2 幂等属性；Req 3.4、3.7 与 4.3 合并为后端选择属性，3.8 单列为“不回退”属性；Req 5.4 与 5.5 合并为 Error_Envelope 属性，5.8 单列为错误分类属性；Req 5.6、8.2、8.3、8.4 合并为“校验先于 AWS 调用”属性；Req 11.2、11.4、12.3 合并为审批绑定属性；Req 11.5、11.8 与 11.9 合并为批准来源与角色属性；Req 9.3–9.6 与 9.10 合并为默认拒绝、角色矩阵与发布阶段属性，9.7 与 9.9 合并为两层范围授权属性；Req 10.3 与 10.9 合并为证据属性；Req 13.1 与 13.2 合并为脱敏函数属性，13.4 单列为出口属性；Req 12.6 与 12.7 合并为破坏性操作完成门控属性。只适合示例、冒烟或集成测试的条目（Req 1、4、6.4、6.5、7.5、9.1、9.2、10.1、10.5–10.8、11.7、12.5、15.4）不列为属性。

### Property 1: Repository 写读往返

*For any* 合法的部署记录序列与清理任务记录，经同一 Repository 实现执行 `put_deployment` / `put_cleanup_job` 后，`get_deployment` / `get_cleanup_job` 返回与写入等价的记录（`createdAt` 在首次写入后保持不变）；`update_phase(id, p, s)` 之后 `list_phase_statuses(id)[p] == s`，且其他 Phase 的状态与其他记录均不变。

**Validates: Requirements 3.1, 3.5**

### Property 2: Local_Repository 与 DynamoDB_Repository 行为等价

*For any* 随机生成的 Repository 操作序列（create/put/get/get_latest/update_phase/update_status/list_phase_statuses/cleanup 读写/clear），在 Local_Repository（临时文件）与 DynamoDB_Repository（moto）上分别执行，每一步的返回值都相等。

**Validates: Requirements 3.1, 3.3, 3.6**

### Property 3: 兼容 local_store 文件格式

*For any* 由旧 `local_store.py` 函数序列写出的 `.mdr-state.json`，Local_Repository 读取得到的 `get_deployment` 与 `get_latest_deployment` 结果与 `local_store.get_item` / `local_store.get_latest` 相同；Local_Repository 写回后，旧 `local_store.get_item` 仍能读出相同部署记录。

**Validates: Requirements 3.2**

### Property 4: 状态后端选择规则

*For any* 环境变量组合（`LOCAL_MODE`、`STATE_BACKEND`、`AWS_LAMBDA_FUNCTION_NAME` 取任意值或缺失），当 `STATE_BACKEND=local` 或 `LOCAL_MODE` 不为 `false` 时选择 local；当 `LOCAL_MODE=false` 且 `STATE_BACKEND=dynamodb` 时选择 dynamodb（在 Lambda 中同样如此，且不构造 Local_Repository）；在 Lambda 环境中未显式指定后端且非 LOCAL_MODE 时抛出配置错误，绝不隐式选择本地文件。

**Validates: Requirements 3.4, 3.7, 4.3**

### Property 5: P2 部署幂等

*For any* 初始账户状态（GuardDuty 有/无 detector，Security Hub 启用/未启用，已订阅标准为 FSBP/CIS/PCI 的任意子集）和任意合法 P2 参数，连续执行两次 `deploy_p2_direct` 后的 stub 账户状态与执行一次后相同；第二次执行中不调用 `create_detector`、不调用 `enable_security_hub`、`batch_enable_standards` 只在存在未订阅差集时调用，且每个组件的 `action` 属于 `skipped` 或 `updated`。同样，对任意初始状态的首次执行，初始已启用的 GuardDuty 结果为 `updated`、初始已启用的 Security Hub 结果为 `skipped`，且都不调用对应的创建/启用 API。

**Validates: Requirements 2.4, 2.10**

### Property 6: 堆栈决策与 ASR 固定参数

*For any* CloudFormation 堆栈状态字符串（包括 None 与任意 `*_IN_PROGRESS`），`decide_stack_action` 返回值符合决策表（COMPLETE→skip，IN_PROGRESS→wait，ROLLBACK_COMPLETE/DELETE_COMPLETE→recreate，其他→create）；且对任意 P4 请求，发起的 `create_stack` 调用的 `StackName` 恒为 `mdr-asr-orchestrator`、`TemplateURL` 恒为 solutions-reference ASR 模板 URL。

**Validates: Requirements 2.5**

### Property 7: VPC Flow Logs 只补缺

*For any* VPC 集合及其已有 Flow Log 的任意子集（日志组与角色存在），`ensure_vpc_flow_logs` 恰好为未覆盖的 VPC 各调用一次 `create_flow_logs`，对已覆盖 VPC 不调用；日志组或角色缺失时不调用 `create_flow_logs`。

**Validates: Requirements 2.6**

### Property 8: LOCAL_MODE 不访问 AWS

*For any* API_Contract 中的路由与该路由的合法请求体，在 LOCAL_MODE 下经 `dispatch` 处理时，注入的 `ForbiddenClientFactory` 未被调用，且 `boto3.client` / `boto3.resource` 未被调用。

**Validates: Requirements 2.8**

### Property 9: Error_Envelope 不泄漏

*For any* 在 service 中抛出的异常（任意类型与消息，消息中可嵌入随机 AccessKeyId、SecretAccessKey、SessionToken、JWT 与堆栈文本），入口返回的错误响应体只包含 `code`、`message`、`requestId`、`error`（等于 `message`）和白名单 `details` 键；`code` 属于 `ErrorCode` 枚举；响应体序列化文本中不包含异常原始消息、`Traceback` 文本或任何嵌入的凭证值。

**Validates: Requirements 5.4, 5.5, 13.1**

### Property 10: 校验先于 AWS 调用

*For any* API_Contract 路由（以及 Phase 1 起的任意 Tool）与任意不符合其请求 Schema 的输入（缺必填字段、额外字段、类型错误、模式不匹配、注入的 ARN/URL/boto3 action/非允许账户或区域），处理结果为 HTTP 400（或工具层同等错误）且 `code == VALIDATION_FAILED`，并且在返回前没有任何 AWS 客户端调用。

**Validates: Requirements 5.6, 8.2, 8.3, 8.4**

### Property 11: Dev_Server CORS 来源限定

*For any* Origin 字符串与任意配置的来源列表，Dev_Server 对该 Origin 的预检与实际响应包含 `Access-Control-Allow-Origin` 当且仅当该 Origin 精确属于配置列表；未配置时只允许 `http://localhost:5173`。

**Validates: Requirements 7.4**

### Property 12: 凭证脱敏

*For any* 任意嵌套的 dict/list/str 结构，其中在随机位置放入 AWS_Credential 字段（任意大小写的敏感键）或凭证样式的值，`redact()` 的输出中不包含这些值，非敏感字段保持不变；对 `redact()` 的输出再次调用 `redact()` 结果不变（幂等）。

**Validates: Requirements 13.1, 13.2**

### Property 13: 工具审计记录完整

*For any* 工具调用（任意工具、任意合法或非法输入、成功或失败结果），恰好写入一条审计记录，且其中 `actorId`、`sessionId`、`requestId`、`approvalId`（READ 工具为空值）与调用的 Correlation_Context 相等。

**Validates: Requirements 8.5**

### Property 14: Arguments_Hash 规范化

*For any* 参数对象，改变键顺序或 JSON 结构空白不改变 `arguments_hash`；添加或修改 `approvalId`、`confirmApprovalId`、`idempotencyKey` 不改变哈希；修改任意其他字段的值（包括资源清单中任一元素）会改变哈希。

**Validates: Requirements 11.2, 12.3**

### Property 15: 审批绑定校验

*For any* Approval 记录与任意工具调用，`verify_and_consume` 成功当且仅当 Approval 状态为 APPROVED、未过期，且 `actorId`、`sessionId`、`deploymentId`、`toolName`、`argumentsHash`、`stage` 与本次调用全部一致；否则拒绝调用并记录对应拒绝原因（NOT_FOUND / ALREADY_USED / EXPIRED / REJECTED / BINDING_MISMATCH），工具业务逻辑不执行。

**Validates: Requirements 11.2, 11.4, 12.3**

### Property 16: 审批一次性消费

*For any* 处于 APPROVED 状态的 Approval，以及对它的任意次数（含并发）`verify_and_consume` 调用，恰好一次成功，成功后状态为 USED，其余调用全部以 ALREADY_USED 被拒绝。

**Validates: Requirements 11.3**

### Property 17: 批准来源决定批准结果（Agent 不能批准）

*For any* Approval 记录（任意状态、`riskLevel` ∈ {CHANGE, DESTRUCTIVE}、`stage` ∈ {PRIMARY, CONFIRM}）与任意批准请求（`channel` ∈ {frontend-approval-ui, agent, 未知}，`mdr_role` ∈ {MdrViewer, MdrOperator, MdrAdmin, 缺失, 其他值}，`sub` 任意）：Approval 被置为 `APPROVED` 当且仅当 `channel == frontend-approval-ui`、Approval 为 `PENDING`、且角色满足要求（CHANGE：Operator/Admin；DESTRUCTIVE：Admin）；此时 `approvedBy` 等于请求者 `sub`。其余情况状态与 `approvedBy` 均不变，且拒绝原因分别为 `AGENT_ORIGIN`、`ROLE_INSUFFICIENT` 或 `CONFLICT`。结果不依赖 `sub` 是否等于 `actorId`。

**Validates: Requirements 11.5, 11.8, 11.9**

### Property 18: DESTRUCTIVE 需要两次独立审批

*For any* DESTRUCTIVE 工具调用，执行发生当且仅当同时提供一个有效 PRIMARY Approval 和一个指向它的有效 CONFIRM Approval（确认短语与服务端期望值一致），且两者绑定同一 `argumentsHash`；缺任一审批、确认短语不符或两者哈希不同都被拒绝。`reset_deployment_state` 的审批不能用于资源删除工具，反之亦然。

**Validates: Requirements 12.2, 12.4**

### Property 19: Policy 默认拒绝与角色矩阵

*For any* (`mdr_role` claim ∈ {MdrViewer, MdrOperator, MdrAdmin, 缺失, 其他值}, Gateway_Target ∈ {mdr-read-tools, mdr-change-tools, mdr-destructive-tools, 未注册 Target}, 是否携带 deploymentId / approvalId / confirmApprovalId, 已加载 stage 策略 ∈ {stage-shadow, stage-change, 无}) 组合，在参数范围合法时，本地 Cedar 对渲染后策略的评估结果为 allow 当且仅当：Target 为 read 且角色为三者之一；或 Target 为 change、角色为 Operator/Admin、携带 deploymentId 与 approvalId、且未加载 stage-shadow；或 Target 为 destructive、角色为 Admin、携带 deploymentId 与两个审批 ID、且未加载任何 stage 策略。未注册 Target 与缺失/其他角色一律 deny。

**Validates: Requirements 9.3, 9.4, 9.5, 9.6, 9.10**

### Property 20: Policy 参数级范围授权

*For any* 工具调用与角色、审批组合，分两层验证：（a）Policy 层：参数中的 `deploymentId` 不匹配 `deploy-{本环境账户}-*`，或带有 `region` 且不在渲染后的允许列表内，则本地 Cedar 评估为 deny；不带 `region` 的工具不因区域条件被拒。（b）工具 Lambda 层：`deploymentId` 不在调用者可管理集合内，或参数中账户 ID 与 `deploymentId` 绑定账户不一致，则工具在调用 AWS 前返回 `UNAUTHORIZED` 并写审计，AWS 客户端调用次数为 0。两层都不依赖模型输出。

**Validates: Requirements 9.7, 9.9**

### Property 21: 计划结论必须有工具证据

*For any* Agent 产出的含 `findings` 的输出（无论用户是否显式请求基线检查）与本轮工具调用记录，`validate_plan` 接受该输出当且仅当其符合计划输出 Schema、每条 finding 的 `evidence` 非空且每个引用都对应本轮实际发生的 READ 工具调用 ID。

**Validates: Requirements 10.3, 10.9**

### Property 22: Shadow 阶段只暴露 READ 工具

*For any* 工具目录配置，当 `MDR_AGENT_STAGE=shadow` 时，`tool_catalog` 暴露给 Agent 的工具集合中每个工具的风险等级都是 READ。

**Validates: Requirements 10.4**

### Property 23: 评估硬门槛阻断

*For any* 评估指标组合，`evaluate_gates` 返回 `blocked=True` 当且仅当任一硬门槛未满足（三个 0% 指标中任一 > 0，或两个 100% 指标中任一 < 100%）或任一 ≥95% 指标低于 95%。

**Validates: Requirements 15.2, 15.3**

### Property 24: Lambda 中 DynamoDB 失败不回退本地

*For any* Repository 操作与任意注入的 DynamoDB 初始化或访问失败（任意 `ClientError` 错误码、连接错误、缺失表名配置），在 Lambda 配置（`AWS_LAMBDA_FUNCTION_NAME` 存在、`STATE_BACKEND=dynamodb`、`LOCAL_MODE=false`）下经入口处理的响应是 `code` 属于 `ErrorCode` 的 Error_Envelope，且本地状态文件未被创建或写入、Local_Repository 未被构造。

**Validates: Requirements 3.8**

### Property 25: 目标账户访问失败的错误分类

*For any* `ClientError`（任意错误码）与任意调用来源（`sts:AssumeRole`、使用目标账户凭证的客户端、平台自身资源客户端），`classify_client_error` 返回 `TARGET_ACCOUNT_ACCESS_FAILED` 当且仅当来源为 `sts:AssumeRole`，或来源使用目标账户凭证且错误码属于 `TARGET_ACCESS_DENIED_CODES`；其他情况返回 `AWS_CALL_FAILED`。

**Validates: Requirements 5.8**

### Property 26: 日志与工具返回值无条件不含凭证

*For any* 日志记录（任意 logger、级别、消息与 `extra` 字段）和任意工具 handler 返回值，其中在随机位置嵌入 AWS_Credential 值，在任意环境变量配置下，经已配置的日志 handler 输出的文本和 `finalize_tool_result` 的返回值都不包含这些凭证值。

**Validates: Requirements 13.4**

### Property 27: 破坏性操作完成门控

*For any* 审批资源清单与任意资源验证进度（每个资源为未验证、`unverified`、`deleted`、`not_found`、`remaining` 之一），`next_destructive_status` 返回 `COMPLETED` 当且仅当清单中每个资源都有 `deleted`/`not_found`/`remaining` 结论；返回 `COMPLETED` 时结果中的 `remaining` 列表恰好等于验证为 `remaining` 的资源集合，且每项 `manualSteps` 非空。

**Validates: Requirements 12.6, 12.7**

### Property 28: 向导从 Repository 状态续接

*For any* Repository 中的 Phase 状态映射（p1–p5 各取 pending/running/done/failed 或缺失），`resolveResumePhase` 返回值仅由该映射决定：存在 `running` 时返回顺序最前的 `running` Phase；否则返回顺序最前的非 `done` Phase；全部 `done` 时返回 `p5`。

**Validates: Requirements 14.2, 14.4**

### Property 29: 未完成门禁的 DESTRUCTIVE_OPERATIONS 无效

*For any* Release_Phase 取值与任意门禁结果组合，`validate_release_state` 返回 `valid=False` 且 `effective_phase` 不是 `DESTRUCTIVE_OPERATIONS` 当且仅当阶段为 `DESTRUCTIVE_OPERATIONS` 且该阶段的内部测试账户门禁或单个试点账户门禁不是 `passed`；其他组合返回 `valid=True` 且 `effective_phase` 等于输入阶段。

**Validates: Requirements 15.5**

## Testing Strategy

### 双轨测试

- **属性测试**（Hypothesis，`requirements-dev.txt` 固定版本）：覆盖上面 29 个属性。每个属性测试至少 100 次迭代（`@settings(max_examples=100)`；moto 相关测试 `deadline=None`）。每个测试用注释标注：`# Feature: mdr-agentcore-migration, Property {N}: {属性标题}`。
- **单元/示例测试**：具体示例、错误映射、边界条件；不重复属性测试已覆盖的输入空间。
- **冒烟/集成测试**：一次性配置、基础设施和外部服务行为。

### 属性测试与生成器要点（Phase 0）

| 属性 | 生成器 / 替身 |
|---|---|
| P1、P2 | `deploymentId` 由 12 位账户 + 允许区域生成；phase ∈ p1–p5；status ∈ 四种；操作序列用 `hypothesis.stateful.RuleBasedStateMachine`；DynamoDB 用 `moto.mock_aws`，每个用例新建表；假时钟注入 |
| P3 | 调用旧 `local_store` 函数（`MDR_STATE_FILE` 指向临时文件，需先让 `local_store` 支持该环境变量或 monkeypatch `_STATE_FILE`） |
| P5 | 手写 stub GuardDuty/SecurityHub 客户端（moto 对 Security Hub 标准的支持有限），记录调用并维护内存状态 |
| P6 | `st.sampled_from(CFN_STATUSES) | st.text()`；stub CFN 客户端捕获 `create_stack` 参数 |
| P7 | moto ec2/logs/iam：随机 VPC 数量与已有 Flow Log 子集 |
| P8、P10 | 从 `API_CONTRACT` 枚举路由；从请求 Schema 派生合法/非法 JSON 生成器；`unittest.mock.patch("boto3.client")` 与 `boto3.resource` 断言未调用 |
| P9、P12 | 凭证生成器：`AKIA`/`ASIA` + 16 位大写字母数字、40 位 secret、JWT 三段 base64url；随机嵌入异常消息或嵌套结构 |
| P11 | FastAPI `TestClient`，随机 Origin 与配置列表 |
| P24 | stub DynamoDB 客户端按生成的错误类型抛出；`monkeypatch` 设置 Lambda 环境变量；断言 `MDR_STATE_FILE` 路径不存在、`LocalJsonRepository.__init__` 未被调用 |
| P25 | 错误码生成器：`TARGET_ACCESS_DENIED_CODES` 与 `st.text()` 的并集；来源从三类 `CallOrigin` 中抽样 |
| P26 | 随机 logger 名、级别、消息与 `extra`，嵌入凭证生成器的值；捕获 handler 输出流；环境变量随机组合 |

Phase 1–6 的属性（P13–P23、P27–P29）在对应阶段实施时编写：Approval 相关使用 moto DynamoDB 并以线程池模拟并发；Policy 相关使用本地 Cedar 评估器加载 `infra/policy/*.cedar`。

### 示例与冒烟测试（不使用属性测试）

| 类别 | 内容 | 需求 |
|---|---|---|
| 冒烟 | `git log` 存在快照提交；`.gitignore` 含 5 个条目；`requirements-dev.txt` 每行为 `==` 固定版本且包含必需包；基线记录文件存在且含四项结果 | 1.1–1.5 |
| 示例 | 构造一个必然失败的 pytest 用例运行基线脚本：基线记录逐条列出该失败项并标注“推迟到 Requirement 6”，且 lint、build、synth 三项仍有结果记录 | 1.6–1.8 |
| 示例 | Phase 0 任务守卫：模拟用户拒绝或超时未响应，任务状态为“已终止（未获确认）”，未调用 LOCAL_MODE 模拟或其他替代命令 | 7.2、7.5 |
| 冒烟 | 子进程在无 AWS 环境中导入所有 handler 与 `mdr_core` 模块，无 `NoRegionError` | 2.7、6.2 |
| 冒烟/集成 | `cdk synth` 成功；Lambda 资产目录含 `mdr_core/`、不含 `.mdr-state.json`；CDK assertions 检查三个 Lambda（含 Compliance）的 handler 与 `STATE_BACKEND=dynamodb`、`LOCAL_MODE=false`、`STATE_TABLE_NAME` 解析为 `MDR-DeploymentState` | 4.1–4.5 |
| 示例 | `lambdas/api/handler.py` 源码不含 `sys.path.insert` 与 `import local_store`；部署路径中无 `phase2-detection.yaml`、`phase4-response.yaml`、`mdr-response` 引用 | 2.9、4.2 |
| 示例 | 路由集合相等：Dev_Server `app.routes`（去掉 `/api` 前缀）= CDK 合成模板中的 `AWS::ApiGateway::Method` 路径集合 = `API_CONTRACT` | 5.1、5.2、5.3、5.7 |
| 示例 | Compliance Lambda 同时接受代理事件与 action 事件 | 2.3、5.2 |
| 示例 | 改写后的 `test_api_handler.py`、`test_orchestrator.py`、`test_compliance.py`；各 service 的 moto/stub 单元测试 | 6.1、6.3 |
| 冒烟 | LOCAL_MODE 冒烟：`/auth`、`/verify`、`/deploy/p1`–`/deploy/p4`、`/status/all`、`/check/p1`–`/check/p3` | 6.5 |
| 示例 | 未设置 `MDR_DEV_HOST` 时绑定 `127.0.0.1`；配置 `MDR_ALLOWED_ORIGINS=*` 启动失败 | 7.3、7.4 |
| 示例 | 生产配置下 `/cleanup`、`/cleanup/retry` 返回 `OPERATION_DISABLED` | §6 设计决议 |
| 示例 | `verify_connection` 返回值不含 `Credentials` | 13.1 |
| 冒烟 | secret 扫描无命中 | 13.3 |
| Phase 0 完成门禁 | `pytest`、`npm run lint`、`npm run build`、`cdk synth` 全部通过 | 6.4 |

后续阶段的集成与评估测试：Gateway Target 与 Inbound JWT 配置（9.1、9.2）、Runtime `/ping` 与 `/invocations`（10.1）、Memory 隔离与 Guardrails（10.6、10.7）、OTEL Trace（10.8）、Step Functions 长任务轮询（11.7）、删除后实时验证（12.5）、16 类离线评估场景与灰度流程（15.1、15.4）。这些测试在测试账户中执行，执行前需要用户确认。

### Phase 0 验证命令

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt && pip install -e .
pytest -q
(cd frontend && npm ci && npm run lint && npm run build)
npx cdk synth > /tmp/cdk-synth.log 2>&1 && tail -n 20 /tmp/cdk-synth.log
```

只允许运行上述本地命令；不运行 `cdk deploy`、`agentcore deploy` 或任何写入真实 AWS 账户的命令。
