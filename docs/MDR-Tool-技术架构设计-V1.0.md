# SMB MDR 一键部署工具 · 技术架构设计文档

> **产品名称**：SMB MDR 一键部署工具（内部代号 *MDR Deploy Wizard*）
> **文档版本**：架构设计 V1.0 ｜ 2026-07-12
> **关联文档**：MDR-Tool-PRD-V1.0.md
> **架构基调**：单账户 MVP · 客户账户内自部署 · 交付后保留 · 无服务器 · 最小复杂度
> **文档状态**：初稿 · 待技术评审

---

## 0. 修订历史

| 版本 | 日期 | 修订内容 |
|---|---|---|
| V1.0 | 2026-07-12 | 初稿：基于 PRD V1.0 及两项已确认决策（单账户 MVP、工具保留客户账户） |

---

## 1. 架构总览

### 1.1 设计约束（来自 PRD 决策）

| 约束 | 决策 | 架构含义 |
|---|---|---|
| 部署形态 | 客户账户内自部署 | 全部组件跑在客户账户，凭证/数据不出客户环境 |
| 账户范围 | 单账户 MVP 先行 | 不引入 Organizations 委托管理员；但授权层预留扩展点 |
| 交付后 | **保留在客户账户** | 工具需长期可用、低成本常驻、可复查合规——决定选无服务器 |
| 授权 | 跨账户 AssumeRole + External ID | 无长期密钥；STS 临时凭证 |
| 部署引擎 | CloudFormation / CDK | 幂等、可回滚、可重入 |

> **关键推论**：因工具**交付后保留**，其自身常驻成本必须趋近于零——这直接决定了"全无服务器（Serverless）"架构，避免任何常驻 EC2/容器/RDS 的月度费用。

### 1.2 高层架构图

<div style="font-family:-apple-system,Segoe UI,sans-serif;max-width:860px;margin:8px 0;border:1px solid #dde3ec;border-radius:12px;padding:22px;background:#fff">
  <div style="text-align:center;font-weight:700;color:#232f3e;margin-bottom:18px;font-size:15px">客户 AWS 账户（单账户）</div>

  <div style="border:2px dashed #0972d3;border-radius:10px;padding:16px;margin-bottom:16px;background:#f7fbff">
    <div style="font-size:12px;color:#0972d3;font-weight:700;margin-bottom:12px">① 工具自身组件（由引导 CFN 一键部署，交付后保留）</div>
    <div style="display:flex;gap:10px;flex-wrap:wrap;justify-content:center">
      <div style="flex:1;min-width:150px;background:#fff;border:1px solid #dde3ec;border-radius:8px;padding:10px;text-align:center;font-size:12px"><b>前端 SPA</b><br><span style="color:#8a97a8">纯 S3（HTTPS REST endpoint）</span></div>
      <div style="display:flex;align-items:center;color:#0972d3">→</div>
      <div style="flex:1;min-width:150px;background:#fff;border:1px solid #dde3ec;border-radius:8px;padding:10px;text-align:center;font-size:12px"><b>API 层</b><br><span style="color:#8a97a8">API Gateway + Lambda</span></div>
      <div style="display:flex;align-items:center;color:#0972d3">→</div>
      <div style="flex:1;min-width:150px;background:#fff;border:1px solid #dde3ec;border-radius:8px;padding:10px;text-align:center;font-size:12px"><b>编排层</b><br><span style="color:#8a97a8">Step Functions</span></div>
    </div>
    <div style="display:flex;gap:10px;flex-wrap:wrap;justify-content:center;margin-top:10px">
      <div style="flex:1;min-width:150px;background:#fff;border:1px solid #dde3ec;border-radius:8px;padding:10px;text-align:center;font-size:12px"><b>状态存储</b><br><span style="color:#8a97a8">DynamoDB（部署进度）</span></div>
      <div style="flex:1;min-width:150px;background:#fff;border:1px solid #dde3ec;border-radius:8px;padding:10px;text-align:center;font-size:12px"><b>身份</b><br><span style="color:#8a97a8">Cognito（工具登录）</span></div>
      <div style="flex:1;min-width:150px;background:#fff;border:1px solid #dde3ec;border-radius:8px;padding:10px;text-align:center;font-size:12px"><b>模板库</b><br><span style="color:#8a97a8">S3（CFN 模板）</span></div>
    </div>
  </div>

  <div style="text-align:center;color:#0972d3;font-size:20px;margin:4px 0">↓ 部署/检查（CloudFormation API）</div>

  <div style="border:2px solid #037f51;border-radius:10px;padding:16px;background:#f2faf6">
    <div style="font-size:12px;color:#037f51;font-weight:700;margin-bottom:12px">② 被部署的 MDR 安全资源（向导逐 Phase 创建）</div>
    <div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:center;font-size:11.5px">
      <span style="background:#fff;border:1px solid #a8dcc4;border-radius:6px;padding:6px 10px">CloudTrail</span>
      <span style="background:#fff;border:1px solid #a8dcc4;border-radius:6px;padding:6px 10px">Config</span>
      <span style="background:#fff;border:1px solid #a8dcc4;border-radius:6px;padding:6px 10px">VPC Flow Logs</span>
      <span style="background:#fff;border:1px solid #a8dcc4;border-radius:6px;padding:6px 10px">GuardDuty</span>
      <span style="background:#fff;border:1px solid #a8dcc4;border-radius:6px;padding:6px 10px">Security Hub</span>
      <span style="background:#fff;border:1px solid #a8dcc4;border-radius:6px;padding:6px 10px">EventBridge</span>
      <span style="background:#fff;border:1px solid #a8dcc4;border-radius:6px;padding:6px 10px">SNS</span>
      <span style="background:#fff;border:1px solid #a8dcc4;border-radius:6px;padding:6px 10px">ASR (Step Functions + Lambda)</span>
    </div>
  </div>
