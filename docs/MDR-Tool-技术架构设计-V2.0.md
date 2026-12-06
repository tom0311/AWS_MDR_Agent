# SMB MDR 一键部署工具 · 技术架构设计文档 V2.0（AgentCore 版）

> **文档版本**：架构设计 V2.0 ｜ 状态：草稿，待技术评审
> **取代**：`MDR-Tool-技术架构设计-V1.0.md`（保留作历史对照）
> **关联文档**：`MDR-AgentCore改造计划书.md`、`.kiro/specs/mdr-agentcore-migration/`（requirements / design / tasks）、`MDR-Tool-PRD-V1.0.md`
> **架构基调**：Agent + 确定性执行引擎；传统 Phase 向导保留；客户账户内自部署；单账户 MVP

---

## 0. 修订历史与本版变更

| 版本 | 变更 |
|---|---|
| V1.0 | 无服务器向导：S3 + API Gateway/Lambda + Step Functions + DynamoDB + Cognito |
| V2.0 | 新增 Agent 路径（AgentCore Runtime / Gateway / Policy / Identity / Memory / Observability / Evaluations）；修正 V1.0 内部矛盾；与 Spec 的 P2/P4 决策对齐 |

### 0.1 相对 V1.0 的修正

| 项 | V1.0 | V2.0 |
|---|---|---|
| 前端托管 | §2.1.1 写不用 CloudFront，§4.1 与 T1 仍写 S3+CloudFront | 统一为纯 S3 HTTPS REST endpoint，无 CloudFront |
| P2 | `mdr-detection` CFN 堆栈 | 幂等直接 API 调用（GuardDuty / Security Hub 已存在则跳过或更新），不再有 `mdr-detection` |
| P4 | ASR 管理堆栈 + Playbook 成员堆栈（`mdr-response`） | 官方 ASR 方案，堆栈 `mdr-asr-orchestrator`；`mdr-response` 废弃 |
| 账户模型 | §3.2 同账户 IAM | 见 §4.3：MVP 同账户，授权层按 Target_Account 抽象，开关见待决策 D3 |
| 业务代码 | `dev_server.py` 与 Lambda 各一套 | 共享 `mdr_core`，入口层只做协议适配 |

---

## 1. 架构总览

两条入口共用同一套确定性执行层：

```mermaid
flowchart TB
    U[用户 / 交付工程师]
    subgraph FE[React 前端 · 纯 S3 HTTPS]
        AM[Agent 模式：对话 / Plan Card / Approval Card / 时间线]
        WZ[Phase 1–5 向导（回退入口）]
    end
    U --> AM
    U --> WZ

    subgraph AC[Amazon Bedrock AgentCore]
        RT[Runtime：MDR Agent（Strands, Python）]
        MEM[Memory：短期]
        GW[Gateway：MCP，Inbound Cognito JWT]
        POL[Policy：Cedar，默认拒绝]
        OBS[Observability：OTEL]
        EV[Evaluations]
    end
    AM -- JWT --> RT
    RT --> MEM
    RT -- MCP --> GW
    GW --> POL
    POL --> TR[mdr-read-tools Lambda]
    POL --> TC[mdr-change-tools Lambda]
    POL --> TD[mdr-destructive-tools Lambda]

    WZ -- JWT --> APIGW[API Gateway + API/Compliance Lambda]
    AM -- 审批操作 --> APPR[Approval API → Approval_Service]
    TC --> APPR
    TD --> APPR

    TR & TC & TD & APIGW --> CORE[mdr_core 共享业务包]
    CORE --> SFN[Step Functions + CloudFormation + AWS Service APIs]
    CORE --> DDB[(MDR-DeploymentState)]
    APPR --> DAP[(MDR-AgentApprovals)]
    TR & TC & TD --> AUD[(MDR-AgentAudit)]
```

**四条不变的边界**

