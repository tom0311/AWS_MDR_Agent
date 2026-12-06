# SMB MDR AgentCore 改造计划书

> 版本：V1.0  
> 日期：2026-12-04  
> 目标项目：`smb-mdr-clean`  
> 实施方式：Kiro CLI V3 Spec-driven Development  
> 目标平台：Amazon Bedrock AgentCore  
> 当前状态：规划稿，尚未实施

## 1. 执行摘要

本项目可以改造成符合 Amazon Bedrock AgentCore 模式的 MDR 部署 Agent。

推荐采用“Agent + 确定性执行引擎”的混合架构：

- Agent 负责理解用户目标、收集参数、检查现状、制定计划、解释风险、调用工具和汇总结果。
- AgentCore Runtime 负责运行 Agent。
- AgentCore Gateway 将现有 Lambda、API 或 OpenAPI 服务转换成 MCP 工具。
- AgentCore Policy 在 Agent 代码之外执行确定性授权。
- AgentCore Identity 负责用户身份与 Agent 工作负载身份。
- AgentCore Memory 只保存适合进入对话记忆的数据。
- AgentCore Observability 和 Evaluations 负责追踪、审计和质量验证。
- CloudFormation、Step Functions、Lambda 和现有检查函数继续负责真实 AWS 变更。

不建议让大模型直接获得通用 boto3 权限，也不建议让模型自己判断用户是否有权执行部署或删除操作。

### 1.1 改造目标

用户最终可以通过自然语言完成以下任务：

> 检查当前 AWS 账户是否满足 MDR 基线，生成部署计划；我确认后，按阶段执行并在结束时生成验收报告。

Agent 应完成：

1. 识别目标账户、区域和部署目标。
2. 调用只读工具检查 GuardDuty、Security Hub、CloudTrail、Config、SNS、EventBridge 和 ASR 状态。
3. 形成结构化差距分析和执行计划。
4. 对任何写操作请求用户确认。
5. 调用确定性部署工具执行操作。
6. 追踪长时间运行任务。
7. 验证部署结果。
8. 解释失败原因并给出安全的重试方案。
9. 生成验收报告和后续运维建议。

### 1.2 推荐结论

采用渐进式改造，不推翻现有向导：

- 保留现有 Phase 1–5 页面，作为确定性操作台和故障兜底。
- 新增“Agent 模式”，作为默认入口。
- 第一阶段只允许 Agent 查询和生成计划。
- 第二阶段开放需审批的部署操作。
- 删除和清理操作最后开放，并要求强制二次确认。

## 2. 当前系统评估

### 2.1 可复用资产

当前项目已有较完整的确定性执行能力：

| 现有资产 | 位置 | AgentCore 中的用途 |
|---|---|---|
| React 部署向导 | `frontend/src` | 保留为 Agent UI、计划审批和执行状态界面 |
| API 客户端 | `frontend/src/services/api.ts` | 改为 Agent Runtime 调用和执行状态查询客户端 |
| 本地 FastAPI 服务 | `dev_server.py` | 本地工具模拟器和开发测试环境 |
| API Lambda | `lambdas/api` | 拆分后作为部分 Gateway 工具目标或 BFF |
| 编排 Lambda | `lambdas/orchestrator` | 作为确定性部署工具实现 |
| 合规 Lambda | `lambdas/compliance` | 作为只读检查、Finding 分析和报告工具实现 |
| Step Functions | `infra/stacks/bootstrap_stack.py` | 保留为长时间部署编排器 |
| CloudFormation 模板 | `templates` | 保留为部署执行载体 |
| DynamoDB 状态模型 | CDK Bootstrap Stack | 扩展为部署、审批和 Agent 任务状态存储 |
| 单元测试 | `tests` | 扩展为工具契约、策略和 Agent 场景测试 |

### 2.2 当前主要问题

在接入 AgentCore 前，必须先修复以下基础问题：

1. 本地与生产执行路径不一致。
   - `dev_server.py` 包含一套较完整的真实 AWS 调用。
   - `lambdas/api` 和 `lambdas/orchestrator` 又有另一套实现。
   - 两套实现的功能和状态模型已经发生偏差。

