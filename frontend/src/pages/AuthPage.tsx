import { useState } from 'react';
import { Card, Input, Select, Button, Alert, Space, Tag } from 'antd';
import {
  SettingOutlined,
  FileTextOutlined,
  ApiOutlined,
  CheckCircleFilled,
  ArrowLeftOutlined,
  ArrowRightOutlined,
  CopyOutlined,
  LoadingOutlined,
} from '@ant-design/icons';
import InfoTip from '../components/InfoTip';
import type { useDeployment } from '../services/useDeployment';

interface AuthPageProps {
  onNext: () => void;
  onPrev: () => void;
  onConnected: () => void;
  deployment: ReturnType<typeof useDeployment>;
}

const REGIONS = [
  { label: 'ap-southeast-1 (新加坡)', value: 'ap-southeast-1' },
  { label: 'ap-northeast-1 (东京)', value: 'ap-northeast-1' },
  { label: 'us-east-1 (弗吉尼亚北部)', value: 'us-east-1' },
  { label: 'eu-west-1 (爱尔兰)', value: 'eu-west-1' },
];

const PERMISSIONS = [
  'guardduty:*',
  'securityhub:*',
  'config:*',
  'events:* (EventBridge)',
  'sns:* / cloudformation:*',
  'iam:PassRole (限定资源)',
];