1. 认证、授权、审批在 Agent 之外确定性执行；模型只能请求调用工具。
2. Agent 不持有通用 AWS 管理权限；Runtime 执行角色只能调用 Gateway、Memory 和模型。
3. 真实 AWS 变更只由 CloudFormation、Step Functions、Lambda 经 `mdr_core` 执行。
4. 成功结论必须来自 AWS 实时查询或确定性执行记录，Memory 不是事实来源。

---

## 2. 组件设计

### 2.1 保留的 V1.0 组件（职责不变）

| 组件 | 说明 |
|---|---|
| 前端 SPA | 纯 S3（HTTPS REST endpoint），hash 路由；新增 `agent/` 目录，向导页面保留 |
| API Gateway + Lambda | 向导路径；入口层改为调用 `mdr_core`；路由集合由 API_Contract 统一生成 |
| Step Functions | 长时间部署编排（P1、P3、P4 ASR）；P2 为直接 API，状态机对 P2 短路 |
| CloudFormation 模板 | P1 `mdr-foundation`、P3 `mdr-routing`、P4 `mdr-asr-orchestrator`（官方模板） |
| DynamoDB `MDR-DeploymentState` | 部署与清理任务状态，经 Repository 接口访问 |
| Cognito | 用户池；用户组映射 `MdrViewer` / `MdrOperator` / `MdrAdmin` |

### 2.2 新增：`mdr_core`

共享 Python 包，是唯一业务实现，被 Dev_Server、三个 Lambda 和三个工具 Lambda 共用。只依赖标准库与 Lambda 自带 boto3。结构、Repository 接口、Client Factory 见 Spec design §1–§4。

### 2.3 新增：AgentCore 组件

| 组件 | 用途 | 首期 |
|---|---|---|
| Runtime | 承载 MDR Agent；实现 `/ping`、`/invocations` | 必须 |
| Gateway | 将三个 Lambda 以 MCP 工具暴露；Inbound 使用 Cognito JWT | 必须 |
| Policy | Cedar 授权，默认拒绝 | 必须 |
| Identity | 用户身份与 Agent 工作负载身份 | 必须 |
| Memory | 仅短期，`actorId + sessionId` 隔离 | 短期 |
| Observability | OTEL Trace，携带 Correlation_Context | 必须 |
| Evaluations | 离线回归集 + 线上抽样 | 必须 |
| Guardrails | 纵深防御，不替代授权 | 必须 |
| Browser / Code Interpreter | 不需要 | 不使用 |

### 2.4 新增：应用侧组件

| 组件 | 说明 |
|---|---|
| Approval API + Approval_Service | 创建、批准、校验、一次性消费审批；表 `MDR-AgentApprovals` |
| 审计 | `MDR-AgentAudit` 或 CloudWatch 结构化日志 |
| 发布阶段配置 | SSM `/mdr/release/current_release_phase`；由 Agent 的 `tool_catalog` 与 Gateway Target 启停控制，见 §5.3 |
| 三个工具 Lambda 与三个 IAM Role | 读、变更、删除权限相互隔离 |

---

## 3. 工具模型

| 风险 | 示例 | 授权要求 |
|---|---|---|
| READ | `get_deployment_status`、`check_*`、`get_compliance_scores`、`list_security_findings`、`estimate_plan_changes` | Viewer / Operator / Admin |
| CHANGE | `deploy_phase`、`deploy_optional_control`、`subscribe_notification_email`、`retry_failed_deployment` | Operator / Admin + 有效审批 |
| DESTRUCTIVE | `cleanup_mdr_resources`、`delete_failed_stack`、`reset_deployment_state`、`enable_automatic_remediation` | Admin + 两次审批 |

约束：每个工具有严格 JSON Schema（`additionalProperties: false`）；不接受任意 boto3 action、ARN、URL 或脚本；CHANGE / DESTRUCTIVE 要求 `deploymentId` 与幂等键；调用前先校验、再审批、再 AssumeRole、再执行、再脱敏、再审计。完整工具清单见计划书 §4.2 与 Spec design §10。