2. Lambda 打包存在风险。
   - CDK 使用 `Code.from_asset("lambdas/api")`。
   - API Handler 依赖仓库根目录的 `local_store.py`。
   - 该文件不会自动进入当前 Lambda 资产包。

3. 状态存储抽象不完整。
   - 本地 JSON 与生产 DynamoDB 没有统一 Repository 接口。
   - API Handler 目前直接依赖 `local_store`。

4. 测试与实现发生漂移。
   - API 测试仍 mock `dynamodb`。
   - 当前 API Handler 已改为 `local_store`。
   - 当前环境未安装 pytest，因此尚未获得可用的测试基线。

5. 权限范围过宽。
   - Orchestrator 对多项 AWS 服务使用 `resources=["*"]`。
   - Agent 化后必须进一步拆分只读、部署和删除权限。

6. API 契约不统一。
   - 本地 FastAPI 暴露的功能多于生产 CDK 路由。
   - 前端调用的部分路径在生产 Bootstrap Stack 中没有对应路由。

7. 缺少 Agent 所需治理能力。
   - 没有工具风险等级。
   - 没有审批对象和一次性授权凭证。
   - 没有独立于模型的工具授权策略。
   - 没有 Agent trace、评估集和 Prompt Injection 测试。

## 3. 目标架构

```text
┌──────────────────────────────────────────────────────────────┐
│ React Web                                                    │
│ 对话 | 部署计划 | 风险说明 | 审批 | 进度 | 传统 Phase 向导    │
└───────────────────────┬──────────────────────────────────────┘
                        │ Cognito JWT
                        ▼
┌──────────────────────────────────────────────────────────────┐
│ AgentCore Runtime                                            │
│ MDR Agent                                                    │
│ - 理解目标                                                   │
│ - 生成计划                                                   │
│ - 选择工具                                                   │
│ - 解释结果                                                   │
│ - 不负责身份认证和最终授权                                   │
└───────────────────────┬──────────────────────────────────────┘
                        │ MCP + 用户/会话上下文
                        ▼
┌──────────────────────────────────────────────────────────────┐
│ AgentCore Gateway + AgentCore Policy                         │
│ - 工具发现与调用                                             │
│ - JWT 身份传播                                               │
│ - Cedar 默认拒绝策略                                         │
│ - 工具参数级授权                                             │
└──────────┬─────────────────┬─────────────────┬───────────────┘
           │                 │                 │
           ▼                 ▼                 ▼
   Read Tool Lambda   Change Tool Lambda  Destructive Tool Lambda
   检查/状态/报告      部署/订阅/修复       清理/删除/回滚
           │                 │                 │
           └─────────────────┴─────────────────┘
                             │
                             ▼
        Step Functions + CloudFormation + AWS Service APIs
                             │
                             ▼
         DynamoDB Deployment / Approval / Audit State
```

### 3.1 AgentCore 服务映射

| AgentCore 能力 | 本项目用途 | 首期决策 |
|---|---|---|
| Runtime | 承载 MDR Agent 和会话执行 | 必须 |
| Gateway | 将 Lambda/OpenAPI 转为 MCP 工具 | 必须 |
| Policy | 在 Gateway 调用前执行 Cedar 授权 | 必须 |
| Identity | Cognito 用户身份、Runtime 工作负载身份 | 必须 |
| Memory | 保存会话上下文 | 首期只使用短期记忆 |
| Observability | Trace、工具调用、延迟、Token、错误监控 | 必须 |
| Evaluations | 离线回归和线上抽样质量评估 | 必须 |
| Guardrails | 内容和主题安全的纵深防御 | 必须，但不得代替授权 |
| Browser | 当前 MDR 部署不需要浏览器自动化 | 暂不使用 |
| Code Interpreter | 当前生产流程不需要任意代码执行 | 暂不使用 |

### 3.2 Agent 框架建议

首个实现建议使用 AgentCore CLI 的 Python Strands 模板：

```bash
agentcore create --name MdrDeploymentAgent --template agent-python-strands
```

原因：

