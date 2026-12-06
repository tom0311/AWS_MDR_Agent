# AgentCore 前置验证（Spike，任务 15.0）

- 账户：200226111370（用户确认为非生产账户）；角色：Admin（会话策略按任务收窄）
- 区域：us-east-1
- 账户内已有其他团队的演示资源（`mock-inventory-*`、`yingling-*`、`student-checkin-lite-dev` 等）。Spike 只创建 `mdr-spike-*` 前缀的资源，不读写、不删除其他资源。

## S1 区域与配额（只读，2026-12-04 完成）

| 能力 | 结果 | 依据 |
|---|---|---|
| Gateway | 可用 | `ListGateways` 返回 2 个已有 Gateway |
| Runtime | 可用 | `ListAgentRuntimes` 返回 5 个已有 Runtime |
| Policy | 可用 | `ListPolicyEngines` 成功（0 个）；配额 Policies per Policy Engine = 1000 |
| Memory | 可用 | `ListMemories` 成功（0 个） |
| Evaluations | 可用 | `ListEvaluators` 返回 Builtin.* 评估器（含 ToolSelectionAccuracy、ToolParameterAccuracy） |
| 模型 | 可用 | 推理配置文件含 `us.anthropic.claude-sonnet-4-6`、`global.anthropic.claude-sonnet-4-6` 等 |

相关配额：CreateGatewayTarget 5 次/秒；Runtime 新会话 25 次/秒；Runtime 数据面 1000 次/秒；**Gateway target inline schema definition size = 1.0**（单位待确认，可能是 MB，S4 时验证 21 个工具的 Schema 是否超限）。

结论：`ALLOWED_REGIONS` 初始值 = `us-east-1`。

## Spike 栈

`MDR-AgentCore-Spike`（`infra/spike/spike_stack.py`，`cdk deploy -c spike=true -c spikePolicies=false`）：Cognito 用户池（Essentials，Pre Token V2 触发器）、Runtime（标准库 HTTP 代理，不调模型）、Gateway（CUSTOM_JWT + Policy Engine ENFORCE + REQUEST 拦截器）、3 个 Target（21 个工具的真实 inputSchema，后端是回显 Lambda）、Memory。策略不由 CloudFormation 创建，由脚本逐条创建（见 S4）。

脚本：`scripts/spike/`（结果写在 `build/logs/`，不入库）。

## S2 身份与 Token（2026-12-06 通过）

| 检查 | 结果 |
|---|---|
| 无 Token 调 Runtime `/invocations` | HTTP 401 |
| Cognito USER_PASSWORD_AUTH 取 access token，Bearer 调 Runtime | 200；Runtime 内收到 `Authorization` |
| Pre Token V2 在 access token 中注入 `mdr_role` | 是（`MdrViewer` / `MdrOperator` / `MdrAdmin`）；无组用户不注入 |
| 浏览器直连 Runtime 的 CORS 预检（D4） | 200；`allow-origin: *`，`allow-headers` 含 `authorization`、`content-type`、`x-amzn-bedrock-agentcore-runtime-session-id`，`allow-methods: POST` |

S2 中发现并修复的缺陷（产品代码，`lambdas/pre_token/handler.py`）：
1. CDK 配置的入口 `lambda_handler` 不存在（只有 `handler`）。`bootstrap_stack` 用同一入口，产品部署也会失败。
2. 真实 Cognito V2 事件中 `response.claimsAndScopeOverrideDetails` 为 `null`，原代码 `setdefault` 得到 None 报错。已补真实事件形状的单元测试。

## S3 Token 透传到 Gateway 与工具（2026-12-06 通过）

- `Authorization` 是受限请求头，**不能**写进 Target 的 `allowedRequestHeaders`（部署报错 `Header 'Authorization' is restricted and cannot be configured`）。
- 方案：Gateway REQUEST 拦截器，`passRequestHeaders=true`，在 `transformedGatewayRequest` 中设置 `Authorization`。工具 Lambda 实测收到 `authorization` 头，解出 `token_use=access` 和正确的 `mdr_role`。
- 结论：产品 Gateway（`infra/stacks/agentcore_gateway.py`）同样需要该拦截器，并把 `Authorization` 从 Target 请求头列表中去掉。
- 自定义头 `X-Mdr-Session-Id` 可以 allowlist；本次矩阵未发送该头，未单独验证透传。