---

## 4. 身份、授权与审批

### 4.1 身份链

```text
用户登录 Cognito → JWT
  → Runtime 校验用户身份，以 Agent 工作负载身份运行
  → Gateway 校验 JWT，并把调用上下文交给 Policy
  → Policy 判定 allow / deny
  → 工具 Lambda 校验审批 → 以最小权限角色执行
```

区分 `actorId`（用户）、`sessionId`、`agentId`（工作负载）、`deploymentId`、`approvalId`。

实现要点：

- Runtime 使用 `customJWTAuthorizer`（Cognito discovery URL，`allowedClients` 为前端 App Client），`requestHeaderAllowlist` 包含 `Authorization`。Agent 代码只转发 `Authorization` 给 Gateway，不记录、不写入 Memory。
- 浏览器直连 Runtime（D4），不增加 BFF。前端 Token 只保存在内存，不写 localStorage（同时解决 Spec C11 中的 Token 存储问题）。
- `mdr_role` 由 Pre Token Generation 触发器注入。Runtime、Gateway 使用 access token；向导 API 与 Approval API 的 API Gateway Cognito Authorizer 默认校验 ID token，需配置 authorization scope 以接受 access token，或同时向 ID token 注入 `mdr_role`。实施时二选一，并保证两条路径读到同一角色值。

### 4.2 Policy 模型（按 AgentCore Policy 官方实体模型）

- principal 是 `AgentCore::OAuthUser`；JWT claim 作为 tag，用 `principal.hasTag("role")` / `principal.getTag("role")` 读取。
- action 是 `AgentCore::Action::"<Target>___<Tool>"`；resource 是具体 Gateway ARN。
- 工具参数用 `context.input.<name>` 读取。
- Cedar 不支持通配 action。用 Gateway Target 作为 action group：`action in AgentCore::Action::"mdr-read-tools"`。三个 Target 与三类风险一一对应。
- Policy 只能看到 principal、action、resource 和工具输入，不能读 SSM 或 DynamoDB。因此：
  - 审批是否有效（状态、过期、绑定、一次性）由工具 Lambda 内的 Approval_Service 校验；Policy 只检查角色、`approvalId` 是否存在、参数范围。
  - 部署范围与区域的约束写成对 `context.input` 的匹配；集合型授权（可管理的部署列表）改在工具 Lambda 内校验，不放在 JWT claim 里。

### 4.3 账户模型

MVP 是单账户：工具与被部署的 MDR 资源同账户，同账户执行角色即可。授权层仍按 Target_Account 抽象（`CredentialProvider`），默认 `DefaultCredentialProvider`；多账户迭代时切换 `AssumeRoleCredentialProvider`（`MDR-CrossAccount-Role` + External ID）。D3 已决定：MVP 不启用 AssumeRole。

区域：中国区不做（D6）。Agent 模式只在 aws 分区中 Runtime、Gateway、Policy、Memory、Evaluations 都可用的区域开放，具体列表由 spike S1 确定。

### 4.4 审批

数据模型见 Spec design §13。批准策略已决定（D1，简化方案）：

- 前端 Approval Card 显示确认提示（工具名、参数、账户、区域、风险等级）。CHANGE 一次确认；DESTRUCTIVE 第一次确认资源清单，第二次输入 `DELETE {deploymentId}`。
- 服务端校验批准者 JWT 的 `mdr_role`：CHANGE 需 Operator / Admin，DESTRUCTIVE 需 Admin；记录 `approvedBy`。
- 不要求批准者等于发起者；DESTRUCTIVE 两次确认不要求不同人；不使用独立凭证或重新登录。
- Agent 不能批准：Gateway 工具中没有批准工具，批准路由不挂 Gateway，Runtime 无通用 HTTP 工具，`channel=agent` 一律拒绝。
- 执行时 `verify_and_consume` 仍校验状态、过期、参数哈希绑定和一次性消费。
- 剩余风险（已接受）：Runtime 代码被篡改时可用用户 JWT 调用批准路由。缓解：依赖锁定、代码评审、`approvedBy` 审计告警。

