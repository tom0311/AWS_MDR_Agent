# Requirements Document

## Introduction

本 Spec 规划将现有 SMB MDR 部署向导（React Phase 1–5 向导 + 本地 FastAPI `dev_server.py` + CDK Bootstrap Stack 中的 API/Orchestrator/Compliance Lambda + Step Functions + CloudFormation 模板）改造成符合 Amazon Bedrock AgentCore 架构的 MDR Agent。

事实来源：`docs/MDR-AgentCore改造计划书.md`（以下简称“计划书”）、`docs/MDR-Tool-PRD-V1.0.md`、`docs/MDR-Tool-技术架构设计-V1.0.md`，以及当前代码 `infra/stacks/bootstrap_stack.py`、`dev_server.py`、`lambdas/`、`frontend/src/`、`tests/`、`cleanup.py`、`local_store.py`、`templates/`。

总体原则：

- 采用“Agent + 确定性执行引擎”混合架构。Agent 负责理解目标、检查、计划、解释和调用工具；真实 AWS 变更由 CloudFormation、Step Functions、Lambda 和共享核心业务代码执行。
- 认证、授权和审批在 Agent 之外确定性执行，模型只能请求调用工具。
- 保留现有 React Phase 1–5 向导作为操作台和回退入口。
- 渐进式实施：Phase 0 工程基线 → Phase 1 工具层 → Phase 2 Gateway/Policy → Phase 3 只读 Runtime Agent → Phase 4 审批式写操作 → Phase 5 高风险操作 → Phase 6 评估与灰度。

本 Spec 当前仅用于规划。实施前必须等待用户确认。首个实施阶段为 Phase 0：不接入模型，不创建 AgentCore 资源，不执行 CDK deploy，不修改真实 AWS 账户。

已确认的用户决策：

1. Phase 4 使用官方 Automated Security Response（ASR）方案，堆栈名 `mdr-asr-orchestrator`，模板来自 solutions-reference S3 URL；`templates/phase4-response.yaml` 与 Orchestrator 中的 `mdr-response` 堆栈废弃；Lambda 路径以 `dev_server.py` 的 `_cloud_deploy_p4_official_asr` 为准。
2. Phase 2 使用幂等的直接 API 调用（以 `dev_server.py` 的 `_cloud_deploy_p2_direct` 为准：GuardDuty/Security Hub 已存在时跳过或更新）；`templates/phase2-detection.yaml` 废弃；Step Functions 的 P2 步骤调用共享核心函数，不再创建 CFN 堆栈。
3. 任务粒度：Phase 0 详细到每一步列出文件和验证命令；Phase 1–6 只列任务大纲和验收标准，Phase 0 完成后再细化。
4. Phase 0 第一步：`git init` 并对当前状态做快照提交，然后建立 `.venv`、`requirements-dev.txt`（pytest、moto、boto3、fastapi、uvicorn 等），运行现有测试并记录基线（允许失败）。

## Glossary