export default function AuthPage({ onNext, onPrev, onConnected, deployment }: AuthPageProps) {
  const [accountId, setAccountId] = useState('');
  const [region, setRegion] = useState('us-east-1');
  const [profileName, setProfileName] = useState('mdr-target');
  const [externalId, setExternalId] = useState('');
  const [roleArn, setRoleArn] = useState('');
  const [roleDeployed, setRoleDeployed] = useState(false);
  const [deploying, setDeploying] = useState(false);
  const [verifying, setVerifying] = useState(false);
  const [connected, setConnected] = useState(false);
  const [accountIdError, setAccountIdError] = useState('');

  // Validate AWS Account ID: 12 digits
  const validateAccountId = (value: string): boolean => {
    const cleaned = value.replace(/[-\s]/g, '');
    if (!cleaned) {
      setAccountIdError('请输入目标账户 ID');
      return false;
    }
    if (!/^\d{12}$/.test(cleaned)) {
      setAccountIdError('账户 ID 必须为 12 位数字');
      return false;
    }
    setAccountIdError('');
    return true;
  };

  const handleAccountIdChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const val = e.target.value;
    setAccountId(val);
    if (val) validateAccountId(val);
    else setAccountIdError('');
  };

  const isAccountIdValid = /^\d{12}$/.test(accountId.replace(/[-\s]/g, ''));

  // Show template-body (local file) when ExternalID not yet generated (pre-deploy),
  // switch to template-url after ExternalID is ready if S3 is available.
  const cliCommandLinux = externalId
    ? `aws cloudformation create-stack \\\n  --stack-name MDR-CrossAccount-Role \\\n  --template-body file://templates/trust-role.yaml \\\n  --parameters ParameterKey=ExternalId,ParameterValue=${externalId} \\\n  --capabilities CAPABILITY_NAMED_IAM \\\n  --profile ${profileName} \\\n  --region ${region || 'us-east-1'}`
    : `# 点击下方按钮先生成 External ID，再复制命令`;

  const cliCommandWindows = externalId
    ? `aws cloudformation create-stack \`\n  --stack-name MDR-CrossAccount-Role \`\n  --template-body file://d:\\code_repos\\smb-MDR\\templates\\trust-role.yaml \`\n  --parameters ParameterKey=ExternalId,ParameterValue=${externalId} \`\n  --capabilities CAPABILITY_NAMED_IAM \`\n  --profile ${profileName} \`\n  --region ${region || 'us-east-1'}`
    : `# 点击下方按钮先生成 External ID，再复制命令`;

  const [cmdFormat, setCmdFormat] = useState<'windows' | 'linux'>('windows');
  const cliCommand = cmdFormat === 'windows' ? cliCommandWindows : cliCommandLinux;

  const handleDeployRole = async () => {
    setDeploying(true);
    try {
      const result = await deployment.initAuth(accountId, region);
      setExternalId(result.externalId);
      setRoleArn(result.roleArn);
      setRoleDeployed(true);
    } catch {
      // Error handled by deployment hook
    } finally {
      setDeploying(false);
    }
  };

  /** Allow direct verify if account ID is valid (role may already exist from previous session) */
  const handleDirectVerify = async () => {
    setVerifying(true);
    try {
      // Get or recover externalId from backend
      const authResult = await deployment.initAuth(accountId, region);
      setExternalId(authResult.externalId);
      setRoleArn(authResult.roleArn);
      setRoleDeployed(true);

      // Verify using returned values directly (don't wait for state update)
      const { api: apiService } = await import('../services/api');
      const verifyResult = await apiService.verify({
        roleArn: authResult.roleArn,
        externalId: authResult.externalId,
        deploymentId: authResult.deploymentId,
      });

      if (verifyResult.connected) {
        setConnected(true);
        onConnected();
      }
    } catch {
      // Error shown via deployment.error → message.error in App
    } finally {
      setVerifying(false);
    }
  };

  const handleVerify = async () => {
    setVerifying(true);
    try {
      const result = await deployment.verifyConnection();
      if (result?.connected) {
        setConnected(true);
        onConnected();
      }
    } catch {
      // Error handled by deployment hook
    } finally {
      setVerifying(false);
    }
  };

  return (
    <div>
      <div className="page-kicker">Step 0 · 跨账户授权</div>
      <div className="page-title">账户授权</div>
      <div className="page-desc">
        为在您的账户内部署安全资源，工具需要具备相应 AWS 操作权限。
        <b>当前方式（MVP）</b>：使用本地 AWS CLI Profile 直接操作目标账户，请确保本地配置的 IAM 用户/角色具有所需权限。
        下方"验证连接"步骤使用第二步创建的跨账户 IAM 角色并测试连通性，用于验证账户配置是否正确。该角色可随时通过删除 CloudFormation 堆栈撤销。
      </div>

      {/* Step 1: Deploy Parameters */}
      <Card
        style={{ marginTop: 24 }}
        title={
          <Space>
            <SettingOutlined style={{ color: '#ff9900' }} />
            <span>1. 部署参数</span>
          </Space>
        }
      >
        <Space direction="vertical" style={{ width: '100%' }} size="middle">
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14 }}>
            <div>
              <label style={{ fontSize: 12.5, fontWeight: 600, color: '#4a5a70', marginBottom: 6, display: 'flex', alignItems: 'center', gap: 4 }}>
                目标账户 ID
                <InfoTip label="说明">要部署 MDR 的 AWS 账户。工具将在此账户内创建安全资源，资源与日志均留存在该账户，不外传。</InfoTip>
              </label>
              <Input
                placeholder="123456789012"
                value={accountId}
                onChange={handleAccountIdChange}
                onBlur={() => accountId && validateAccountId(accountId)}
                status={accountIdError ? 'error' : undefined}
                style={{ fontFamily: 'monospace' }}
                maxLength={14}
              />
              {accountIdError && <div style={{ color: '#d13212', fontSize: 12, marginTop: 4 }}>{accountIdError}</div>}
            </div>
            <div>
              <label style={{ fontSize: 12.5, fontWeight: 600, color: '#4a5a70', marginBottom: 6, display: 'flex', alignItems: 'center', gap: 4 }}>
                部署区域
                <InfoTip label="说明">安全服务的主部署区域。GuardDuty/SecurityHub 支持多区域聚合，此处选主区域。</InfoTip>
              </label>
              <Select
                value={region}
                onChange={setRegion}
                options={REGIONS}
                style={{ width: '100%' }}
              />
            </div>
            <div>
              <label style={{ fontSize: 12.5, fontWeight: 600, color: '#4a5a70', marginBottom: 6, display: 'flex', alignItems: 'center', gap: 4 }}>
                AWS CLI Profile
                <InfoTip label="这是什么">
                  本地 AWS CLI 的 named profile 名称，用于执行部署命令。
                  <br/><br/>需要通过 <code>aws configure --profile 名称</code> 预先配置好目标账户的 AccessKey。
                  <br/><br/>该 profile 需要具备 CloudFormation、IAM、GuardDuty、SecurityHub、Config、S3 等权限。
                  详见部署操作指南 §1.2。
                </InfoTip>
              </label>
              <Input
                value={profileName}
                onChange={(e) => setProfileName(e.target.value)}
                placeholder="mdr-target"
                style={{ fontFamily: 'monospace' }}
              />
            </div>
          </div>
          <div>
            <label style={{ fontSize: 12.5, fontWeight: 600, color: '#4a5a70', marginBottom: 6, display: 'flex', alignItems: 'center', gap: 4 }}>
              External ID
              <InfoTip label="这是什么">
                <b style={{ color: '#ff9900' }}>外部 ID</b> 是跨账户授权的防混淆密钥（confused deputy 防护）。
                只有携带此 ID 的 AssumeRole 请求才被信任。由工具自动生成，无需记忆。
              </InfoTip>
            </label>
            <Input value={externalId || '（点击"部署授权角色"后自动生成）'} readOnly style={{ fontFamily: 'monospace', background: '#f7f9fc' }} />
          </div>
        </Space>
      </Card>

      {/* Step 2: Deploy Role */}
      <Card
        style={{ marginTop: 16 }}
        title={
          <Space>
            <FileTextOutlined style={{ color: '#0972d3' }} />
            <span>2. 一键部署授权角色</span>
            <InfoTip label="这是什么">一个 CloudFormation 模板，在目标账户创建 IAM Role，权限严格限定在下方所列范围。</InfoTip>
          </Space>
        }
      >
        <div style={{ fontSize: 12, color: '#4a5a70', fontWeight: 600, marginBottom: 8 }}>
          该角色将获得的最小权限范围：
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
          {PERMISSIONS.map((p) => (
            <Tag key={p} color="green" style={{ padding: '6px 10px', fontSize: 12, fontFamily: 'monospace' }}>
              ✓ {p}
            </Tag>
          ))}
        </div>

        <div
          style={{
            background: '#232f3e',
            borderRadius: 9,
            padding: '14px 16px',
            fontFamily: 'monospace',
            fontSize: 12.5,
            color: '#8bd6a8',
            margin: '16px 0',
            whiteSpace: 'pre-wrap',
            position: 'relative',
            lineHeight: 1.7,
          }}
        >
          <Space style={{ position: 'absolute', top: 10, right: 10 }} size={4}>
            <Button
              size="small"
              type={cmdFormat === 'windows' ? 'primary' : 'default'}
              onClick={() => setCmdFormat('windows')}
              style={{ fontSize: 11, padding: '0 6px' }}
            >
              PowerShell
            </Button>
            <Button
              size="small"
              type={cmdFormat === 'linux' ? 'primary' : 'default'}
              onClick={() => setCmdFormat('linux')}
              style={{ fontSize: 11, padding: '0 6px' }}
            >
              Bash/Linux
            </Button>
            <Button
              size="small"
              icon={<CopyOutlined />}
              onClick={() => navigator.clipboard.writeText(cliCommand)}
            >
              复制
            </Button>
          </Space>
          <span style={{ color: '#7a889c' }}># 在目标账户执行，或点击下方按钮跳转控制台一键部署</span>
          {'\n'}
          {cliCommand}
        </div>

        <Button
          onClick={handleDeployRole}
          loading={deploying}
          disabled={roleDeployed || !isAccountIdValid}
          icon={roleDeployed ? <CheckCircleFilled /> : undefined}
        >
          {roleDeployed ? '参数已生成 · 请执行上方命令' : '生成 External ID 并准备命令'}
        </Button>
      </Card>

      {/* Step 3: Verify Connection */}
      <Card
        style={{ marginTop: 16, opacity: roleDeployed || isAccountIdValid ? 1 : 0.5 }}
        title={
          <Space>
            <ApiOutlined style={{ color: '#037f51' }} />
            <span>3. 验证连接</span>
            <InfoTip label="原理">
              工具用 Role ARN + External ID 调用 STS <b style={{ color: '#ff9900' }}>AssumeRole</b>，
              换取临时凭证（默认 1 小时，自动续期）。全程无长期密钥。
            </InfoTip>
          </Space>
        }
      >
        {connected ? (
          <Tag color="success" icon={<CheckCircleFilled />} style={{ padding: '6px 14px', fontSize: 13 }}>
            已连接 · STS AssumeRole 成功，临时凭证有效期 1 小时（自动续期）
          </Tag>
        ) : (
          <Space direction="vertical" style={{ width: '100%' }}>
            <div>
              <label style={{ fontSize: 12.5, fontWeight: 600, color: '#4a5a70' }}>
                Role ARN（部署后自动填充）
              </label>
              <Input
                value={roleArn || (isAccountIdValid ? `arn:aws:iam::${accountId.replace(/[-\s]/g, '')}:role/MDR-CrossAccount-Role` : '')}
                readOnly
                placeholder="输入合法账户 ID 后自动生成"
                style={{ fontFamily: 'monospace', background: '#f7f9fc' }}
              />
            </div>
            {!roleDeployed && isAccountIdValid && (
              <div style={{ fontSize: 12, color: '#0972d3', marginBottom: 4 }}>
                如已在目标账户创建过授权角色，可直接点击验证连接
              </div>
            )}
            <Button
              type="primary"
              onClick={roleDeployed ? handleVerify : handleDirectVerify}
              disabled={!isAccountIdValid}
              loading={verifying}
              icon={verifying ? <LoadingOutlined /> : undefined}
            >
              验证连接
            </Button>
          </Space>
        )}
      </Card>

      {connected && (
        <Alert
          type="success"
          showIcon
          message="授权成功"
          description="已建立与目标账户的安全连接，可以开始部署 MDR 安全体系。"
          style={{ marginTop: 16 }}
        />
      )}

      <div className="footer-nav">
        <Button icon={<ArrowLeftOutlined />} onClick={onPrev}>
          返回
        </Button>
        <Button
          type="primary"
          onClick={onNext}
          disabled={!connected}
          icon={<ArrowRightOutlined />}
          iconPosition="end"
        >
          进入 Phase 1
        </Button>
      </div>
    </div>
  );
}