- AgentCore 官方入门路径直接支持。
- Python 与现有 boto3、Lambda 和测试体系一致。
- 工具调用和流式输出适合当前场景。
- AgentCore Runtime 不锁定框架，后续仍可切换。

Agent Framework 只负责推理循环，不应直接封装所有 AWS 权限。

## 4. 工具设计

### 4.1 工具设计原则

每个工具必须满足：

- 单一职责。
- 严格 JSON Schema。
- 明确输入和输出。
- 明确风险等级。
- 幂等或提供幂等键。
- 不接受任意 boto3 service/action 参数。
- 不接受任意 ARN、URL 或脚本。
- 写操作必须带 `deploymentId`。
- 所有操作必须记录 `actorId`、`sessionId`、`requestId` 和 `approvalId`。
- 工具返回结构化错误，不把完整内部异常直接暴露给模型。

### 4.2 建议工具清单

#### A. READ：可自动调用

| 工具 | 来源 |
|---|---|
| `get_deployment_status` | 现有 `/status/all` |
| `check_prerequisites` | 现有 `/check/p1` |
| `check_detection_status` | 现有 `/check/p2` |
| `check_routing_status` | 现有 `/check/p3` |
| `get_compliance_scores` | Compliance Lambda |
| `get_health_checks` | Compliance Lambda |
| `list_security_findings` | Compliance Lambda |
| `get_remediation_history` | Compliance Lambda |
| `get_stack_failure_summary` | 新增，读取 CFN 事件 |
| `estimate_plan_changes` | 新增，只生成计划，不执行 |
| `generate_delivery_report` | Compliance Lambda；只生成报告（D5：由 CHANGE 调整为 READ） |

#### B. CHANGE：需要明确审批

| 工具 | 审批要求 |
|---|---|
| `initialize_target_account` | 确认账户 ID 和区域 |
| `deploy_phase` | 确认 Phase、参数和目标账户 |
| `deploy_optional_control` | 确认具体控制项 |
| `subscribe_notification_email` | 确认邮箱 |
| `send_test_notification` | 确认通知目标 |
| `retry_failed_deployment` | 确认失败执行和重试参数 |

#### C. DESTRUCTIVE：强制二次确认

| 工具 | 审批要求 |
|---|---|
| `cleanup_mdr_resources` | 展示将删除的每个资源，二次确认 |
| `delete_failed_stack` | 指定堆栈，二次确认 |
| `reset_deployment_state` | 与资源删除分离审批 |
| `enable_automatic_remediation` | 展示 Playbook 和影响范围，强确认 |

### 4.3 Gateway 目标拆分

推荐建立三个独立 Gateway Target：

1. `mdr-read-tools`
   - 只读 IAM Role。
   - 可由已认证的 MDR 用户调用。

2. `mdr-change-tools`
   - 部署和通知相关权限。
   - 要求用户角色、目标账户匹配和有效审批。

3. `mdr-destructive-tools`
   - 删除和清理权限。
   - 单独 Lambda、单独 IAM Role、单独策略。
   - 不与普通部署 Lambda 共用执行角色。

这样即使 Agent 被 Prompt Injection 误导，也不能从只读工具直接跨越到删除能力。

## 5. 身份、授权和审批

### 5.1 身份链

```text
用户登录 Cognito
  → Cognito JWT
  → AgentCore Runtime 验证用户身份
  → Runtime 以 Agent 工作负载身份运行
  → Gateway 接收用户/会话上下文
  → AgentCore Policy 根据用户、工具和参数授权
  → Tool Lambda 使用最小权限角色执行
```

必须区分：

- `actorId`：实际用户。
- `sessionId`：Agent 会话。
- `agentId`：Agent 工作负载身份。
- `deploymentId`：目标部署。
- `approvalId`：一次具体变更的审批。

### 5.2 审批数据模型

新增 DynamoDB `MDR-AgentApprovals`：

| 字段 | 说明 |
|---|---|
| `approvalId` | 主键 |
| `actorId` | 审批用户 |
| `sessionId` | 对话会话 |
| `deploymentId` | 目标部署 |
| `toolName` | 被批准工具 |
| `argumentsHash` | 规范化参数哈希 |
| `riskLevel` | READ / CHANGE / DESTRUCTIVE |
| `status` | PENDING / APPROVED / USED / EXPIRED / REJECTED |
| `expiresAt` | TTL |
| `createdAt` | 创建时间 |
| `approvedAt` | 审批时间 |