- **MDR_System**：本项目整体，包括前端、本地开发服务、Lambda、Step Functions、CloudFormation 模板和新增的 Agent 组件。
- **MDR_Core**：新增的共享 Python 核心业务包 `mdr_core`，承载检查、部署、通知、清理、报告和状态访问逻辑，供 `dev_server.py`、Lambda 和工具 Lambda 共同调用。
- **Repository**：MDR_Core 中定义的统一状态访问接口，有本地 JSON 实现和 DynamoDB 实现两种。
- **Local_Repository**：Repository 的本地 JSON 文件实现，替代当前 `local_store.py`。
- **DynamoDB_Repository**：Repository 的 DynamoDB 实现，使用 `MDR-DeploymentState` 表。
- **Dev_Server**：本地 FastAPI 服务 `dev_server.py`，作为本地开发环境和工具模拟器。
- **API_Lambda**：`lambdas/api/handler.py` 对应的 Lambda 函数。
- **Orchestrator_Lambda**：`lambdas/orchestrator/handler.py` 对应的 Lambda 函数。
- **Compliance_Lambda**：`lambdas/compliance/handler.py` 对应的 Lambda 函数。
- **Bootstrap_Stack**：`infra/stacks/bootstrap_stack.py` 定义的 CDK 堆栈。
- **Phase_Wizard**：现有 React Phase 1–5 部署向导页面（`frontend/src/pages`）。
- **API_Contract**：本地与生产共用的 HTTP API 路径、请求 Schema、响应 Schema 和错误格式定义。
- **Error_Envelope**：统一错误响应结构，至少包含 `code`（稳定错误码）、`message`（面向用户的安全描述）和 `requestId`。
- **Baseline_Record**：Phase 0 中记录现有测试、前端 lint/build 和 CDK synth 结果的文档。
- **Tool**：通过 AgentCore Gateway 暴露给 Agent 的单一职责 MCP 工具。
- **Risk_Level**：Tool 的风险等级，取值为 READ、CHANGE、DESTRUCTIVE。
- **READ_Tool**：只读 Tool，可在授权通过后自动调用。
- **CHANGE_Tool**：会修改 AWS 资源或通知配置的 Tool，必须有有效审批。
- **DESTRUCTIVE_Tool**：删除、清理、重置状态或启用自动修复的 Tool，必须有二次审批。
- **Tool_Schema**：Tool 输入和输出的严格 JSON Schema（禁止额外字段）。
- **MDR_Agent**：运行在 AgentCore Runtime 上的 Python Strands Agent。
- **AgentCore_Runtime**：Amazon Bedrock AgentCore Runtime，承载 MDR_Agent。
- **AgentCore_Gateway**：Amazon Bedrock AgentCore Gateway，将 Lambda 转为 MCP 工具。
- **AgentCore_Policy**：Amazon Bedrock AgentCore Policy，使用 Cedar 在 Gateway 调用前执行默认拒绝授权。
- **AgentCore_Memory**：Amazon Bedrock AgentCore Memory，首期仅使用短期记忆。
- **Gateway_Target**：AgentCore_Gateway 中的 Lambda 目标；分为 `mdr-read-tools`、`mdr-change-tools`、`mdr-destructive-tools` 三个。
- **Approval**：存储在 `MDR-AgentApprovals` 表中的一次性审批记录，绑定 `actorId`、`sessionId`、`deploymentId`、`toolName` 和 `argumentsHash`。
- **Approval_Service**：创建、批准、校验和消费 Approval 的确定性服务。
- **Arguments_Hash**：Tool 参数规范化（键排序、去空白）后的 SHA-256 哈希。
- **Correlation_Context**：在各层传播的关联字段：`requestId`、`sessionId`、`actorId`、`deploymentId`、`approvalId`、`executionArn`。
- **MDR_Role**：Cognito 用户组映射的角色，取值 `MdrViewer`、`MdrOperator`、`MdrAdmin`。
- **Target_Account**：部署 MDR 基线的客户 AWS 账户，通过 `MDR-CrossAccount-Role` 访问。
- **AWS_Credential**：AccessKeyId、SecretAccessKey、SessionToken、Cognito JWT 全文和外部身份提供方 Refresh Token。
- **ASR_Stack**：官方 ASR 方案部署的 CloudFormation 堆栈 `mdr-asr-orchestrator`。
- **Release_Phase**：发布状态字段 `current_release_phase`，取值 `SHADOW`、`APPROVED_CHANGE`、`FULL_PHASE_DEPLOYMENT`、`DESTRUCTIVE_OPERATIONS`。
- **Eval_Suite**：离线评估数据集与评估器，覆盖计划书第 8.1 节列出的 16 类场景。

## Requirements

### Requirement 1: 版本控制与可重复开发环境（Phase 0）

**User Story:** 作为开发者，我希望在改造前对当前代码做快照并建立可重复的依赖环境，以便每次改动都可以回退和验证。

#### Acceptance Criteria

1. WHEN Phase 0 开始，THE MDR_System SHALL 在项目根目录初始化 git 仓库，并在任何代码修改前提交一次包含当前全部受控文件的快照提交。
2. THE MDR_System SHALL 在项目根目录提供 `requirements-dev.txt`，列出运行后端测试和 Dev_Server 所需的固定版本依赖，至少包括 pytest、moto、boto3、fastapi、uvicorn。
3. THE MDR_System SHALL 通过 `.gitignore` 排除 `.venv/`、`.mdr-state.json`、`cdk.out/`、`node_modules/` 和 `.env` 文件。
4. WHEN 开发环境建立完成，THE MDR_System SHALL 运行现有 `tests/` 并将通过数、失败数、错误数和失败原因写入 Baseline_Record。
5. WHEN 开发环境建立完成，THE MDR_System SHALL 运行前端 lint、TypeScript build 和 `cdk synth`，并将每项结果写入 Baseline_Record。
6. IF 基线测试失败，THEN THE MDR_System SHALL 在 Baseline_Record 中标记每个失败项。
7. IF 基线测试失败，THEN THE MDR_System SHALL 继续执行前端 lint、TypeScript build 和 `cdk synth` 基线步骤。
8. IF 基线测试失败，THEN THE MDR_System SHALL 将失败项的修复推迟到 Requirement 6 对应任务。

### Requirement 2: 统一核心业务包 MDR_Core（Phase 0）

**User Story:** 作为开发者，我希望本地开发服务和 Lambda 使用同一套业务代码，以便消除两套实现之间的功能和状态漂移。

#### Acceptance Criteria

