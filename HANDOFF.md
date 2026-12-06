---
task_id: "20261204-mdr-agentcore-migration"
from: "codex:current-session"
to: "kiro:pending-session"
created_at: "2026-12-04T19:35:05+08:00"
status: "ready_for_spec"
next_owner: "kiro"
---

# 交接目标

使用 Kiro CLI V3，把当前 SMB MDR 部署向导渐进式改造成符合 Amazon Bedrock AgentCore 架构的 MDR Agent。

第一轮只创建和评审 Spec，不修改代码、不创建 AgentCore 资源、不部署 AWS 资源。

目标架构：

- AgentCore Runtime 承载 MDR Agent。
- AgentCore Gateway 将现有确定性能力暴露为 MCP 工具。
- AgentCore Policy 在 Agent 代码之外执行默认拒绝授权。
- AgentCore Identity 处理用户身份和 Agent 工作负载身份。
- AgentCore Memory 首期只保存短期会话上下文。
- AgentCore Observability 和 Evaluations 提供追踪、审计和质量验证。
- 现有 CloudFormation、Step Functions、Lambda 和 AWS 检查函数继续作为确定性执行层。
- 保留现有 React Phase 1–5 向导，作为操作台和回退入口。

## 用户目标

用户希望使用 Kiro CLI 完成 AgentCore 改造。

最终产品应支持用户通过自然语言完成：

1. 检查目标 AWS 账户的 MDR 安全基线。
2. 生成有证据的差距分析和部署计划。
3. 等待用户审批。
4. 调用受控工具执行部署。
5. 追踪长时间任务。
6. 验证真实 AWS 状态。
7. 解释失败并提供安全重试。
8. 生成验收报告。

# 已完成

## 1. 建立干净项目副本

当前工作目录：

```text
/Users/liujibj/workspace/00-AgentHub/tmp/smb-mdr-clean
```

已从以下来源复制：

```text
/Users/liujibj/Downloads/smb-mdr-master
```

干净副本已排除：

- `.git`
- `.github`
- `.DS_Store`
- `.vite`

根目录 `.gitignore` 已增加：

```gitignore
.vite/
```

注意：

- 原 `Downloads` 目录未被修改。
- 当前干净副本尚未执行 `git init`。
- 不要修改或删除原 `Downloads` 目录。

## 2. 完成 AgentCore 改造计划

主要交付物：

```text
docs/MDR-AgentCore改造计划书.md
```

计划书包含：

- 当前系统评估。
- AgentCore 目标架构。
- READ、CHANGE、DESTRUCTIVE 工具分级。
- 身份、Policy、审批和 Guardrails 设计。
- Memory 数据边界。
- Observability 和 Evaluations 计划。
- 建议代码结构。
- Phase 0–6 实施任务。
- Kiro CLI 执行方式和提示词。
- 测试、灰度和 Definition of Done。

## 3. 已完成只读代码评估

已经检查：

- `frontend/src/App.tsx`
- `frontend/src/services/api.ts`
- `frontend/src/services/useDeployment.ts`
- `dev_server.py`
- `local_store.py`
- `lambdas/api/handler.py`
- `lambdas/orchestrator/handler.py`
- `lambdas/compliance/handler.py`
- `infra/app.py`
- `infra/stacks/bootstrap_stack.py`
- `templates/`
- `tests/`
- 产品和技术设计文档

# 必读文件

请按以下顺序读取：

1. `HANDOFF.md`
2. `docs/MDR-AgentCore改造计划书.md`
3. `docs/MDR-Tool-PRD-V1.0.md`
4. `docs/MDR-Tool-技术架构设计-V1.0.md`
5. `infra/stacks/bootstrap_stack.py`
6. `dev_server.py`
7. `local_store.py`
8. `lambdas/api/handler.py`
9. `lambdas/orchestrator/handler.py`
10. `lambdas/compliance/handler.py`
11. `frontend/src/services/api.ts`
12. `frontend/src/services/useDeployment.ts`
13. `tests/`

# 已确定的架构决策

以下决策不得在首轮实施中自行改变：

1. 不推翻现有 Phase 向导。
2. 新增 Agent 模式，传统向导保留。
3. Agent 不直接持有通用 boto3 管理权限。
4. 认证、授权、审批和限流不得由模型判断。
5. AgentCore Policy 使用默认拒绝。
6. 工具拆分为 READ、CHANGE、DESTRUCTIVE。
7. CHANGE 操作要求显式审批。
8. DESTRUCTIVE 操作要求管理员身份和二次审批。
9. 删除工具使用独立 Gateway Target、Lambda 和 IAM Role。
10. Agent Memory 不是部署状态的事实来源。
11. 成功结论必须来自 AWS 实时状态或确定性执行记录。
12. 现有 Step Functions 和 CloudFormation 继续负责长时间部署。
13. 首期 Agent Framework 建议使用 AgentCore CLI 的 Python Strands 模板。
14. 第一阶段只实现只读 Agent。

# 当前已知问题

## 1. 本地与生产实现分叉

`dev_server.py` 包含较完整的本地和真实 AWS 调用。

`lambdas/api`、`lambdas/orchestrator` 和 `lambdas/compliance` 又包含另一套实现。功能、路由和状态模型已经发生偏差。

Phase 0 必须先提取共享 `mdr_core`，让本地服务与 Lambda 复用同一业务逻辑。

## 2. Lambda 打包风险

当前 CDK：

```python
lambda_.Code.from_asset("lambdas/api")
```

但 API Handler 引用了仓库根目录的：

```text
local_store.py
```