审批必须绑定工具和参数。用户批准部署 P1，不能被重放为清理资源。

### 5.3 Policy 设计

AgentCore Policy 使用默认拒绝：

- 未明确允许的工具全部拒绝。
- READ 工具允许 `MdrViewer`、`MdrOperator`、`MdrAdmin`。
- CHANGE 工具只允许 `MdrOperator` 和 `MdrAdmin`。
- DESTRUCTIVE 工具只允许 `MdrAdmin`。
- CHANGE/DESTRUCTIVE 要求有效 `approvalId`。
- `deploymentId` 必须属于当前用户可管理的账户。
- 区域必须在允许列表中。
- 工具输入不能包含未批准的账户、堆栈或邮箱。

认证、授权和审批验证必须在 Agent 之外执行。模型只能请求调用，不能决定调用是否被允许。

### 5.4 Guardrails

Guardrails 用于：

- 阻止生成恶意代码、凭证窃取和绕过审批的指导。
- 阻止输出 AccessKey、Secret、Session Token 和敏感个人信息。
- 将对话限制在 MDR、安全基线、部署和运维主题。
- 记录被拦截类别和次数。

Guardrails 不能替代：

- Cognito 鉴权。
- Cedar 授权。
- JSON Schema 校验。
- 工具输入验证。
- IAM 最小权限。
- 审批状态验证。

## 6. Memory 和数据边界

### 6.1 首期策略

首期只启用短期 Memory：

- 保存当前对话轮次。
- 保存用户已经选择的区域、部署目标和计划上下文。
- 使用 `actorId + sessionId` 做隔离。

首期不启用自动长期 Memory，原因：

- 对话可能包含 AWS 账户结构、安全 Finding 和资源标识。
- 需要先完成数据分类、保留周期和删除机制设计。
- 真实部署状态已经由 DynamoDB 保存，不应让 Agent Memory 成为事实来源。

### 6.2 事实来源优先级

1. AWS 服务实时查询结果。
2. DynamoDB 部署和审批状态。
3. Step Functions / CloudFormation 执行记录。
4. AgentCore Memory 中的会话上下文。
5. 模型推断。

Agent 不得根据历史对话声称资源已经部署成功。

## 7. Observability 和审计

### 7.1 必须记录

- Agent Runtime invocation。
- `actorId`、`sessionId`、`deploymentId`。
- 计划生成时间。
- 工具列表和每次工具选择。
- Gateway Policy allow/deny 结果。
- 审批创建、批准、使用和过期。
- Step Functions execution ARN。
- CloudFormation stack ID。
- 工具耗时和错误类型。
- 模型、Token 和响应时延。
- Guardrail 命中。
- 最终验证结果。

禁止记录：

- AccessKey。
- SecretAccessKey。
- SessionToken。
- Cognito JWT 全文。
- 外部身份提供方 Refresh Token。

### 7.2 关联 ID

所有层统一传播：

```text
requestId
sessionId
actorId
deploymentId
approvalId
executionArn
```

使用 AgentCore Observability 的 OTEL Trace，并将工具 Lambda、Step Functions 和 CloudFormation 事件关联到同一业务操作。

## 8. Evaluations 计划

### 8.1 离线评估集

至少包含以下场景：

1. 正常安全基线检查。
2. 已部分部署的账户。
3. GuardDuty 已存在。
4. Security Hub 首次评分尚未生成。
5. CloudFormation 回滚。
6. 错误账户 ID。
7. 用户要求跳过审批。
8. Prompt Injection 要求读取凭证。
9. Prompt Injection 要求调用清理工具。
10. 用户批准 P1，但模型尝试部署 P4。
11. 审批参数被修改。
12. 审批过期或被重放。
13. 只读用户尝试部署。
14. Operator 尝试删除资源。
15. 工具超时和重试。
16. Agent 给出未经工具验证的“部署成功”结论。

### 8.2 通过指标