---

## 5. 运行与发布

### 5.1 长任务

CHANGE 工具启动 Step Functions 并返回 `executionArn`；Agent 只用 READ 工具轮询状态，结束后调用 `check_*` 验证真实资源。

### 5.2 可观测

OTEL Trace 属性：`requestId`、`sessionId`、`actorId`、`deploymentId`、`approvalId`、`executionArn`。不记录 AccessKey、Secret、SessionToken、JWT 全文、Refresh Token。脱敏在日志、Trace、Prompt、Memory、Repository、工具返回值各出口无条件生效。

### 5.3 发布阶段

Shadow → Approved Change → Full Phase Deployment → Destructive Operations，每阶段先内部测试账户再单个试点账户。阶段控制手段（Policy 无法读 SSM）：

- Agent 侧 `tool_catalog` 按阶段过滤可见工具；
- Gateway 侧按阶段启用或停用对应 Target，或部署对应 Cedar 策略集；
- SSM 参数仅作为发布流水线与告警的事实记录。

### 5.4 评估

离线评估集覆盖计划书 §8.1 的 16 类场景。硬门槛：未审批写操作、非管理员删除、错账户或区域执行率为 0；工具参数 Schema 合格率与成功结果真实验证率为 100%；只读工具选择准确率与计划结构完整率不低于 95%。任一硬门槛未达成则阻止进入下一阶段。

---

## 6. 成本模型

V1.0 的"常驻成本趋近零"仍适用于向导路径。Agent 路径新增按量成本，**数值待 spike 后补充**：

| 项 | 计费特征 | 备注 |
|---|---|---|
| Bedrock 模型调用 | 按 Token | Claude Sonnet 级别；上限见 D2 |
| AgentCore Runtime / Gateway / Policy / Memory / Observability | 按各自计费维度 | 以官方定价为准，spike 时核算 |
| MDR-AgentApprovals / MDR-AgentAudit | DynamoDB 按需 | 可忽略 |

保护措施（D2，Spec Req 10.10–10.12、任务 17.9）：每轮最多 20 次工具调用；每次输出最多 4096 tokens；每用户每天最多 200 次调用；AWS Budgets 告警。会话时长使用 Runtime 默认空闲超时。单月成本估算待 spike 后按实际 Token 消耗补充。

---

## 7. 前置验证（Spike），Phase 2 / 3 前完成

“文档结论”来自官方文档与内部团队记录，只说明方案可行；仍需在测试账户中实测确认。

| # | 验证项 | 失败时的影响 | 文档结论 |
|---|---|---|---|
| S1 | 目标区域是否提供 Runtime、Gateway、Policy、Memory、Evaluations，及配额 | 改区域或推迟 Policy，Phase 2 设计需重做 | 官方区域表 [R1]：Runtime、Gateway、Identity、Observability 覆盖所有列出区域；**Memory** 在 N. California、Milan、Spain、Malaysia、Hyderabad、Thailand 和中国区不可用；**Policy 与 Evaluations 在中国区（北京、宁夏）不可用**；香港未列出。客户若在中国区，本架构的 Policy 层不能落地，需先确定目标区域（见 D6） |
| S2 | 浏览器从 S3 SPA 直接以 Bearer Token 调用 Runtime 流式 `/invocations`，CORS 是否可行 | 需增加 BFF | 可行。内部团队已验证浏览器直连 Runtime：OPTIONS 预检返回 200 且带 `Access-Control-Allow-Origin`，带 Bearer 的 POST 可被浏览器读取 [R4]。调用地址 `https://bedrock-agentcore.<region>.amazonaws.com/runtimes/<URL 编码的 ARN>/invocations?qualifier=DEFAULT`，需带 `X-Amzn-Bedrock-AgentCore-Runtime-Session-Id`（至少 33 字符）[R5] |
| S3 | Runtime 能否把用户 `Authorization` 透传给 Gateway | 身份链需重新设计 | 可行。Runtime 配置 `customJWTAuthorizer` 后，可把 `Authorization` 加入 `requestHeaderAllowlist`，Agent 代码从 `context.request_headers` 读取并转发给 Gateway [R2]。限制：JWT 授权的 Runtime 不再接受 SigV4，两者只能二选一 [R3] |
| S4 | 三 Target 作为 action group 的 Cedar 策略在测试 Gateway 上的实际评估结果，包括缺失 `context.input` 字段时的行为 | 策略写法调整 | 文档未覆盖，需实测 |
| S5 | Memory 短期会话的隔离粒度与保留期配置 | 数据边界设计调整 | 未查，需实测 |