## S4 Policy（2026-12-06 通过）

### 校验器的限制（真实引擎）

原 `infra/policy/*.cedar` 模板全部 CREATE_FAILED：
- `context.input` 只在具体工具 action 上有类型；在 action group（`action in AgentCore::Action::"<Target>"`）上报 `attribute input in context ... not found`。
- 只能读取该工具 Schema 声明过的输入字段；读取未声明字段（如无 `region` 的工具检查 `region`）报 "Overly Restrictive"。
- `getTag` 必须先 `hasTag`；`["..."].contains(principal.getTag(...))` 形式被拒，`==` / `||` / `like` 可用。
- CloudFormation 中 Policy 状态消息被截断（2048 字符），排错要用 `GetPolicy.statusReasons`。

### 方案：按工具生成（`infra/policy/generate.py`）

每个工具一条 permit：角色条件（READ：Viewer/Operator/Admin；CHANGE：Operator/Admin；DESTRUCTIVE：Admin）+ `context.input.deploymentId like "deploy-<account>-*"`（替代原 scope forbid）+ 审批字段 + 仅对声明了 `region` 的工具做区域白名单。发布阶段用 group 级 forbid（不读 input）。**21 条工具策略在真实引擎全部 ACTIVE。**

### 允许/拒绝矩阵（阶段 DESTRUCTIVE_OPERATIONS，真实 Runtime → Gateway → 回显 Lambda）

| 用例 | Viewer | Operator | Admin | 无组 |
|---|---|---|---|---|
| `tools/list` 可见工具数 | 11 | 17 | 21 | 0 |
| READ 本账号 | 允许 | 允许 | 允许 | 拒绝 |
| READ 其他账号的 deploymentId | 拒绝 | 拒绝 | 拒绝 | 拒绝 |
| CHANGE `deploy_phase` | 拒绝 | 允许 | 允许 | 拒绝 |
| CHANGE `initialize_target_account` region=us-east-1 | 拒绝 | 允许 | 允许 | 拒绝 |
| 同上 region=eu-west-1 | 拒绝 | 拒绝 | 拒绝 | 拒绝 |
| DESTRUCTIVE `reset_deployment_state` | 拒绝 | 拒绝 | 允许 | 拒绝 |

拒绝信息：`Tool Execution Denied: Tool call not allowed due to policy enforcement [No policy applies to the request (denied by default).]`

- **`tools/list` 按 Policy 过滤**：用户只看到自己角色允许的工具（按 principal 过滤，不依赖参数）。Agent 侧不必再按角色裁剪工具清单，但执行层校验保留（纵深防御）。
- 发布阶段 forbid：见下方“阶段验证”。

### 阶段验证（SHADOW）

临时加入 `stage_policies("SHADOW")` 的 2 条 group 级 forbid（change、destructive），均 ACTIVE。重跑矩阵：Viewer / Operator / Admin 的 `tools/list` 都只剩 11 个 READ 工具；READ 允许；CHANGE、DESTRUCTIVE 对 Admin 也拒绝，原因 `Policy evaluation denied due to gen_stage_change-...`（forbid 优先于 permit）。验证后已删除这 2 条，引擎恢复为 21 条工具策略。

结论：阶段切换 = 增删 group 级 forbid，不改工具 permit；被关闭的工具也从 `tools/list` 中隐藏。
- Inline schema 大小：21 个工具按 Target 序列化为 3.9 KB / 4.0 KB / 2.7 KB，部署成功，远低于配额 1.0（单位按 MB 理解）。

## S5 Memory 隔离（2026-12-06 通过）

`create_event` / `list_events` 按 `actorId + sessionId` 隔离：A/S1、A/S2、B/S1 各只返回自己的事件，B/S2 为空；`list_sessions(actorId=A)` 只返回 A 的两个会话；`delete_event` 后为空。

注意：隔离由调用参数决定，Runtime 角色可读任意 actor。`actorId` 必须由服务端从已验证 Token 的 `sub` 推导，不能取自请求体或模型输出。