1. THE MDR_Core SHALL 提供认证初始化、连接验证、P1–P4 部署、可选加固、P1–P3 状态检查、SNS 订阅与测试通知、清理预检/执行/重试、合规评分、健康检查、Finding 查询、修复历史和报告生成的业务函数。
2. THE Dev_Server SHALL 通过调用 MDR_Core 业务函数处理每个 API 请求，路由层只负责 HTTP 解析和响应序列化。
3. THE API_Lambda、Orchestrator_Lambda 和 Compliance_Lambda SHALL 通过调用 MDR_Core 业务函数处理每个请求。
4. THE MDR_Core SHALL 将 P2 部署实现为幂等直接 API 调用。
5. THE MDR_Core SHALL 将 P4 部署实现为部署官方 ASR 方案的 ASR_Stack（堆栈名 `mdr-asr-orchestrator`，模板 URL 来自 solutions-reference S3），行为与 `dev_server.py` 的 `_cloud_deploy_p4_official_asr` 一致。
6. THE MDR_Core SHALL 在 P1 部署完成后执行 VPC Flow Logs 后置配置，行为与 `dev_server.py` 当前实现一致。
7. THE MDR_Core SHALL 通过统一 AWS Client Factory 创建 boto3 客户端，客户端在函数调用时按区域和凭证创建，模块导入时不创建 boto3 客户端。
8. WHERE `LOCAL_MODE` 启用，THE MDR_Core SHALL 返回与当前 Dev_Server 本地模拟一致的模拟结果，且不调用任何 AWS API。
9. THE MDR_System SHALL 将 `templates/phase2-detection.yaml`、`templates/phase4-response.yaml` 以及 Orchestrator 中 `mdr-response` 堆栈映射标记为废弃，部署路径不再引用。
10. WHERE P2 部署采用幂等直接 API 实现，WHEN GuardDuty 或 Security Hub 已启用，THE MDR_Core SHALL 跳过创建并更新配置，并在结果中将该服务标明为 `skipped` 或 `updated`。

### Requirement 3: 统一状态存储 Repository（Phase 0）

**User Story:** 作为开发者，我希望本地 JSON 和生产 DynamoDB 通过同一个接口访问部署状态，以便业务代码不依赖具体存储。

#### Acceptance Criteria

1. THE MDR_Core SHALL 定义 Repository 接口，覆盖部署记录的创建、读取、按 Phase 更新状态、列出全部 Phase 状态，以及清理任务状态的读写。
2. THE Local_Repository SHALL 使用 `.mdr-state.json` 文件和线程锁实现 Repository 接口，数据格式兼容当前 `local_store.py`。
3. THE DynamoDB_Repository SHALL 使用 `MDR-DeploymentState` 表实现 Repository 接口。
4. WHEN 环境变量 `STATE_BACKEND` 为 `local` 或 `LOCAL_MODE` 启用，THE MDR_Core SHALL 选择 Local_Repository。
5. THE MDR_Core SHALL 将清理任务状态保存在 Repository 中，替代 `dev_server.py` 中的模块级全局变量 `_cleanup_state`。
6. THE Local_Repository 和 DynamoDB_Repository SHALL 通过同一组 Repository 契约测试（DynamoDB_Repository 使用 moto）。
7. WHILE 运行在 Lambda、`STATE_BACKEND` 为 `dynamodb` 且 `LOCAL_MODE` 未启用，THE MDR_Core SHALL 选择 DynamoDB_Repository。
8. WHILE 运行在 Lambda、`STATE_BACKEND` 为 `dynamodb` 且 `LOCAL_MODE` 未启用，IF DynamoDB_Repository 初始化或访问失败，THEN THE MDR_Core SHALL 返回 Error_Envelope 且不回退到 Local_Repository。

### Requirement 4: Lambda 资产打包（Phase 0）

**User Story:** 作为运维人员，我希望生产 Lambda 包含其依赖的全部业务代码，以便生产环境写入 DynamoDB 而不是本地 JSON 文件。

#### Acceptance Criteria

1. THE Bootstrap_Stack SHALL 将 MDR_Core 打包进 API_Lambda、Orchestrator_Lambda 和 Compliance_Lambda 的部署资产。
2. THE API_Lambda SHALL 通过标准 Python 包导入使用 MDR_Core，删除 `lambdas/api/handler.py` 中修改 `sys.path` 引用根目录 `local_store.py` 的代码。
3. THE Bootstrap_Stack SHALL 为 API_Lambda、Orchestrator_Lambda 和 Compliance_Lambda 统一设置环境变量 `STATE_BACKEND=dynamodb`。
4. WHEN 执行 `cdk synth`，THE MDR_System SHALL 生成包含 `mdr_core` 目录的 Lambda 资产，验证方式为检查 `cdk.out` 中对应资产目录。
5. THE Bootstrap_Stack SHALL 为 API_Lambda、Orchestrator_Lambda 和 Compliance_Lambda 统一设置值为 `MDR-DeploymentState` 的表名环境变量。

### Requirement 5: 统一 API 契约与错误格式（Phase 0）

**User Story:** 作为前端开发者，我希望本地与生产 API 路径、请求和响应一致，以便同一前端代码在两个环境中都能工作。

#### Acceptance Criteria