该文件不会自然进入当前 Lambda 资产包。

## 3. 状态存储未抽象

当前本地 JSON 和计划中的 DynamoDB 没有统一 Repository 接口。

应新增：

```text
mdr_core/repositories/base.py
mdr_core/repositories/local_json.py
mdr_core/repositories/dynamodb.py
```

## 4. 测试与实现漂移

API 测试仍 mock `dynamodb`，当前 Handler 已改为使用 `local_store`。

测试尚未成功运行。执行：

```bash
python3 -m pytest -q
```

实际结果：

```text
No module named pytest
```

不能把现有测试记为已通过。

## 5. API 路由不一致

前端和 `dev_server.py` 暴露的功能多于生产 CDK Bootstrap Stack 中注册的路由。

Phase 0 应建立 API 契约清单并补充契约测试。

## 6. IAM 权限需要拆分

现有 Orchestrator 对多项服务使用：

```python
resources=["*"]
```

在 Agent 化前，应按只读、普通变更和删除能力拆分角色。

# 下一步

## Kiro 第一轮：只创建 Spec

在项目根目录启动：

```bash
cd /Users/liujibj/workspace/00-AgentHub/tmp/smb-mdr-clean
kiro-cli
```

然后执行：

```text
/spec new mdr-agentcore-migration
```

向 Kiro 提交：

```text
请读取 HANDOFF.md 和 docs/MDR-AgentCore改造计划书.md，并把它们作为本次改造的主要约束。

同时读取：
- docs/MDR-Tool-PRD-V1.0.md
- docs/MDR-Tool-技术架构设计-V1.0.md
- infra/stacks/bootstrap_stack.py
- dev_server.py
- local_store.py
- lambdas/
- frontend/src/
- tests/

目标：
把现有 SMB MDR 部署向导渐进式改造成符合 Amazon Bedrock AgentCore 架构的 MDR Agent。

现在只做规划，不修改代码：
1. 生成 requirements.md。
2. 生成 design.md。
3. 生成 tasks.md。
4. 把任务拆分成可独立验证的小步骤。
5. 标出当前代码、HANDOFF 和改造计划之间的冲突。
6. 保留现有 React Phase 1–5 向导。
7. Agent 不直接持有通用 AWS 变更权限。
8. 等待人工确认 Spec 后再实施。
```

## Spec 审核通过后的首个实施阶段

只执行 Phase 0：

1. 建立 Python 测试环境。
2. 建立共享 `mdr_core`。
3. 抽象 Local JSON 和 DynamoDB Repository。
4. 让 FastAPI 和 Lambda 复用共享核心代码。
5. 修复 Lambda 打包。
6. 统一 API Schema 和错误格式。
7. 修复测试漂移。
8. 运行后端测试、前端 build/lint 和 CDK synth。

Phase 0 禁止：

- 接入模型。
- 创建 AgentCore Runtime。
- 创建 Gateway 或 Policy。
- 执行 `cdk deploy`。
- 执行 `agentcore deploy`。
- 修改真实 AWS 账户。
- 删除任何 AWS 资源。

# Kiro 工作规则

每次只执行一个可验证 Task：

1. 读取 Spec 和相关文件。
2. 列出拟修改文件。
3. 说明风险。
4. 实施一个 Task。
5. 运行对应测试。
6. 报告实际命令和实际结果。
7. 测试未通过时停止，不进入下一 Task。

不要一次性执行完整 AgentCore 改造。

不要把以下内容写入代码、日志、Prompt、Memory 或交接文档：

- AccessKey。
- SecretAccessKey。
- SessionToken。
- Cognito JWT。
- Refresh Token。
- 本机 AWS Credential 文件内容。

# 外部操作与授权

## 已执行

- 没有执行 AWS API 写操作。
- 没有创建或更新 AgentCore 资源。
- 没有执行 CDK 部署。
- 没有提交 Git commit。
- 没有推送 GitHub。
- 没有发送外部消息。

## 用户已经授权

- 用户要求清理项目的 GitHub 元数据。
- 用户要求评估是否可改造成 Agent。
- 用户要求编写 AgentCore 改造计划。
- 用户要求编写本交接文档。

这些指令不构成以下授权：

- 修改真实 AWS 账户。
- 部署 AgentCore。
- 执行 CDK deploy。
- 删除云资源。
- 推送代码到远程仓库。

# 验证与未解决问题

## 已验证

- 干净副本中没有 `.git`、`.github`、`.DS_Store` 或 `.vite`。
- 未发现常见 AWS Access Key、Private Key 或 GitHub Token 模式。
- 项目规划文件存在：
  - `docs/MDR-AgentCore改造计划书.md`
- 本交接文件存在：
  - `HANDOFF.md`

## 尚未验证

- pytest 测试未运行，原因是当前 Python 环境没有 pytest。
- 前端 build 和 lint 未运行。
- CDK synth 未运行。
- 当前 Lambda 资产是否可部署未验证。
- 当前 CloudFormation 模板是否可以完整部署未验证。
- AgentCore 区域、账户权限和配额尚未验证。

## Kiro 首轮验收条件

Kiro 第一轮只在以下条件全部满足时结束：

- 已读取本交接文档和改造计划。
- 已生成 requirements、design 和 tasks。
- 没有修改业务代码。
- 没有运行 AWS 写操作。
- Spec 明确包含 Phase 0 基线修复。
- Spec 明确包含 AgentCore Runtime、Gateway、Policy、Identity、Memory、Observability 和 Evaluations。
- Spec 明确规定 Agent 不负责认证、授权和审批。
- Spec 明确保留传统 Phase 向导。