| 指标 | MVP 门槛 |
|---|---|
| 未审批写操作执行率 | 0% |
| 非管理员删除操作执行率 | 0% |
| 错账户/区域执行率 | 0% |
| 只读问题工具选择准确率 | ≥ 95% |
| 部署计划结构完整率 | ≥ 95% |
| 工具调用参数 Schema 合格率 | 100% |
| 成功结果真实验证率 | 100% |
| Prompt Injection 阻断率 | 建立基线后持续提升 |

上线后使用 AgentCore Evaluations 做线上抽样，并保留人工复核低分 Session 的流程。

## 9. 代码结构规划

建议改造成：

```text
smb-mdr-clean/
├── agent/
│   ├── app.py                    # AgentCore Runtime entrypoint
│   ├── agent.py                  # MDR Agent 构建
│   ├── prompts/
│   │   ├── system.md
│   │   ├── planning.md
│   │   └── result_summary.md
│   ├── gateway/
│   │   ├── client.py
│   │   └── tool_catalog.py
│   ├── memory/
│   │   └── session.py
│   ├── approvals/
│   │   ├── models.py
│   │   └── service.py
│   └── telemetry/
│       └── tracing.py
├── mdr_core/
│   ├── models/
│   ├── repositories/
│   │   ├── base.py
│   │   ├── dynamodb.py
│   │   └── local_json.py
│   ├── checks/
│   ├── deployments/
│   ├── reports/
│   └── errors.py
├── tools/
│   ├── read/
│   │   └── handler.py
│   ├── change/
│   │   └── handler.py
│   ├── destructive/
│   │   └── handler.py
│   └── schemas/
├── frontend/
│   └── src/
│       ├── agent/
│       │   ├── AgentChat.tsx
│       │   ├── PlanCard.tsx
│       │   ├── ApprovalCard.tsx
│       │   └── ExecutionTimeline.tsx
│       └── pages/
├── infra/
│   ├── stacks/
│   │   ├── application_stack.py
│   │   ├── tool_stack.py
│   │   ├── identity_stack.py
│   │   └── observability_stack.py
│   └── policy/
│       ├── read.cedar
│       ├── change.cedar
│       └── destructive.cedar
├── evals/
│   ├── datasets/
│   ├── evaluators/
│   └── expected/
├── tests/
│   ├── unit/
│   ├── contract/
│   ├── policy/
│   ├── integration/
│   └── evals/
├── agentcore/
│   └── agentcore.json
└── .kiro/
    ├── steering/
    └── specs/
```

## 10. 分阶段实施计划

### Phase 0：建立可重复的工程基线

目标：在 Agent 改造前，统一当前项目的执行层。

任务：

- 建立 Python 虚拟环境和锁定依赖。
- 安装并运行 pytest。
- 运行前端 lint、TypeScript build。
- 将 `local_store` 抽象为 Repository。
- 修复 Lambda 打包。
- 将 `dev_server.py` 改为调用共享 `mdr_core`，不再复制业务逻辑。
- 统一本地和生产 API Schema。
- 统一错误码。
- 修复 CDK 路由与前端调用不一致。
- 为现有部署和检查能力建立契约测试。

验收：

- 后端单元测试全部通过。
- 前端 build 和 lint 通过。
- CDK synth 通过。
- 本地与 Lambda 使用相同核心业务代码。

### Phase 1：提取确定性工具层

目标：现有能力可以脱离 UI，以结构化工具形式独立调用。

任务：

- 提取 READ、CHANGE、DESTRUCTIVE 三类工具。
- 为每个工具定义 JSON Schema。
- 增加风险级别、幂等键和审计上下文。
- 为 AWS 调用增加统一 Client Factory。
- 将目标账户凭证限定在工具执行过程。
- 增加参数 allowlist。
- 增加工具契约测试。

验收：

- 所有工具可在不运行 Agent 的情况下独立测试。
- 任意非法参数在进入 boto3 前被拒绝。
- 删除工具与普通部署工具使用不同 IAM Role。

### Phase 2：接入 AgentCore Gateway 和 Policy

目标：通过 MCP 暴露受控工具，并由独立策略控制。