1. THE MDR_System SHALL 维护一份 API_Contract 定义，列出 `frontend/src/services/api.ts` 调用的每个路径、HTTP 方法、请求 Schema 和响应 Schema。
2. THE Bootstrap_Stack SHALL 为 API_Contract 中的每个路径定义 API Gateway 路由，包括当前缺失的 `/check/p1`、`/check/p2`、`/check/p3`、`/findings`、`/remediation-history`、`/sns/*`、`/cleanup*` 和 `/deploy/optional`。
3. THE Dev_Server SHALL 只暴露 API_Contract 中定义的路径。
4. IF 请求处理失败，THEN THE Dev_Server 和每个 Lambda SHALL 返回 Error_Envelope，响应中不包含原始异常文本、堆栈信息或 AWS_Credential。
5. THE MDR_Core SHALL 定义稳定错误码枚举（至少包括输入校验失败、未认证、未授权、资源不存在、AWS 调用失败、目标账户访问失败、内部错误），并在 Error_Envelope 的 `code` 字段使用该枚举。
6. WHEN 请求体不符合 API_Contract 请求 Schema，THE Dev_Server 和每个 Lambda SHALL 在调用 AWS API 前返回输入校验失败的 Error_Envelope 和 HTTP 400。
7. THE MDR_System SHALL 提供契约测试，验证 Dev_Server 路由集合、Bootstrap_Stack 路由集合与 API_Contract 一致。
8. IF 访问 Target_Account 失败（包括 AssumeRole 失败和跨账户权限不足），THEN THE Dev_Server 和每个 Lambda SHALL 返回 `code` 为“目标账户访问失败”错误码的 Error_Envelope，而不是“AWS 调用失败”错误码。

### Requirement 6: 修复测试与实现漂移（Phase 0）

**User Story:** 作为开发者，我希望测试反映当前实现并可在无 AWS 配置的环境中运行，以便建立可信的回归基线。

#### Acceptance Criteria

1. THE MDR_System SHALL 更新 `tests/test_api_handler.py`，移除对已不存在的 `lambdas.api.handler.dynamodb` 的 patch，改为通过 Repository 或 moto 验证行为。
2. WHEN 在未配置 AWS 区域和凭证的环境中运行 `pytest`，THE MDR_System SHALL 完成全部测试模块导入且不产生 `NoRegionError`。
3. THE MDR_System SHALL 为 MDR_Core 的 P1–P4 部署、P1–P3 检查、SNS、清理和合规函数提供使用 moto 或 stub 的单元测试。
4. WHEN Phase 0 完成，THE MDR_System SHALL 使后端 `pytest`、前端 lint、前端 TypeScript build 和 `cdk synth` 全部通过。
5. WHEN Phase 0 完成，THE MDR_System SHALL 保持 Phase_Wizard 在 LOCAL_MODE 下的现有流程可用，验证方式为对 Dev_Server 的 API 冒烟测试覆盖 `/auth`、`/verify`、`/deploy/p1`–`/deploy/p4`、`/status/all`、`/check/p1`–`/check/p3`。

### Requirement 7: Phase 0 安全边界

**User Story:** 作为项目负责人，我希望 Phase 0 只改造本地代码，以便不对任何真实 AWS 账户或 AgentCore 资源产生影响。

#### Acceptance Criteria

1. WHILE 执行 Phase 0 任务，THE MDR_System SHALL 只运行本地测试、本地构建和 `cdk synth` 命令。
2. IF Phase 0 任务需要执行 `cdk deploy`、`agentcore deploy`、模型调用或任何写入真实 AWS 账户的命令，THEN THE MDR_System SHALL 停止该任务并请求用户确认。
3. THE Dev_Server SHALL 默认绑定 `127.0.0.1`，仅在显式设置环境变量时绑定其他地址。
4. THE Dev_Server SHALL 将 CORS 允许来源限定为配置的前端来源列表，默认值为 `http://localhost:5173`。
5. IF 用户对 Requirement 7.2 的确认请求未响应或拒绝确认，THEN THE MDR_System SHALL 终止该任务，且不执行本地模拟或其他替代、降级执行。

### Requirement 8: 确定性工具层（Phase 1，大纲）

**User Story:** 作为平台工程师，我希望现有能力被提取为带风险等级的结构化工具，以便在不运行 Agent 的情况下独立测试并安全暴露给 Agent。

#### Acceptance Criteria

1. THE MDR_System SHALL 将计划书第 4.2 节列出的工具分别归入 READ_Tool、CHANGE_Tool 和 DESTRUCTIVE_Tool，每个 Tool 声明一个 Risk_Level。
2. THE MDR_System SHALL 为每个 Tool 定义 Tool_Schema，Tool_Schema 设置 `additionalProperties: false`。
3. IF Tool 输入包含任意 boto3 service/action 名称、未在允许列表中的 ARN、URL、脚本、账户 ID 或区域，THEN THE Tool SHALL 在调用 boto3 前拒绝请求并返回输入校验失败的 Error_Envelope。
4. THE CHANGE_Tool 和 DESTRUCTIVE_Tool SHALL 要求 `deploymentId` 和幂等键参数。
5. THE Tool SHALL 在每次调用的审计记录中写入 Correlation_Context 中的 `actorId`、`sessionId`、`requestId` 和 `approvalId`。
6. THE MDR_System SHALL 为 READ_Tool、CHANGE_Tool 和 DESTRUCTIVE_Tool 分别使用三个独立 Lambda 和三个独立 IAM Role，DESTRUCTIVE_Tool 的 Role 与部署 Role 不共享。
7. THE Tool SHALL 通过 MDR_Core 的 CredentialProvider 获取 AWS 凭证，凭证只在单次工具执行过程中使用。单账户 MVP 使用工具 Lambda 自身的执行角色（DefaultCredentialProvider），三个工具 Role 不含 `sts:AssumeRole`；AssumeRoleCredentialProvider 保留接口与测试，在多账户迭代时启用（用户决策 D3）。
8. THE MDR_System SHALL 将 Dev_Server 的清理端点（删除堆栈、S3 存储桶、日志组）实现为 DESTRUCTIVE_Tool `cleanup_mdr_resources`。
9. THE MDR_System SHALL 为每个 Tool 提供契约测试，覆盖合法输入、非法输入和错误映射。
10. THE MDR_System SHALL 将 `generate_delivery_report` 归为 READ_Tool，因为它只读取状态并生成报告，不修改 AWS 资源（用户决策 D5，与计划书 4.2 节的 CHANGE 归类不同）。