</div>

**说明**：工具组件（①）与被它部署的安全资源（②）**同处一个客户账户**。因此本期 MVP 中，工具对安全资源的操作是**同账户 IAM 角色**调用即可——跨账户 AssumeRole 主要用于「工具账户 ↔ 客户账户」的场景，在多账户迭代时才成为主路径（见 §4.2）。

---

## 2. 组件设计

### 2.1 前端 SPA

| 项 | 选型 | 理由 |
|---|---|---|
| 框架 | React（或 Vue） | 生态成熟，组件化利于"7步向导 + 自解释 tooltip" |
| 托管 | **纯 S3（REST endpoint，HTTPS）** | 本工具是一次性、低频、单人、单区域使用，**用不到 CDN**。砍掉 CloudFront 使引导模板更简、更符合"最小复杂度"原则（见 §2.1.1） |
| 状态 | 向导步骤状态由后端 DynamoDB 持久化 | 支持刷新/重入恢复进度 |

#### 2.1.1 为什么不用 CloudFront（设计取舍）

本工具的使用画像是**一次性、低频、单人、单区域**——CDN 的核心价值（全球加速、高并发抗压、缓存、隐藏源站）在此场景全部用不上，反而增加引导 CFN 模板的复杂度（Distribution、OAC、缓存策略）。故**砍掉 CloudFront，改用纯 S3 托管**。

唯一需要处理的是 **HTTPS**（工具涉及 STS 授权、Cognito 登录，必须加密传输）：

- ✅ 使用 **S3 REST endpoint**（`https://<bucket>.s3.<region>.amazonaws.com/...`）——**原生支持 HTTPS**，满足安全要求。
- ❌ 不使用 S3 Website endpoint——它仅支持 HTTP，不适合安全工具。
- SPA 路由改用 **hash 路由**（`/#/phase2`）以规避 REST endpoint 不支持默认文档路由的限制——前端常规做法，零额外成本。

> 高保真原型（`artifacts/mdr-tool-prototype/index.html`）已验证前端交互，可直接作为前端实现的视觉/交互蓝本。

### 2.2 API 层（API Gateway + Lambda）

- **无服务器**：无请求时零成本，契合"交付后长期保留"。
- **主要 API**（示意）：
  - `POST /deploy/{phase}` — 触发某 Phase 的部署（启动 Step Functions 执行）
  - `GET /status/{phase}` — 查询部署状态（读 DynamoDB + 轮询 CFN 堆栈状态）
  - `POST /verify` — 运行验收健康检查
  - `GET /compliance` — 拉取 Security Hub 合规评分供 Phase 5 图表