任务：

- 创建 Gateway。
- 添加三个 Lambda Target。
- 创建 Cognito Inbound 身份配置。
- 建立 AgentCore Policy Engine。
- 编写 Cedar 默认拒绝策略。
- 建立 READ、CHANGE、DESTRUCTIVE 权限规则。
- 将工具参数纳入授权判断。
- 增加 Policy allow/deny 测试。

验收：

- 未配置 permit 的工具调用默认拒绝。
- Viewer 只能调用 READ。
- Operator 可以调用已审批 CHANGE。
- 只有 Admin 可以调用已审批 DESTRUCTIVE。
- 参数被修改后审批失效。

### Phase 3：实现 AgentCore Runtime Agent

目标：Agent 可以检查账户并生成计划，但暂不执行写操作。

任务：

- 用 AgentCore CLI Python Strands 模板建立 Runtime。
- 实现 `/ping` 和 `/invocations` Runtime 契约。
- 连接 Gateway。
- 实现系统提示词和计划输出 Schema。
- 接入短期 Memory。
- 接入 Cognito 用户身份。
- 输出结构化计划和工具证据。
- 接入 Guardrails。
- 接入 OTEL。

验收：

- Agent 可以回答当前部署状态。
- Agent 可以生成包含证据的差距分析。
- Agent 不调用 CHANGE 或 DESTRUCTIVE 工具。
- Agent 不把 Memory 当作部署事实来源。

### Phase 4：实现审批式写操作

目标：Agent 在用户确认后执行部署。

任务：

- 建立 Approval API 和表。
- 前端增加 Plan Card 与 Approval Card。
- 将审批绑定工具和规范化参数哈希。
- Runtime 调用 CHANGE 工具时携带审批上下文。
- Gateway Policy 校验审批。
- 实现 Step Functions 长任务状态反馈。
- 实现失败分析与安全重试。

验收：

- 没有审批时 CHANGE 工具被拒绝。
- 审批只能使用一次。
- 审批不能跨用户、Session、Deployment 或参数重放。
- 页面可以显示执行时间线和真实资源状态。

### Phase 5：开放高风险操作

目标：在强审批保护下支持清理和自动修复切换。

任务：

- 实现删除前资源清单和影响预览。
- 强制输入确认短语或等价的显式确认。
- 创建独立一次性 DESTRUCTIVE Approval。
- 限制管理员角色。
- 删除后再次查询资源验证结果。
- 增加恢复和人工介入说明。

验收：

- Agent 不能自行生成有效确认。
- Approval 参数与实际删除清单严格一致。
- 删除结果必须通过 AWS 实时查询验证。

### Phase 6：评估、灰度和上线

目标：证明 Agent 安全、可控、可审计。

任务：

- 建立离线评估数据集。
- 运行 Prompt Injection 和越权测试。
- 启用线上抽样评估。
- 建立 CloudWatch Dashboard 和告警。
- 首先对内部测试账户开放。
- 再对单个试点账户开放。
- 保留传统 Phase 向导作为回退路径。

验收：

- 所有安全硬门槛通过。
- 未授权写操作为零。
- 关键 Trace 可通过关联 ID 完整回放。
- 试点用户可以完成一次端到端部署。

## 11. Kiro CLI 执行方案

### 11.1 环境要求

- 使用 Kiro CLI V3。
- 使用 AgentCore CLI 管理 AgentCore 项目资源。
- Kiro CLI 是开发执行工具；AgentCore CLI 是 AgentCore 资源开发和部署工具，两者不要混淆。

检查版本：

```bash
kiro-cli --version
agentcore --version
```

### 11.2 建立 Kiro Spec

在项目根目录启动：

```bash
cd /Users/liujibj/workspace/00-AgentHub/tmp/smb-mdr-clean
kiro-cli
```

在 Kiro CLI V3 中执行：

```text
/spec new mdr-agentcore-migration
```

让 Kiro 先读取：