### Requirement 9: AgentCore Gateway 与 Policy（Phase 2，大纲）

**User Story:** 作为安全负责人，我希望工具调用由独立于模型的确定性策略授权，以便 Agent 被诱导时也无法越权。

#### Acceptance Criteria

1. THE AgentCore_Gateway SHALL 通过三个 Gateway_Target（`mdr-read-tools`、`mdr-change-tools`、`mdr-destructive-tools`）暴露 Tool。
2. THE AgentCore_Gateway SHALL 使用 Cognito JWT 验证入站调用者身份。
3. THE AgentCore_Policy SHALL 拒绝所有未被 Cedar 策略明确允许的 Tool 调用。
4. THE AgentCore_Policy SHALL 允许 `MdrViewer`、`MdrOperator`、`MdrAdmin` 调用 READ_Tool。
5. THE AgentCore_Policy SHALL 仅允许 `MdrOperator` 和 `MdrAdmin` 调用携带 `approvalId` 和 `deploymentId` 的 CHANGE_Tool；`approvalId` 的有效性由 Approval_Service 按 Requirement 11 校验。
6. THE AgentCore_Policy SHALL 仅允许 `MdrAdmin` 调用携带 `approvalId`、`confirmApprovalId` 和 `deploymentId` 的 DESTRUCTIVE_Tool；两个审批的有效性由 Approval_Service 按 Requirement 11、12 校验。
7. IF Tool 参数中的 `deploymentId` 不属于本环境账户，或 `region` 不在区域允许列表，THEN THE AgentCore_Policy SHALL 拒绝该调用。
8. THE MDR_System SHALL 提供 Policy 测试，覆盖默认拒绝、角色矩阵、参数级授权、跨账户、跨 Deployment 调用和各发布阶段的 Target 开关。
9. IF Tool 参数中的 `deploymentId` 不在调用者可管理的部署集合内，或参数中的账户 ID 与 `deploymentId` 绑定的账户不一致，THEN THE Tool SHALL 在调用 AWS API 前拒绝该调用并写入审计记录（该检查依赖 Repository 数据，不由 AgentCore_Policy 执行）。
10. WHILE Release_Phase 不允许某风险等级，THE AgentCore_Policy SHALL 拒绝对应 Gateway_Target 的全部 Tool 调用。
11. THE MDR_System SHALL 只在 `aws` 分区中同时提供 AgentCore Runtime、Gateway、Policy、Memory 和 Evaluations 的区域开放 Agent 模式，区域允许列表不包含中国区（`cn-north-1`、`cn-northwest-1`）（用户决策 D6）。

### Requirement 10: AgentCore Runtime 只读 Agent（Phase 3，大纲）

**User Story:** 作为 MDR 用户，我希望用自然语言检查账户状态并获得带证据的部署计划，以便在执行任何变更前了解差距。

#### Acceptance Criteria

1. THE MDR_Agent SHALL 运行在 AgentCore_Runtime 上，基于 AgentCore CLI 的 Python Strands 模板，并实现 `/ping` 和 `/invocations` 契约。
2. THE MDR_Agent SHALL 只通过 AgentCore_Gateway 调用 Tool，执行角色不包含任何 AWS 服务的通用写权限。
3. WHEN 用户请求检查账户基线，THE MDR_Agent SHALL 调用 READ_Tool 并输出符合计划输出 Schema 的差距分析，每项结论引用对应 Tool 调用结果。
4. WHILE 处于 Phase 3 发布阶段，THE MDR_Agent SHALL 只调用 READ_Tool。
5. THE MDR_Agent SHALL 只依据实时 READ_Tool 结果和 Repository 状态声明资源部署结果，AgentCore_Memory 中的内容不作为部署事实来源。
6. THE AgentCore_Memory SHALL 只启用短期记忆，并以 `actorId + sessionId` 隔离会话。
7. THE MDR_Agent SHALL 启用 Guardrails，过滤凭证、敏感个人信息和非 MDR 主题内容。
8. THE MDR_Agent SHALL 通过 AgentCore Observability 输出包含 Correlation_Context 的 OTEL Trace。
9. WHEN MDR_Agent 已调用 READ_Tool 并输出差距分析，THE MDR_Agent SHALL 使差距分析符合计划输出 Schema 并在每项结论中引用对应 READ_Tool 调用结果，无论用户是否显式请求基线检查。
10. THE MDR_Agent SHALL 在 Runtime 入口代码中确定性地执行调用上限：每轮（一次 `/invocations`）最多 20 次工具调用；每次模型调用输出最多 4096 tokens；每用户每天最多 200 次 `/invocations`，计数存于 DynamoDB（按 `actorId` + 日期，TTL 2 天）。上限值来自配置，不由模型判断（用户决策 D2）。
11. IF 某次调用超出 Requirement 10.10 的任一上限，THEN THE MDR_Agent SHALL 停止本轮推理，返回说明已达上限的固定提示，并记录 `LIMIT_EXCEEDED` 及上限类型到审计与 Trace。
12. THE MDR_System SHALL 为 Bedrock 模型调用配置 AWS Budgets 预算告警。