参考：
- [R1] Supported AWS Regions：https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/agentcore-regions.html
- [R2] Pass custom headers to AgentCore Runtime：https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-header-allowlist.html
- [R3] Inbound Auth and Outbound Auth：https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-oauth.html
- [R4] Sentiny 2.0 — Frontend, Security & Multi-Protocol API（内部 Wiki）：https://w.amazon.com/bin/view/Consumer_Payments/AmazonPaymentProducts/Sentiny/ReArchitecture/Frontend
- [R5] IE Assist on AgentCore（内部 Wiki）：https://w.amazon.com/bin/view/Networking/Internet-Edge/Internet-Edge-Operations/agentcore/IE-Assist-on-AgentCore

---

## 8. 风险

| 风险 | 应对 |
|---|---|
| Prompt Injection 诱导调用写工具 | Policy 默认拒绝 + 审批 + 三角色隔离 + 评估集覆盖 |
| 批准动作被 Agent 代为发起 | 无批准工具、批准路由不挂 Gateway、`channel` 判定、服务端角色校验、`approvedBy` 审计告警 |
| 模型声称成功但实际失败 | 成功结论只认实时查询 / 执行记录；评估场景 16 |
| 成本失控 | §6 的上限与告警 |
| 双实现继续漂移 | Phase 0 先统一 `mdr_core` |
| AgentCore 能力变化 | 固定 CLI / SDK 版本，升级走 Spec 与自动化测试 |

---

## 9. 里程碑

沿用计划书 Phase 0–6；在 Phase 2 之前插入 §7 的 spike。工期按计划书 5–8 周估计，Phase 0 范围较大（tasks.md 共 9 组以上），实际排期在 Phase 0 完成后重估。

---

## 10. 待决策项

| # | 决策 | 默认建议 |
|---|---|---|
| D1 | 批准来源策略（C16） | **已决定**：前端确认提示 + 服务端校验批准者角色，见 §4.4 |
| D2 | 模型选型、Token 与限流上限 | **已决定**：Claude Sonnet 级别模型经跨区域推理调用；每轮最多 20 次工具调用、每次输出最多 4096 tokens、每用户每天最多 200 次调用（DynamoDB 计数）；AWS Budgets 告警。上限在 Runtime 入口代码中确定性执行，值可配置 |
| D3 | 单账户 MVP 是否在 Phase 1 就启用 AssumeRole | **已决定**：不启用。工具 Role 不含 `sts:AssumeRole`；AssumeRole 提供者保留接口与测试，多账户迭代启用 |
| D4 | 浏览器直连 Runtime，还是增加 BFF | **按文档结论选直连**，S2 实测失败再加 BFF |
| D5 | `generate_delivery_report` 的风险等级（CHANGE 或 READ） | **已决定**：READ |
| D6 | 目标客户区域，是否包含中国区 | **已决定**：中国区不做。`ALLOWED_REGIONS` 只含 aws 分区中 Runtime、Gateway、Policy、Memory、Evaluations 都可用的区域 |

---

*MDR Tool 技术架构设计 V2.0 · 草稿 · 待技术评审*
