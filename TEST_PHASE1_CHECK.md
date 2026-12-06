# Phase 1 检测机制测试指南

## 快速测试步骤

### 1. 启动服务（LOCAL_MODE）

**终端 1 - 后端服务：**
```powershell
cd d:\code_repos\smb-MDR
.\.venv\Scripts\Activate.ps1
# LOCAL_MODE 是默认的，无需设置 $env:LOCAL_MODE
python dev_server.py
# 应显示：MDR Tool Dev Server [LOCAL (no AWS needed)]
```

**终端 2 - 前端服务：**
```powershell
cd d:\code_repos\smb-MDR\frontend
npx vite
```

### 2. 在浏览器中测试

1. 打开 http://localhost:5173/
2. 点击"开始部署" → 进入 Step 0
3. 填入任意账户 ID 和区域，点击"生成 External ID"
4. 点击"验证连接"
5. 进入 Phase 1

### 3. 测试"检测当前状态"按钮

在 Phase 1 页面，点击标题旁边的"检测当前状态"按钮，应看到：

- **手动前置项：**
  - ✅ 启用 Root 账户 MFA - 已启用（模拟）
  - ✅ 创建 IAM 管理员用户 - 找到 1 个管理员用户（admin）

- **一键自动部署项：**
  - ✅ CloudTrail 多区域审计 - 已配置（模拟）
  - ✅ AWS Config 资源合规 - 已配置（模拟）
  - ✅ VPC Flow Logs - 已配置（模拟）
  - ✅ Budgets 成本告警 - 已配置（模拟）

- **状态提示：**
  ```
  ✅ 全部已就绪！Phase 1 前置项全部通过，可以进入下一阶段
  ```

### 4. 验证按钮状态

- **"一键部署以上 4 项"按钮：** 应禁用，标签改为"全部完成"
- **"下一步"按钮：** 应启用，可点击进入 Phase 2

## CLOUD_MODE 测试（真实 AWS）

如需测试真实 AWS 账户中的检查功能：

```powershell
cd d:\code_repos\smb-MDR
.\.venv\Scripts\Activate.ps1
$env:LOCAL_MODE="false"
$env:AWS_PROFILE="mdr-target"
$env:AWS_DEFAULT_REGION="us-east-1"
python dev_server.py
```

### 检查逻辑

后端将检查以下资源：
- **CloudTrail**: 使用 `cloudtrail.list_trails()` 检查 Trail 配置
- **AWS Config**: 使用 `config.describe_configuration_recorders()` 检查 Recorder
- **VPC Flow Logs**: 使用 `ec2.describe_flow_logs()` 检查 Flow Log
- **Budgets**: 使用 `budgets.describe_budgets()` 检查预算

如果这些资源不存在或尚未配置，检查徽章会显示为 ⚠️（橙色警告）。

## 预期结果

### LOCAL_MODE
- 所有项都显示为已配置 ✅
- 可立即进入 Phase 2

### CLOUD_MODE（无资源）
- 手动项：根据 IAM 实际配置显示
- 自动项：如果资源不存在，显示 ⚠️
- `allReady` 只在所有项都存在时为 true

### CLOUD_MODE（已部署过）
- 所有项检查都通过 ✅
- 可跳过部署，直接进入 Phase 2

## 故障排除

| 现象 | 原因 | 解决方案 |
|------|------|--------|
| 检测按钮不响应 | API 调用失败 | 检查后端日志和网络连接 |
| 自动项显示为未检测 | LOCAL_MODE 下未实现 | 确保使用了最新的 dev_server.py |
| 下一步按钮仍不可用 | 检查结果未完全加载 | 刷新页面重试 |