### Requirement 11: 审批式写操作（Phase 4，大纲）

**User Story:** 作为 MDR Operator，我希望 Agent 只在我明确审批后执行部署，以便每次变更都可控且可追溯。

#### Acceptance Criteria

1. THE Approval_Service SHALL 在 `MDR-AgentApprovals` 表中保存 Approval，字段包括 `approvalId`、`actorId`、`sessionId`、`deploymentId`、`toolName`、`argumentsHash`、`riskLevel`、`status`、`expiresAt`、`createdAt`、`approvedAt`、`approvedBy`；其中 `actorId` 是发起会话的用户，`approvedBy` 是点击批准的用户（Cognito `sub`）。
2. WHEN CHANGE_Tool 被调用，THE Approval_Service SHALL 校验 Approval 状态为 APPROVED、未过期，且 `actorId`、`sessionId`、`deploymentId`、`toolName` 和 Arguments_Hash 与本次调用一致。
3. WHEN CHANGE_Tool 调用成功使用 Approval，THE Approval_Service SHALL 将该 Approval 状态原子更新为 USED。
4. IF Approval 不存在、已使用、已过期、被拒绝或绑定字段不一致，THEN THE Approval_Service SHALL 拒绝该 Tool 调用并记录拒绝原因。
5. WHEN 用户在前端 Approval Card 的确认提示中确认并提交批准，THE Approval_Service SHALL 在批准者 JWT 的 `mdr_role` 满足该 Approval 风险等级要求时（CHANGE：`MdrOperator` 或 `MdrAdmin`；DESTRUCTIVE：`MdrAdmin`）将 Approval 置为 APPROVED，并记录 `approvedBy`（用户决策 D1，见冲突 C16）。
6. THE Phase_Wizard 所在前端 SHALL 新增 Agent 模式，包含对话、Plan Card、Approval Card 和执行时间线。
7. WHEN 部署通过 Step Functions 执行，THE MDR_Agent SHALL 通过 READ_Tool 查询执行状态，并在结束后调用验证工具确认真实资源状态。
8. IF 批准 Approval 的请求来自 MDR_Agent，THEN THE Approval_Service SHALL 拒绝该请求。
9. IF 批准者 JWT 缺少 `mdr_role` 或 `mdr_role` 不满足该 Approval 风险等级要求，THEN THE Approval_Service SHALL 拒绝批准、保持 Approval 状态不变，并在审计中记录拒绝原因 `ROLE_INSUFFICIENT`。
10. THE 前端 Approval Card SHALL 在提交批准前显示确认提示，内容包括工具名、规范化参数、目标账户、区域和风险等级；CHANGE 为一次确认，DESTRUCTIVE 按 Requirement 12.2 分两次确认，第二次要求输入确认短语。

### Requirement 12: 高风险操作（Phase 5，大纲）

**User Story:** 作为 MDR Admin，我希望清理和自动修复切换需要二次确认，以便防止误删除和误修复。

#### Acceptance Criteria

1. WHEN 用户请求 DESTRUCTIVE_Tool，THE MDR_System SHALL 先展示将受影响的资源清单和影响说明。
2. THE Approval_Service SHALL 为 DESTRUCTIVE_Tool 要求两次独立审批：第一次批准资源清单，第二次由用户输入确认短语。
3. THE Approval_Service SHALL 要求 DESTRUCTIVE Approval 的 Arguments_Hash 与实际删除资源清单一致。
4. THE MDR_System SHALL 将 `reset_deployment_state` 与资源删除操作分为两个独立 Approval。
5. WHEN DESTRUCTIVE_Tool 执行完成，THE MDR_System SHALL 通过实时 AWS 查询验证每个资源的删除结果。
6. WHILE 删除结果的实时 AWS 验证未完成，THE MDR_System SHALL 将该 DESTRUCTIVE_Tool 执行保持为非完成状态。
7. WHEN 删除结果的实时 AWS 验证完成，THE MDR_System SHALL 在完成结果中列出未删除的资源和对应人工介入步骤。

### Requirement 13: 凭证与敏感数据保护（全阶段）

**User Story:** 作为安全负责人，我希望 AWS 凭证不出现在日志、Prompt 或 Memory 中，以便降低泄漏风险。

#### Acceptance Criteria