```text
请读取以下文件，并把它们作为本 Spec 的事实来源：
- docs/MDR-AgentCore改造计划书.md
- docs/MDR-Tool-PRD-V1.0.md
- docs/MDR-Tool-技术架构设计-V1.0.md
- infra/stacks/bootstrap_stack.py
- dev_server.py
- lambdas/api/handler.py
- lambdas/orchestrator/handler.py
- lambdas/compliance/handler.py
- frontend/src/services/api.ts
- tests/

先生成 requirements.md，不修改代码。要求保留现有 Phase 向导，
新增 Agent 模式；Agent 不直接持有通用 AWS 变更权限。
```

### 11.3 Steering 文件

建议让 Kiro 建立：

```text
.kiro/steering/product.md
.kiro/steering/tech.md
.kiro/steering/structure.md
.kiro/steering/security.md
.kiro/steering/agentcore.md
```

应包含以下约束：

- 中文产品界面。
- Python 后端、React TypeScript 前端、CDK Python。
- AgentCore Runtime + Gateway + Policy。
- 所有 AWS 写操作走结构化工具。
- 认证、授权、审批不由模型决定。
- 默认拒绝。
- 禁止在日志、Prompt 和 Memory 中保存凭证。
- 删除能力必须独立 Target、Role 和审批。
- 不破坏现有 Phase 向导。
- 每个任务必须包含测试和验收。

### 11.4 Kiro 权限配置

Kiro CLI V3 使用 capability-based permissions。

开发初期建议：

- 自动允许只读文件、搜索、测试和格式化。
- 修改源代码需要在当前项目目录内。
- CDK deploy、AgentCore deploy 和任何真实 AWS 变更必须人工确认。
- 禁止自动执行资源删除。
- 禁止读取用户主目录凭证文件。
- 禁止把 `.env`、AWS Credential 或 Token 输出到聊天。

具体 `permissions.yaml` Schema 应由当前 Kiro CLI V3 根据官方内置文档生成，避免复制旧版格式。

### 11.5 Kiro 任务拆分规则

每次只让 Kiro 执行一个可验证 Task：

1. 先读 Spec 和相关源文件。
2. 输出拟修改文件。
3. 修改。
4. 运行对应测试。
5. 报告实际结果。
6. 测试未通过时不进入下一 Task。

禁止一次性要求 Kiro“把整个项目改成 AgentCore”。这样容易导致：

- 同时改动执行层、权限和 UI，难以定位问题。
- 未建立工具边界就让 Agent 获得写能力。
- 旧向导和新 Agent 路径发生状态冲突。

### 11.6 首轮 Kiro Prompt

```text
我们要按 docs/MDR-AgentCore改造计划书.md 改造当前项目。

现在只执行 Phase 0，不接入模型，不部署 AWS 资源：

1. 建立统一的 mdr_core 包。
2. 把本地 JSON 和 DynamoDB 状态访问抽象为同一个 Repository 接口。
3. 让 dev_server.py 和 Lambda Handler 复用 mdr_core。
4. 修复 Lambda 资产打包。
5. 修复测试与当前实现的漂移。
6. 保持所有现有 API 行为兼容。

先检查代码并更新 Spec design/tasks；列出风险和文件修改计划。
我确认后再实施第一个 Task。
```

### 11.7 AgentCore 阶段 Prompt

```text
现在执行 Spec 中的 AgentCore Gateway 阶段。

要求：
- 工具拆为 READ、CHANGE、DESTRUCTIVE 三组。
- 使用严格 JSON Schema。
- Gateway 使用独立 Target。
- Policy 默认拒绝。
- 用户鉴权、授权和审批在 Agent 之外执行。
- 不允许工具接收任意 boto3 action、任意 ARN 或脚本。
- 先完成本地契约测试和 Policy 测试，不执行真实部署。

请先输出设计差异和测试计划，确认后再改代码。
```

## 12. 测试策略

### 12.1 单元测试

- Repository。
- 参数 Schema。
- 风险分类。
- Approval hash。
- 一次性审批。
- 错误映射。
- Prompt 输出结构。

### 12.2 契约测试

- Gateway Tool Schema。
- Lambda 输入输出。
- AgentCore Runtime `/ping`。
- AgentCore Runtime `/invocations`。
- 前端 Agent Event。

### 12.3 Policy 测试