- **鉴权**：前端经 Cognito 登录 → API Gateway Cognito Authorizer 校验。

### 2.3 编排层（Step Functions）

每个 Phase 的部署 = 一个 Step Functions 状态机执行：

```
[创建/更新 CFN 堆栈] → [轮询堆栈状态] → [CREATE_COMPLETE?]
     ├─ 是 → [运行该 Phase 的检查项] → [写状态到 DynamoDB] → 成功
     └─ 否/ROLLBACK → [记录错误 + 写状态] → 失败（前端可重试）
```

- **为什么用 Step Functions**：与 ASR 同构（ASR 本身就是 Step Functions 编排），团队一套心智模型；天然支持长耗时轮询、重试、错误分支。
- **幂等**：状态机以「堆栈是否已存在且 COMPLETE」为判断，重复执行安全。

### 2.4 部署引擎（CloudFormation / CDK）

- **模板来源**：预制的 CFN 模板存放于工具的 S3 模板库；ASR 直接引用官方 CFN 包。
- **CDK vs 裸 CFN**：建议用 **CDK** 编写并 synth 出 CFN 模板（开发期），运行期由 Lambda 调 CloudFormation API 部署 synth 后的模板——兼顾开发效率与运行期简洁。
- **每 Phase 对应的堆栈**（示意）：

| Phase | 堆栈 | 关键资源 |
|---|---|---|
| P1 | `mdr-foundation` | CloudTrail、Config Recorder+DeliveryChannel、VPC Flow Logs、Budgets |
| P2 | `mdr-detection` | GuardDuty Detector（15min）、Security Hub + 标准订阅 |
| P3 | `mdr-routing` | EventBridge Rules（分级）、SNS Topic + 订阅、Chatbot（可选） |
| P4 | `mdr-response` | ASR 管理堆栈 + 所选 Playbook 成员堆栈 |
| P5 | （无新资源） | 只做检查 + 读合规评分 + 生成交付物 |

### 2.5 状态存储（DynamoDB）

- 单表：`DeploymentState`，PK = `deploymentId`，记录每个 Phase 的状态（pending/running/done/manual/failed）、堆栈 ID、时间戳、错误信息。
- 支撑向导的**可重入**：重进时前端从此表 + 实际堆栈状态渲染进度。

---

## 3. 授权与安全设计

### 3.1 工具登录鉴权

- 前端用 **Amazon Cognito** 用户池登录（交付工程师/客户管理员账号）。
- API Gateway 用 Cognito Authorizer 保护所有 API。

### 3.2 工具对 AWS 资源的权限（单账户 MVP）

- 工具的 Lambda 执行角色（同账户）被授予**最小权限**：仅本方案所需服务（`guardduty:*`、`securityhub:*`、`config:*`、`events:*`、`sns:*`、`cloudformation:*`、限定的 `iam:PassRole`）。
- 该角色在引导 CFN 部署工具时一并创建，权限清单对客户透明可审。

### 3.3 跨账户授权（为多账户迭代预留）

即便 MVP 单账户，授权层按跨账户模式设计，未来无需重构：

```
工具运行主体（Lambda 角色）
   │  sts:AssumeRole (with ExternalId)
   ▼
目标账户 IAM Role「MDR-CrossAccount-Role」
   │  信任策略：Principal = 工具主体；Condition = sts:ExternalId 匹配
   ▼
临时凭证（默认 1h，自动续期）→ 操作目标账户资源
```

- **External ID**：防混淆代理（confused deputy）攻击，工具为每次授权生成唯一值。
- **无长期密钥**：全程 STS 临时凭证；撤销 = 删除目标账户的 Role。

### 3.4 安全基线自检

工具自身遵循它所推广的安全实践：Lambda 最小权限、S3 Block Public Access、CloudTrail 记录工具自身所有 API 调用、传输与静态加密。

---

## 4. 分发与生命周期

### 4.1 分发：一个"引导 CloudFormation 模板"

客户/交付工程师执行**一个引导模板**，即在其账户内部署出完整工具：

```bash
aws cloudformation create-stack \
  --stack-name MDR-Deploy-Wizard \
  --template-url https://norvex-mdr.s3.amazonaws.com/bootstrap.yaml \
  --capabilities CAPABILITY_NAMED_IAM
```