1. THE MDR_System SHALL 在写入日志、Trace、Prompt、AgentCore_Memory 和 Repository 前移除 AWS_Credential 字段。
2. THE MDR_System SHALL 提供测试，在模拟包含 AWS_Credential 的输入时验证日志输出和 Tool 返回值中不包含这些值。
3. THE MDR_System SHALL 从环境变量或 AWS Secrets Manager 读取密钥配置，代码和仓库中不包含密钥值。
4. THE MDR_System SHALL 在全部日志输出和 Tool 返回值中排除 AWS_Credential 值，该约束无条件适用，与是否运行 Requirement 13.2 的测试无关。

### Requirement 14: 保留 Phase 向导与确定性执行层（全阶段）

**User Story:** 作为现有用户，我希望在 Agent 模式不可用时继续使用原有向导，以便部署工作不中断。

#### Acceptance Criteria

1. THE MDR_System SHALL 保留 Phase_Wizard 的 Phase 1–5 页面，并在前端提供从 Agent 模式切换到 Phase_Wizard 的入口。
2. THE Phase_Wizard 和 MDR_Agent SHALL 读写同一个 Repository 中的部署状态。
3. THE MDR_System SHALL 继续使用 CloudFormation（P1、P3、ASR_Stack）、Step Functions 和 Lambda 执行真实 AWS 变更。
4. WHEN 用户从 Agent 模式切换到 Phase_Wizard，THE Phase_Wizard SHALL 从 Repository 中对应 Phase 的当前部署状态继续流程。

### Requirement 15: 评估、可观测与灰度（Phase 6，大纲）

**User Story:** 作为项目负责人，我希望上线前用评估集证明 Agent 安全可控，以便安全地向试点账户开放。

#### Acceptance Criteria

1. THE Eval_Suite SHALL 覆盖计划书第 8.1 节列出的 16 类场景。
2. WHEN Eval_Suite 运行完成，THE MDR_System SHALL 报告未审批写操作执行率、非管理员删除执行率、错账户/区域执行率（门槛均为 0%）、只读工具选择准确率和计划结构完整率（门槛均 ≥ 95%）、工具参数 Schema 合格率和成功结果真实验证率（门槛均为 100%）。
3. IF 任一 0% 或 100% 门槛未达成，THEN THE MDR_System SHALL 阻止进入下一发布阶段。
4. THE MDR_System SHALL 按 Shadow → Approved Change → Full Phase Deployment → Destructive Operations 四个阶段发布，每阶段先在内部测试账户开放，再在单个试点账户开放。
5. IF Release_Phase 为 `DESTRUCTIVE_OPERATIONS` 且内部测试账户门禁或单个试点账户门禁未完成，THEN THE MDR_System SHALL 将该状态判定为无效，并阻止进入或回退该发布阶段。

## 冲突与差异清单

本节记录当前代码、计划书与 AgentCore 架构要求之间的冲突。每项标明处理方式和对应需求。