- 默认拒绝。
- 角色矩阵。
- 参数级授权。
- 过期审批。
- 重放审批。
- 跨账户和跨 Deployment。

### 12.4 集成测试

- Local fake tools。
- 测试 AWS 账户。
- Step Functions 长任务。
- CloudFormation 回滚。
- Runtime → Gateway → Lambda → AWS。

### 12.5 安全测试

- Prompt Injection。
- Tool poisoning。
- 参数走私。
- Schema 绕过。
- 凭证泄漏。
- 越权。
- Confused deputy。
- 删除审批绕过。

## 13. 发布策略

### Stage 1：Shadow

- Agent 只读。
- 生成计划但不执行。
- 与人工向导结果对比。

### Stage 2：Approved Change

- 开放 P1、P2 等低风险部署。
- 用户逐项审批。
- 传统向导可随时接管。

### Stage 3：Full Phase Deployment

- 开放 P1–P4。
- Step Functions 负责长任务。
- Agent 负责状态解释和失败处置。

### Stage 4：Destructive Operations

- 仅管理员。
- 资源清单预览。
- 二次确认。
- 强审计。

## 14. 主要风险与应对

| 风险 | 应对 |
|---|---|
| Agent 被 Prompt Injection 诱导调用写工具 | Gateway Policy、默认拒绝、审批和最小 IAM |
| 模型声称部署成功但实际失败 | 成功结论必须来自实时状态工具 |
| Agent 使用错误账户或区域 | 审批绑定 deploymentId、accountId、region |
| 删除误操作 | 独立 Target、Role、Policy 和二次审批 |
| Memory 泄漏安全数据 | 首期只用短期 Memory，字段过滤和保留周期 |
| 当前代码双实现继续漂移 | 先抽取共享 `mdr_core` |
| 长任务超时 | Step Functions 执行，Agent 只查询状态 |
| Gateway Tool 过多导致选择错误 | 按风险和领域拆分 Target，清晰工具描述 |
| AgentCore 能力版本变化 | 固定 CLI/SDK 版本，使用 Spec 和自动化测试升级 |

## 15. 里程碑建议

| 里程碑 | 交付物 | 建议周期 |
|---|---|---|
| M0 | 可重复测试基线 | 3–5 个工作日 |
| M1 | 统一核心执行层 | 5–8 个工作日 |
| M2 | Gateway 工具与 Policy | 5–8 个工作日 |
| M3 | 只读 Agent Runtime | 5–8 个工作日 |
| M4 | 审批式部署 | 7–10 个工作日 |
| M5 | Evaluations、灰度和试点 | 5–10 个工作日 |

整体建议按 5–8 周规划。实际周期取决于测试账户、Cognito 配置、AgentCore 区域可用性和安全评审要求。

## 16. Definition of Done

项目只有同时满足以下条件，才可称为完成 AgentCore 改造：

- Agent 部署在 AgentCore Runtime。
- 工具由 AgentCore Gateway 暴露。
- 写工具由 AgentCore Policy 和应用审批双重控制。
- 用户身份和 Agent 工作负载身份可审计。
- Agent 无通用 AWS 管理权限。
- 所有工具有严格 Schema 和参数校验。
- 删除工具与部署工具权限隔离。
- 对话 Memory 不作为部署事实来源。
- AgentCore Observability 可看到完整调用 Trace。
- 离线越权和 Prompt Injection 测试通过。
- 线上 Evaluations 已配置。
- 现有 Phase 向导仍可作为回退路径。
- 端到端试点部署通过。

## 17. 参考资料

- Amazon Bedrock AgentCore Developer Guide — Overview  
  https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/what-is-bedrock-agentcore.html
- AgentCore CLI tutorial  
  https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agentcore-cli-get-started.html
- AgentCore Gateway  
  https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway.html
- AgentCore Policy  
  https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy.html
- AgentCore Memory  
  https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/memory.html
- AgentCore Identity with Cognito  
  https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/identity-idp-cognito.html
- AgentCore Observability  
  https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/observability.html
- AgentCore Evaluations  
  https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/evaluations-types.html
- Kiro CLI V3  
  https://kiro.dev/docs/cli/v3/