该模板创建：前端 S3+CloudFront、API Gateway+Lambda、Step Functions、DynamoDB、Cognito、工具 IAM 角色、S3 模板库（含各 Phase 模板与 ASR 引用）。

### 4.2 多账户迭代的扩展点（非本期）

- 引入 **AWS Organizations 委托管理员**：GuardDuty/Security Hub 支持委托管理员账户集中管理成员账户。
- 工具在管理账户运行，通过跨账户 Role（§3.3 已预留）批量对成员账户执行向导。
- 前端增加"账户选择/批量部署"视图（原型已在 Phase 规划中提及为后续能力）。

### 4.3 交付后生命周期（工具保留）

| 阶段 | 说明 |
|---|---|
| 部署期 | 交付工程师运行向导完成 5 Phase |
| 保留期 | 工具保留在客户账户，客户可随时登录查看合规评分、审批 ASR 修复、重跑检查 |
| 更新 | 工具版本更新 = 更新引导堆栈（CFN 变更集），平滑升级 |
| 卸载（可选） | 客户如需移除，删除 `MDR-Deploy-Wizard` 堆栈即可（被部署的安全资源可选择保留） |

---

## 5. 成本模型（工具自身）

| 组件 | 计费模式 | 空闲成本 |
|---|---|---|
| 纯 S3（HTTPS REST endpoint） | 存储 + 请求按量 | 近乎为零（几 MB 静态资源，无 CDN 费用） |
| API Gateway + Lambda | 按调用次数 | 无调用 = 零 |
| Step Functions | 按状态转换 | 无执行 = 零 |
| DynamoDB | 按需容量 | 极低（KB 级状态数据） |
| Cognito | 按 MAU | 少量用户，免费额度内 |

> **结论**：工具"保留在客户账户"的常驻成本可忽略（预计月度 <$1，主要为 DynamoDB/存储），完全支撑长期保留策略。被部署的安全服务（GuardDuty/SecurityHub/Config）成本按客户资源量 pay-as-you-go，另由 Phase 1 的 Budgets 告警守护。

---

## 6. 关键技术风险与应对

| 风险 | 影响 | 应对 |
|---|---|---|
| CFN 堆栈部署失败/回滚 | 某 Phase 卡住 | Step Functions 捕获 ROLLBACK，前端展示错误详情 + 一键重试；幂等设计保证重试安全 |
| Config/GuardDuty 已被部分启用 | 重复启用报错 | 部署前先探测现状（describe-*），已启用则跳过或纳管，不重复创建 |
| Security Hub 首次评分延迟 | Phase 5 图表暂无数据 | 明确提示"评分需数分钟生成"，提供刷新；不阻塞交付 |
| API Gateway 403（配置类） | 前端调用失败 | 参照四步排查：URL 路径匹配、是否重新 Deploy、Resource Policy、proxy 集成映射 |
| 区域服务可用性差异 | 某区域缺服务 | 部署区域选择时校验服务可用性，给出提示 |

---

## 7. 实施里程碑（技术侧）

| 里程碑 | 交付物 |
|---|---|
| T1 | 引导 CFN 模板 + 工具骨架（S3/CloudFront/APIGW/Lambda/DDB/Cognito）部署通 |
| T2 | Step Functions 编排框架 + P1（foundation）堆栈打通，端到端跑通一个 Phase |
| T3 | P2–P4 堆栈与 ASR 集成完成，向导全流程贯通 |
| T4 | Phase 5 合规图表接 Security Hub 真实数据 + 交付物生成 |
| T5 | 首个试点客户账户实战部署验证 |

---

## 8. 待技术评审确认

1. ✅ **已定**：前端采用**纯 S3（HTTPS REST endpoint）**托管，不使用 CloudFront/Amplify（一次性工具无需 CDN）。
2. 部署引擎：CDK synth（开发期）+ 运行期调 CFN API —— 是否接受此模式。
3. 是否需要在 MVP 就实现"工具卸载"能力，还是仅文档说明删除堆栈即可。
4. ASR 版本锁定策略：跟随官方最新，还是锁定某验证过的版本。

---

*文档结束 · MDR Tool 技术架构设计 V1.0 · 待技术评审*