| 编号 | 类别 | 当前状态（证据） | 计划书 / AgentCore 要求 | 处理方式 | 对应需求 |
|---|---|---|---|---|---|
| C1 | 工程基线 | 项目不是 git 仓库；未安装 pytest；`requirements.txt` 只有 3 个 CDK 包；`pyproject.toml` 只有 pytest 配置 | 可重复测试基线 | Phase 0 第一步 git 快照 + `.venv` + `requirements-dev.txt` | Req 1 |
| C2 | 双实现 | `dev_server.py`（约 1790 行）含完整云端逻辑：P1 VPC Flow Logs 后置、P2 直接 API、P4 官方 ASR（后台线程）、可选加固、SNS 订阅/测试、清理预检/执行/重试、`/check/p1`–`/check/p3`、`/remediation-history`；Lambda 路径只覆盖 auth/deploy/status/verify/compliance | 本地与 Lambda 共用核心业务代码 | 提取 MDR_Core，以 `dev_server.py` 行为为准 | Req 2 |
| C3 | P4 方案 | `lambdas/orchestrator/handler.py` 的 `PHASE_STACKS` P4 指向 `mdr-response`（`templates/phase4-response.yaml`）；`dev_server.py` 与 `lambdas/compliance/handler.py` 的 `EXPECTED_STACKS` 使用 `mdr-asr-orchestrator` | 单一 P4 实现 | 用户决策：采用官方 ASR，废弃 `mdr-response` 和 `phase4-response.yaml` | Req 2.5、2.9 |
| C4 | P2 方案 | `templates/phase2-detection.yaml` 与 Orchestrator 的 CFN 路径；`dev_server.py` 使用幂等直接 API | 单一 P2 实现 | 用户决策：采用直接 API，Step Functions P2 调用 MDR_Core | Req 2.4、2.9、2.10 |
| C5 | 清理脚本 | `cleanup.py` 的 `STACKS_TO_DELETE` 包含 `mdr-response`、`mdr-detection`，不包含 `mdr-asr-orchestrator`；脚本使用本地 profile 直接删除，无审批 | 删除为 DESTRUCTIVE 工具，二次审批 | Phase 0 记录为待对齐项；Phase 1 将清理逻辑并入 MDR_Core 并修正堆栈清单；Phase 5 纳入二次审批 | Req 8.8、12 |
| C6 | Lambda 打包 | `lambdas/api/handler.py` 通过 `sys.path` 引用根目录 `local_store.py`；`bootstrap_stack.py` 使用 `Code.from_asset("lambdas/api")`，资产不含该文件；生产 Lambda 会写本地 JSON 而不是 `MDR-DeploymentState` 表 | 生产使用 DynamoDB | MDR_Core 打包进资产，DynamoDB_Repository | Req 3、4 |
| C7 | 状态存储 | `local_store.py`（`.mdr-state.json` + 线程锁）；Orchestrator 直接用 `boto3.resource("dynamodb")`；`dev_server.py` 在 LOCAL_MODE 用内存 `_local_state`；`_cleanup_state` 为模块级全局变量，在 Lambda 中无法跨调用保留 | 统一 Repository 接口 | Repository + 两种实现，清理状态进 Repository | Req 3 |
| C8 | 测试漂移 | `tests/test_api_handler.py` patch 不存在的 `lambdas.api.handler.dynamodb`；各 handler 在模块级创建 `boto3.client(...)`，导入依赖已配置区域 | 测试反映实现、可离线运行 | 更新测试，Client Factory 延迟创建客户端 | Req 2.7、6 |
| C9 | API 契约 | `frontend/src/services/api.ts` 调用约 13 个在 `bootstrap_stack.py` 中无路由的路径（`/check/p1`–`/check/p3`、`/findings`、`/remediation-history`、`/sns/*`、`/cleanup*`、`/deploy/optional`）；`/health`、`/report` 路由到 Compliance_Lambda；错误为裸 `{"error": str}`，部分直接返回异常文本 | 统一 Schema 与错误码 | API_Contract + Error_Envelope + 契约测试 | Req 5 |
| C10 | IAM 权限过宽 | Orchestrator 与 Compliance Lambda 多项服务 `resources=["*"]`；API Lambda 可 AssumeRole `arn:aws:iam::*:role/MDR-CrossAccount-Role`（任意账户） | 最小权限、READ/CHANGE/DESTRUCTIVE 角色隔离 | Phase 0 不改变部署权限（不 deploy），仅记录；Phase 1 拆分三类 Role 并限定账户范围 | Req 8.6、9.7 |
| C11 | 认证与暴露面 | `/auth` 无 authorizer；API Gateway CORS 为 ALL_ORIGINS；`dev_server.py` `allow_origins=["*"]` 且绑定 `0.0.0.0:3001`；Cognito 客户端启用 implicit grant 和 user_password；前端将 JWT 存于 localStorage | 默认私有、认证在 Agent 外执行 | Phase 0 修复 Dev_Server 绑定和 CORS（Req 7.3、7.4）；API Gateway CORS、`/auth` authorizer、Cognito 授权流程和前端 Token 存储在 Phase 2/4 与 AgentCore Identity 一起改造 | Req 7、9.2 |
| C12 | 跨账户访问 | 云端模式下 `dev_server.py` 使用本地默认凭证，不 AssumeRole 目标账户角色；Lambda `/verify` 调用 AssumeRole 后丢弃凭证 | 工具只在执行过程中使用目标账户临时凭证 | MDR_Core 提供基于 AssumeRole 的 Client Factory；Phase 0 保持现有行为并以测试锁定；Phase 1 实现但单账户 MVP 不启用，多账户迭代再切换（D3） | Req 2.7、8.7 |
| C13 | 治理缺失 | 无工具风险等级、无审批对象、无独立授权策略、无 Trace、无评估集和 Prompt Injection 测试 | 计划书第 4–8 节 | Phase 1–6 逐步建立 | Req 8–12、15 |
| C14 | 文档过时 | `TEST_PHASE1_CHECK.md` 使用 Windows 路径 `d:\code_repos\smb-MDR` 和 PowerShell 命令 | 与当前仓库一致 | Phase 0 记录，文档更新不阻塞代码任务 | — |
| C15 | 计划书内部 | 计划书第 9 节目录将工具放在 `tools/`，业务代码放在 `mdr_core/`；Requirement 2 要求现有 `lambdas/` 先复用 `mdr_core` | 两者并存 | Phase 0 保留 `lambdas/` 作为 Lambda 入口；`tools/` 在 Phase 1 新建 | Req 2、8 |
| C16 | 审批授权 | 原决策：前端来源的批准即可置为 APPROVED，不校验审批人角色与身份 | 架构要求 5（认证、授权和审批在 Agent 外确定性执行）与 6（高风险操作需管理员和二次审批） | **已决定（D1，简化方案）**：用户在前端确认提示中确认即批准，不需要独立凭证或重新登录；服务端校验批准者 `mdr_role`（CHANGE 需 Operator/Admin，DESTRUCTIVE 需 Admin）并记录 `approvedBy`；不要求批准者等于发起者，DESTRUCTIVE 两次确认不要求不同人；Agent 来源拒绝保持不变；执行时校验（11.2–11.4、12.2–12.4）不变。剩余风险：Runtime 代码被篡改时可用用户 JWT 调用批准接口，以依赖锁定、代码评审和 `approvedBy` 审计监控缓解 | Req 11.1、11.5、11.8–11.10、12.2 |
