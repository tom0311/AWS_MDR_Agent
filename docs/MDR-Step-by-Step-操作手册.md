# MDR 一键部署工具 · Step-by-Step 操作手册

> **适用对象**：Norvex交付工程师  
> **版本**：V2.0 · 2026-07-21  
> **预计交付周期**：1–5 个工作日

---

## 目录

1. [环境准备](#1-环境准备)
2. [启动工具](#2-启动工具)
3. [Step 0: 账户授权](#3-step-0-账户授权)
4. [Phase 1: 前提准备](#4-phase-1-前提准备)
5. [Phase 2: 检测启用](#5-phase-2-检测启用)
6. [Phase 3: 通知路由](#6-phase-3-通知路由)
7. [Phase 4: 自动修复](#7-phase-4-自动修复)
8. [Phase 5: 验收交接](#8-phase-5-验收交接)
9. [资源清理](#9-资源清理)
10. [成本估算](#10-成本估算)
11. [常见问题](#11-常见问题)

---

## 1. 环境准备

### 1.1 本机依赖

| 依赖 | 版本 | 检查命令 | 安装 |
|------|------|---------|------|
| Python | 3.13+ | `python --version` | python.org |
| Node.js | 18+ | `node --version` | nodejs.org |
| AWS CLI | v2 | `aws --version` | aws.amazon.com/cli |

### 1.2 首次初始化

```powershell
# 进入项目目录
cd d:\code_repos\smb-MDR

# 安装 Python 依赖
pip install boto3 fastapi uvicorn

# 安装前端依赖
cd frontend && npm install && cd ..
```

### 1.3 配置 AWS 凭证

```powershell
# 配置目标账户的 named profile
aws configure --profile mdr-target
# 输入：AccessKeyId / SecretAccessKey / Region (us-east-1) / Output (json)

# 验证
aws sts get-caller-identity --profile mdr-target
```

> **要求**：操作账户需具备 CloudFormation、IAM、GuardDuty、SecurityHub、Config、SNS、EventBridge、S3、EC2、CloudTrail、Budgets、Lambda、StepFunctions、Logs 等权限。

---

## 2. 启动工具

### 终端 1：启动后端

```powershell
cd d:\code_repos\smb-MDR
$env:LOCAL_MODE="false"
$env:AWS_PROFILE="mdr-target"
$env:AWS_DEFAULT_REGION="us-east-1"
python dev_server.py
```

确认输出：
```
============================================================
  MDR Tool Dev Server  [CLOUD (real AWS)]
  http://localhost:3001/api/...
============================================================
  AWS Account : 123456789012
  ARN         : arn:aws:iam::123456789012:user/xxx
============================================================
```

### 终端 2：启动前端

```powershell
cd d:\code_repos\smb-MDR\frontend
npx vite
```

### 打开浏览器

访问 **http://localhost:5173/**

> 点击"开始部署"进入向导。

---

## 3. Step 0: 账户授权

**目的**：在目标账户创建信任角色，允许工具执行跨账户操作。

### 操作步骤

| 步骤 | 操作 | 说明 |
|------|------|------|
| ① | 填写**目标账户 ID** | 12位 AWS 账户 ID |
| ② | 选择**部署区域** | 如 `us-east-1` |
| ③ | 填写 **AWS CLI Profile** | 默认 `mdr-target` |
| ④ | 点击 **"生成 External ID"** | 系统生成唯一标识符 |
| ⑤ | **复制 CLI 命令** | 选择 PowerShell 或 Bash 格式 |
| ⑥ | 在终端**执行命令** | 创建 CloudFormation 堆栈 |
| ⑦ | 等待**堆栈创建完成** | 约 30 秒 |
| ⑧ | 点击 **"验证连接"** | 验证 AssumeRole 是否成功 |

### 手动执行的命令示例

```powershell
# 复制页面显示的命令执行（ExternalId 由系统生成）
aws cloudformation create-stack `
  --stack-name MDR-CrossAccount-Role `
  --template-body file://d:\code_repos\smb-MDR\templates\trust-role.yaml `
  --parameters ParameterKey=ExternalId,ParameterValue=<页面显示的值> `
  --capabilities CAPABILITY_NAMED_IAM `
  --profile mdr-target `
  --region us-east-1

# 等待完成
aws cloudformation wait stack-create-complete `
  --stack-name MDR-CrossAccount-Role `
  --profile mdr-target --region us-east-1
```

### 验证结果

- 页面显示 ✅ **"已连接"** + 账户 ID
- 左侧导航 Step 0 变为 ✅ 绿色

> ⚠️ **不要重复点击"生成 External ID"**，否则会导致 ID 不匹配。如需重置，先删除角色堆栈再重新操作。

---

## 4. Phase 1: 前提准备

**目的**：开启审计日志与合规数据源，为后续检测服务提供数据基础。  
**预计耗时**：0.5 天

### 4.1 检测当前状态

点击页面右上角 **"检测当前状态"** 按钮。工具自动检查：

| 检测项 | 方法 | 结果 |
|--------|------|------|
| Root MFA | IAM GetAccountSummary | ✅ 已启用 / ❌ 未启用 |
| IAM 管理员 | 搜索 AdministratorAccess 用户 | ✅ 找到 / ❌ 未找到 |
| CloudTrail | 查询 Trail 列表 | ✅ 已配置 / ❌ 未配置 |
| Config | 查询 Recorder 状态 | ✅ 录制中 / ❌ 未配置 |
| VPC Flow Logs | 逐 VPC 检查 | ✅ N/N 已覆盖 |
| Budgets | 查询预算列表 | ✅ 已配置 / ❌ 未配置 |
| S3 公开访问阻止 | 账户级设置 | ✅ / ❌ |
| EBS 默认加密 | 账户级设置 | ✅ / ❌ |
| IAM 密码策略 | CIS 合规检查 | ✅ / ❌ |

### 4.2 手动操作（2项，需客户完成）

**① 启用 Root MFA**
- 登录 AWS 控制台 → 右上角账户名 → 安全凭证 → MFA → 分配 MFA 设备
- 推荐使用虚拟 MFA（Authenticator App）

**② 创建 IAM 管理员用户**
- IAM 控制台 → 用户 → 创建用户 → 附加 `AdministratorAccess` 策略

> 完成后点击对应项的"已完成"按钮。

### 4.3 一键自动部署（4项）

点击 **"一键部署以上 4 项"**：

| 资源 | CloudFormation 堆栈 | 说明 |
|------|---------------------|------|
| CloudTrail | `mdr-foundation` | 多区域审计 Trail + S3 存储桶 |
| Config | `mdr-foundation` | 配置录制器 + 交付通道 |
| VPC Flow Logs | API 调用 | 为所有 VPC 创建日志 |
| Budgets | `mdr-foundation` | $100/月预算告警 |

> 部署约 3-5 分钟。完成后所有项显示 ✅。

### 4.4 推荐加固项（按需，3项）

每项有单独的 **"启用"** 按钮：

| 项目 | CIS 编号 | 说明 |
|------|----------|------|
| S3 账户级公开访问阻止 | 2.1.4 | 防止 S3 桶被意外公开 |
| EBS 默认加密 | 2.2.1 | 新建 EBS 卷自动加密 |
| IAM 密码策略 | 1.8-1.14 | 14位+混合字符+90天轮换 |

### 4.5 确认完成

- 所有必选项显示 ✅
- 点击 **"下一步"** 进入 Phase 2

---

## 5. Phase 2: 检测启用

**目的**：开启 ML 威胁检测引擎和合规评分中枢。  
**预计耗时**：0.5 天（全自动）

### 5.1 检测当前状态

点击 **"检测当前状态"**，自动检查 GuardDuty、Security Hub、合规标准订阅状态。

### 5.2 一键部署

点击 **"一键启用以上服务"**：

| 服务 | 操作 | 关键配置 |
|------|------|---------|
| GuardDuty | 创建 Detector | 发现频率 = 15 分钟 |
| Security Hub | 启用 + 订阅标准 | FSBP ✅ CIS ✅ PCI 按需 |

> 部署通过直接 API 调用（非 CloudFormation），约 1-2 分钟。

### 5.3 可选：IAM Access Analyzer

点击 Access Analyzer 卡片的 **"启用"** 按钮，创建账户级 Analyzer。

### 5.4 验证：生成样本发现

点击 **"生成样本发现"**，GuardDuty 生成 3 条模拟威胁，验证检测链路打通。

### 5.5 确认完成

- GuardDuty ✅ + Security Hub ✅
- 点击 **"下一步"**

---

## 6. Phase 3: 通知路由

**目的**：建立告警通知链路，确保安全事件及时送达运维团队。  
**预计耗时**：1 天

### 6.1 检测当前状态

点击 **"检测当前状态"**。

### 6.2 一键部署

点击 **"一键部署路由规则"**：

| 资源 | 说明 |
|------|------|
| EventBridge 高危规则 | severity ≥ 7 → SNS + 自动修复 |
| EventBridge 中危规则 | MEDIUM → SNS 通知 |
| SNS Topic | `mdr-security-alerts` |

### 6.3 订阅邮箱

1. 在输入框填写运维邮箱（如 `ops@company.com`）
2. 点击 **"订阅"**
3. 去邮箱 **确认订阅**（点击邮件中的确认链接）

> ⚠️ 必须点击邮件确认链接，否则不会收到告警。

### 6.4 发送测试通知

点击 **"发送测试通知"**，验证邮箱收到测试告警。

### 6.5 确认完成

- EventBridge 规则 ✅ + SNS Topic ✅ + 邮件已确认
- 点击 **"下一步"**

---

## 7. Phase 4: 自动修复

**目的**：部署 AWS 官方自动修复方案（ASR SO0111），实现安全问题自动化响应。  
**预计耗时**：2 天（首次部署 15-20 分钟）

### 7.1 部署 ASR

点击 **"一键部署 ASR"**：

- 模板来源：AWS Solutions Library 官方 S3
- 堆栈名称：`mdr-asr-orchestrator`
- 包含 ~15 个嵌套堆栈
- 创建 200+ Lambda 函数 + Step Functions 编排器

> ⏱ 首次部署约 **15-20 分钟**，请耐心等待。

### 7.2 部署成功标志

- 堆栈状态：`CREATE_COMPLETE`
- 页面显示 ✅

### 7.3 内置修复能力

部署后自动获得以下修复能力：

| 控制项 | 修复动作 |
|--------|---------|
| S3.2 | 阻断 S3 桶公开访问 |
| EC2.18/EC2.19 | 收敛安全组高危端口 |
| CloudTrail.2 | 启用日志加密 |
| IAM.3 | 轮换过期访问密钥 |
| RDS.2 | 阻断 RDS 公开访问 |
| EC2.7 | 启用 EBS 默认加密 |
| ... | 200+ 更多 Playbook |

---

## 8. Phase 5: 验收交接

**目的**：验证所有组件工作正常，生成交付文档，完成交接。  
**预计耗时**：1 天

### 8.1 查看仪表盘

页面自动加载实时数据：

| 指标 | 数据来源 | 交接标准 |
|------|---------|---------|
| 合规评分 | Security Hub 实时数据 | 有评分即可 |
| 检测数据源 | GuardDuty+SH+CT+Config | 4/4 |
| ASR 状态 | CFN 堆栈状态 | Active |
| 发现频率 | GuardDuty 设置 | FIFTEEN_MINUTES |

### 8.2 健康检查

6 项自动检查全部 ✅ 即可交接：

1. ✅ GuardDuty 运行中
2. ✅ Security Hub 聚合发现
3. ✅ EventBridge 规则已启用
4. ✅ SNS 通知已确认
5. ✅ ASR 堆栈已部署
6. ✅ CFN 堆栈健康

### 8.3 查看不合规项

- 列表展示 Security Hub 发现的不合规项
- 每项可点击跳转到 AWS 控制台查看详情

### 8.4 生成报告

点击 **"预览报告"** 生成交付文档，包含：
- 合规评分基线
- 已部署的检测源
- 已启用的修复 Playbook
- 通知渠道配置

### 8.5 交接确认

确认以上全部完成后，项目交接完毕。

---

## 9. 资源清理

### 方式 1：页面操作（推荐）

1. 进入 Phase 5 页面
2. 点击底部 **"清理所有部署资源"**
3. 弹窗确认 → 可选勾选"重置本地部署状态"
4. 如有 S3 桶包含数据 → 选择"帮我清空并删除存储桶"
5. 等待逆序删除完成
6. 如有失败项 → 点击"重试删除失败项"

### 方式 2：CLI 手动清理

```powershell
# 按逆序删除
foreach ($stack in @("mdr-asr-orchestrator","mdr-routing","mdr-foundation","MDR-CrossAccount-Role")) {
    aws cloudformation delete-stack --stack-name $stack --profile mdr-target --region us-east-1
    aws cloudformation wait stack-delete-complete --stack-name $stack --profile mdr-target --region us-east-1
    Write-Host "$stack 已删除"
}
```

---

## 10. 成本估算

| 资源 | 月度估算 |
|------|---------|
| CloudTrail | $0（首条免费） |
| AWS Config | $3-15 |
| VPC Flow Logs | $1-3 |
| GuardDuty | $1-4 |
| Security Hub | $1-5 |
| EventBridge/SNS/SFN | <$1 |
| **合计** | **≈ $6-28/月** |

---

## 11. 常见问题

### Q1: 验证连接失败 (403)
**原因**：信任角色未创建，或 ExternalId 不匹配。  
**解决**：确认角色堆栈 `MDR-CrossAccount-Role` 状态为 `CREATE_COMPLETE`。如需重置，先删除堆栈再重新生成。

### Q2: Phase 1 部署失败 (VALIDATION_FAILED)
**原因**：上次清理不彻底，残留 S3 桶名称冲突。  
**解决**：执行 `aws s3 ls --profile mdr-target | Select-String "mdr-"`，删除残留桶后重试。

### Q3: ASR 部署超时
**原因**：SO0111 模板包含 ~15 个嵌套堆栈，首次部署需 15-20 分钟。  
**解决**：耐心等待。可在 CloudFormation 控制台查看进度。

### Q4: 清理时 S3 桶删除失败
**原因**：CloudTrail 持续写入日志到桶中。  
**解决**：工具会先清空+删除桶，再删除堆栈。如仍失败，点击"重试"。

### Q5: 页面刷新后回到首页
**已修复**：工具会自动从后端恢复部署进度。如仍有问题，确认后端服务正在运行。

### Q6: Support Plan 检测显示 "Basic"
**说明**：仅提示，不影响部署。建议客户升级到 Business Support 以获取 Trusted Advisor 完整检查。
