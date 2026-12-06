# SMB MDR 一键部署工具 · 设计文档

本目录存放「SMB MDR 一键部署工具」的设计资料，供 IDE 编码时参照。

## 文档清单

| 文件 | 说明 |
|---|---|
| `MDR-Tool-PRD-V1.0.md` | **产品需求文档**：产品定位、7 步向导功能需求（含优先级 P0/P1/P2）、跨账户授权方案、非功能需求、里程碑。 |
| `MDR-Tool-技术架构设计-V1.0.md` | **技术架构设计**：无服务器架构、组件设计、Step Functions 编排、各 Phase 对应的 CloudFormation 堆栈、授权与安全、成本模型、技术风险。 |
| `MDR-Tool-技术架构设计-V2.0.md` | **技术架构设计 V2.0（AgentCore 版）**：Agent 路径、AgentCore 组件映射、身份与审批、成本与前置验证、待决策项。取代 V1.0（保留作对照）。 |
| `MDR-高保真原型.html` | **高保真交互原型**：7 步向导 + 自解释 UI + 授权流程 + Phase 5 合规图表。用浏览器打开即可点击体验，作为前端实现的视觉/交互蓝本。 |
| `../SMB 方案底稿V1.0.pdf` | 原始业务方案底稿（底稿 3 = MDR），需求来源。 |

## 关键设计约束（已确认）

- **技术选型**：AWS CDK (Python) + React 前端 + API Gateway/Lambda (Python) + Step Functions + DynamoDB + Cognito。
- **前端托管**：纯 S3（HTTPS REST endpoint），**不用 CloudFront/CDN**（一次性、低频、单人、单区域工具）；前端用 hash 路由。
- **部署形态**：客户 AWS 账户内自部署，交付后**保留**在客户账户。
- **账户范围**：单账户 MVP 先行；多账户（Organizations 委托管理员）为后续迭代，架构预留扩展点。
- **授权**：跨账户 AssumeRole + External ID，**全程无长期密钥**。
- **架构基调**：无服务器、最小复杂度（不引入 Redis/MQ/K8s/容器/RDS 等常驻组件）。
- **幂等**：每个 Phase 部署前先探测资源是否已存在，避免重复创建报错。

## 建议目录结构（供实现参考）

```
smb-MDR/
├── docs/            ← 本目录（设计文档）
├── infra/           ← CDK (Python) 基础设施
├── lambdas/         ← Lambda 函数 (Python)
├── frontend/        ← React 前端 (Vite)
└── templates/       ← 各 Phase 的 CFN/CDK 产物
```
