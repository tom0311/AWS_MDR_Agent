import { useState, useEffect } from 'react';
import { Card, Button, Alert, Space, List, Spin, Tag } from 'antd';
import {
  ThunderboltOutlined,
  ExclamationCircleFilled,
  RocketOutlined,
  ArrowLeftOutlined,
  ArrowRightOutlined,
  CheckCircleFilled,
  CloseCircleFilled,
  SearchOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
  LinkOutlined,
} from '@ant-design/icons';
import InfoTip from '../components/InfoTip';
import StatusChip, { type DeployStatus } from '../components/StatusChip';
import type { useDeployment } from '../services/useDeployment';
import { api, type PrerequisiteCheckResult } from '../services/api';

interface Phase1PageProps {
  onNext: () => void;
  onPrev: () => void;
  deployment: ReturnType<typeof useDeployment>;
  savedState?: any;
  onSaveState?: (state: any) => void;
}

interface DeployItem {
  id: string;
  name: string;
  service: string;
  tipLabel: string;
  tipContent: string;
  consoleUrl?: string;
  manual?: boolean;
}

const MANUAL_ITEMS: DeployItem[] = [
  {
    id: 'root_mfa',
    name: '启用 Root 账户 MFA',
    service: 'Root MFA',
    tipLabel: '为什么必须手动',
    tipContent: 'Root 是账户最高权限，其 MFA 只能由持有人本人在控制台绑定，任何第三方工具都无权代做——这是 AWS 的硬性安全边界。',
    consoleUrl: 'https://{region}.console.aws.amazon.com/iam/home#/security_credentials',
    manual: true,
  },
  {
    id: 'iam_admin',
    name: '创建 IAM 管理员用户',
    service: 'IAM Admin',
    tipLabel: '为什么必须手动',
    tipContent: '日常运维应使用受限 IAM 用户而非 Root。首个管理员用户的权限授予建议由您亲自确认。',
    consoleUrl: 'https://{region}.console.aws.amazon.com/iam/home#/users',
    manual: true,
  },
];

const AUTO_ITEMS: DeployItem[] = [
  {
    id: 'cloudtrail',
    name: 'CloudTrail 多区域审计',
    service: 'CloudTrail',
    tipLabel: '作用',
    tipContent: '记录账户内所有 API 调用，是 GuardDuty 威胁检测的核心数据源，也是事后取证的审计底账。',
    consoleUrl: 'https://{region}.console.aws.amazon.com/cloudtrailv2/home?region={region}#/trails',
  },
  {
    id: 'config',
    name: 'AWS Config 资源合规',
    service: 'Config',
    tipLabel: '作用',
    tipContent: '持续记录资源配置变更并对照合规规则评估，是 Security Hub 合规评分的数据基础。',
    consoleUrl: 'https://{region}.console.aws.amazon.com/config/home?region={region}#/dashboard',
  },
  {
    id: 'flowlogs',
    name: 'VPC Flow Logs',
    service: 'VPC FlowLogs',
    tipLabel: '作用',
    tipContent: '捕获 VPC 网络流量元数据，供 GuardDuty 分析异常连接（如 C2 通信、端口扫描）。',
    consoleUrl: 'https://{region}.console.aws.amazon.com/vpcconsole/home?region={region}#FlowLogs:',
  },
  {
    id: 'budgets',
    name: 'Budgets 成本告警',
    service: 'Budgets',
    tipLabel: '作用',
    tipContent: '设置成本阈值告警，防止安全服务开启后成本意外增长。',
    consoleUrl: 'https://us-east-1.console.aws.amazon.com/billing/home#/budgets',
  },
];

const OPTIONAL_ITEMS: DeployItem[] = [
  {
    id: 's3_public_block',
    name: 'S3 账户级公开访问阻止',
    service: 'S3 Block Public Access',
    tipLabel: '作用',
    tipContent: '在账户级别阻止所有 S3 桶的公开访问，防止误操作导致数据泄露。CIS 2.1.4 要求项。',
    consoleUrl: 'https://s3.console.aws.amazon.com/s3/settings?region={region}',
  },
  {
    id: 'ebs_encryption',
    name: 'EBS 默认加密',
    service: 'EBS Encryption',
    tipLabel: '作用',
    tipContent: '账户级别开启 EBS 默认加密，所有新建卷自动使用 AWS 托管密钥加密。CIS 2.2.1 要求项。',
    consoleUrl: 'https://{region}.console.aws.amazon.com/ec2/home?region={region}#Settings:tab=ebsEncryption',
  },
  {
    id: 'password_policy',
    name: 'IAM 密码策略（CIS 合规）',
    service: 'IAM Password Policy',
    tipLabel: '作用',
    tipContent: '设置强密码策略：最小长度14位、要求大小写+数字+符号、90天轮换、防止重复使用24次。满足 CIS 1.8-1.14。',
    consoleUrl: 'https://{region}.console.aws.amazon.com/iam/home#/account_settings',
  },
];

export default function Phase1Page({ onNext, onPrev, deployment, savedState, onSaveState }: Phase1PageProps) {
  const [manualDone, setManualDone] = useState<Record<string, boolean>>(savedState?.manualDone || {});
  const [autoStatus, setAutoStatus] = useState<Record<string, DeployStatus>>(savedState?.autoStatus || {});
  const [optionalStatus, setOptionalStatus] = useState<Record<string, DeployStatus>>(savedState?.optionalStatus || {});
  const [deploying, setDeploying] = useState(false);
  const [allDone, setAllDone] = useState(savedState?.allDone || false);
  const [checking, setChecking] = useState(false);
  const [checkResult, setCheckResult] = useState<PrerequisiteCheckResult | null>(savedState?.checkResult || null);

  // Persist state changes
  useEffect(() => {
    try {
      onSaveState?.({ manualDone, autoStatus, optionalStatus, allDone, checkResult });
    } catch { /* ignore serialization errors */ }
  }, [manualDone, autoStatus, optionalStatus, allDone, checkResult]);

  const region = deployment.state.region || 'us-east-1';
  const consoleLink = (url?: string) => {
    if (!url) return null;
    const href = url.replace(/\{region\}/g, region);
    return (
      <a href={href} target="_blank" rel="noopener noreferrer" title="在 AWS 控制台中查看" style={{ color: '#8a97a8', fontSize: 12 }}>
        <LinkOutlined />
      </a>
    );
  };

  const handleCheck = async () => {
    setChecking(true);
    try {
      const result = await api.checkPrerequisites();
      setCheckResult(result);
      // Auto-mark manual items as done if already configured
      if (result.rootMfa.enabled) setManualDone((p) => ({ ...p, root_mfa: true }));
      if (result.iamAdmin.found) setManualDone((p) => ({ ...p, iam_admin: true }));
      // Update auto items status based on actual detection result
      setAutoStatus((p) => ({
        ...p,
        cloudtrail: result.cloudtrail.exists ? 'done' : 'pending',
        config: result.config.exists ? 'done' : 'pending',
        flowlogs: result.vpc_flow_logs.exists ? 'done' : 'pending',
        budgets: result.budgets.exists ? 'done' : 'pending',
      }));
      // Update optional items status
      setOptionalStatus((p) => ({
        ...p,
        s3_public_block: result.s3PublicBlock?.enabled ? 'done' : 'pending',
        ebs_encryption: result.ebsEncryption?.enabled ? 'done' : 'pending',
        password_policy: result.passwordPolicy?.ok ? 'done' : 'pending',
      }));
      // Check if all items are ready
      if (result.allReady) {
        setAllDone(true);
      } else {
        setAllDone(false);
      }
    } catch {
      // ignore
    } finally {
      setChecking(false);
    }
  };

  const handleManualDone = (id: string) => {
    setManualDone((prev) => ({ ...prev, [id]: true }));
  };

  const handleDeployAll = async () => {
    setDeploying(true);
    AUTO_ITEMS.forEach((item) => {
      setAutoStatus((prev) => ({ ...prev, [item.id]: 'running' }));
    });
    try {
      await deployment.deployPhase('p1');
      AUTO_ITEMS.forEach((item) => {
        setAutoStatus((prev) => ({ ...prev, [item.id]: 'done' }));
      });
      setAllDone(true);
    } catch {
      AUTO_ITEMS.forEach((item) => {
        setAutoStatus((prev) => ({ ...prev, [item.id]: 'failed' }));
      });
    } finally {
      setDeploying(false);
    }
  };

  const handleOptionalDeploy = async (itemId: string) => {
    setOptionalStatus((prev) => ({ ...prev, [itemId]: 'running' }));
    try {
      await api.deployOptionalItem(itemId);
      setOptionalStatus((prev) => ({ ...prev, [itemId]: 'done' }));
    } catch {
      setOptionalStatus((prev) => ({ ...prev, [itemId]: 'failed' }));
    }
  };

  const renderCheckBadge = (id: string) => {
    if (!checkResult) return null;
    let ok = false;
    let detail = '';
    
    if (id === 'root_mfa') {
      ok = checkResult.rootMfa.enabled;
      detail = checkResult.rootMfa.detail;
    } else if (id === 'iam_admin') {
      ok = checkResult.iamAdmin.found;
      detail = checkResult.iamAdmin.detail;
    } else if (id === 'cloudtrail') {
      ok = checkResult.cloudtrail.exists;
      detail = checkResult.cloudtrail.detail;
    } else if (id === 'config') {
      ok = checkResult.config.exists;
      detail = checkResult.config.detail;
    } else if (id === 'flowlogs') {
      ok = checkResult.vpc_flow_logs.exists;
      detail = checkResult.vpc_flow_logs.detail;
    } else if (id === 'budgets') {
      ok = checkResult.budgets.exists;
      detail = checkResult.budgets.detail;
    } else if (id === 's3_public_block') {
      ok = checkResult.s3PublicBlock?.enabled ?? false;
      detail = checkResult.s3PublicBlock?.detail ?? '';
    } else if (id === 'ebs_encryption') {
      ok = checkResult.ebsEncryption?.enabled ?? false;
      detail = checkResult.ebsEncryption?.detail ?? '';
    } else if (id === 'password_policy') {
      ok = checkResult.passwordPolicy?.ok ?? false;
      detail = checkResult.passwordPolicy?.detail ?? '';
    } else if (id === 'support_plan') {
      ok = checkResult.supportPlan?.ok ?? false;
      detail = checkResult.supportPlan?.detail ?? '';
    }
    
    const extra = id === 'iam_admin' && checkResult.iamAdmin.users.length > 0
      ? `：${checkResult.iamAdmin.users.join(', ')}`
      : '';

    // For VPC Flow Logs, show per-VPC coverage detail
    if (id === 'flowlogs' && checkResult.vpc_flow_logs.coverage) {
      const cov = checkResult.vpc_flow_logs.coverage;
      return (
        <Space size={4} wrap>
          <Tag
            color={ok ? 'success' : 'warning'}
            icon={ok ? <CheckCircleFilled /> : <CloseCircleFilled />}
            style={{ fontSize: 11 }}
          >
            {cov.covered}/{cov.total} VPC 已覆盖
          </Tag>
          {!ok && cov.vpcs.filter(v => !v.covered).map(v => (
            <Tag key={v.vpcId} color="warning" style={{ fontSize: 10 }}>
              {v.name || v.vpcId} 未覆盖
            </Tag>
          ))}
        </Space>
      );
    }
    
    return (
      <Tag
        color={ok ? 'success' : 'warning'}
        icon={ok ? <CheckCircleFilled /> : <CloseCircleFilled />}
        style={{ fontSize: 11 }}
      >
        {detail}{extra}
      </Tag>
    );
  };

  return (
    <div>
      <div className="page-kicker">Phase 1 · 0.5 天</div>
      <div className="page-title">
        前提准备
        <span style={{ fontSize: 11, padding: '3px 10px', borderRadius: 20, background: '#eaf3fc', color: '#0972d3', fontWeight: 600 }}>
          0.5 天
        </span>
        <Button
          size="small"
          icon={checkResult ? <ReloadOutlined /> : <SearchOutlined />}
          loading={checking}
          onClick={handleCheck}
          style={{ marginLeft: 8 }}
        >
          {checkResult ? '重新检测' : '检测当前状态'}
        </Button>
      </div>
      <div className="page-desc">
        开启审计与合规数据源。工具会先检测当前状态，<b style={{ color: '#8a6116' }}>2 项账户级安全设置无法通过 API 完成</b>需手动操作；4 项核心基础一键部署；3 项加固推荐按需启用。
      </div>

      {/* Manual items */}
      <Card
        style={{ marginTop: 20 }}
        title={
          <Space>
            <ExclamationCircleFilled style={{ color: '#8a6116' }} />
            <span>手动前置项</span>
            <span style={{ fontSize: 12, color: '#8a97a8', fontWeight: 400 }}>由您亲自操作</span>
          </Space>
        }
      >
        {!checkResult && !checking && (
          <Alert
            type="info"
            showIcon
            message={'点击右上角"检测当前状态"，工具将自动检查账户内前置项是否已完成'}
            style={{ marginBottom: 12 }}
          />
        )}
        {checking && (
          <div style={{ textAlign: 'center', padding: '16px 0' }}>
            <Spin tip="正在检测账户状态..." />
          </div>
        )}
        {checkResult && !checking && (
          <List
            dataSource={MANUAL_ITEMS}
            renderItem={(item) => {
              const isAlreadyDone = item.id === 'root_mfa'
                ? checkResult.rootMfa.enabled
                : checkResult.iamAdmin.found;
              return (
                <List.Item
                  actions={[
                    isAlreadyDone || manualDone[item.id] ? (
                      <StatusChip status="done" key="s" />
                    ) : (
                      <Space key="s">
                        <StatusChip status="manual" />
                        <Button size="small" onClick={() => handleManualDone(item.id)}>
                          已完成
                        </Button>
                      </Space>
                    ),
                  ]}
                >
                  <Space direction="vertical" size={4}>
                    <Space>
                      <span style={{ fontWeight: 550 }}>{item.name}</span>
                      <span style={{ fontSize: 11, color: '#8a97a8', fontFamily: 'monospace', background: '#f7f9fc', padding: '2px 7px', borderRadius: 5, border: '1px solid #eaeef4' }}>
                        {item.service}
                      </span>
                      <InfoTip label={item.tipLabel}>{item.tipContent}</InfoTip>
                      {consoleLink(item.consoleUrl)}
                    </Space>
                    {renderCheckBadge(item.id)}
                    {!isAlreadyDone && !manualDone[item.id] && (
                      <div style={{ fontSize: 12, color: '#8a6116' }}>
                        {item.id === 'root_mfa'
                          ? '→ 请登录 AWS 控制台 → 账户 → 安全凭证 → 启用 MFA'
                          : '→ 请在 IAM 控制台创建具有 AdministratorAccess 的用户'}
                      </div>
                    )}
                  </Space>
                </List.Item>
              );
            }}
          />
        )}
        {/* Fallback list before check */}
        {!checkResult && !checking && (
          <List
            dataSource={MANUAL_ITEMS}
            renderItem={(item) => (
              <List.Item
                actions={[
                  manualDone[item.id] ? (
                    <StatusChip status="done" key="s" />
                  ) : (
                    <Space key="s">
                      <StatusChip status="manual" />
                      <Button size="small" onClick={() => handleManualDone(item.id)}>
                        已完成
                      </Button>
                    </Space>
                  ),
                ]}
              >
                <Space>
                  <span style={{ fontWeight: 550 }}>{item.name}</span>
                  <span style={{ fontSize: 11, color: '#8a97a8', fontFamily: 'monospace', background: '#f7f9fc', padding: '2px 7px', borderRadius: 5, border: '1px solid #eaeef4' }}>
                    {item.service}
                  </span>
                  <InfoTip label={item.tipLabel}>{item.tipContent}</InfoTip>
                  {consoleLink(item.consoleUrl)}
                </Space>
              </List.Item>
            )}
          />
        )}
      </Card>

      {/* Auto items */}
      <Card
        style={{ marginTop: 16 }}
        title={
          <Space>
            <ThunderboltOutlined style={{ color: '#037f51' }} />
            <span>一键自动部署项</span>
            <span style={{ fontSize: 12, color: '#8a97a8', fontWeight: 400 }}>工具通过 CloudFormation + API 完成</span>
          </Space>
        }
      >
        {checkResult && (
          <Alert
            type={checkResult.allReady ? 'success' : 'info'}
            showIcon
            message={
              checkResult.allReady
                ? '✅ 全部已就绪！Phase 1 前置项全部通过，可以进入下一阶段'
                : '检测结果已显示（绿色✅表示已存在，可跳过部署；橙色⚠️表示未部署）'
            }
            style={{ marginBottom: 12 }}
          />
        )}
        <List
          dataSource={AUTO_ITEMS}
          renderItem={(item) => (
            <List.Item
              actions={[
                <Space key="s" size={8}>
                  {checkResult && renderCheckBadge(item.id)}
                  <StatusChip key="sc" status={autoStatus[item.id] || 'pending'} />
                </Space>,
              ]}
            >
              <Space>
                <span style={{ fontWeight: 550 }}>{item.name}</span>
                <span style={{ fontSize: 11, color: '#8a97a8', fontFamily: 'monospace', background: '#f7f9fc', padding: '2px 7px', borderRadius: 5, border: '1px solid #eaeef4' }}>
                  {item.service}
                </span>
                <InfoTip label={item.tipLabel}>{item.tipContent}</InfoTip>
                {consoleLink(item.consoleUrl)}
              </Space>
            </List.Item>
          )}
        />
        <Button
          type="primary"
          icon={allDone ? <CheckCircleFilled /> : <RocketOutlined />}
          loading={deploying}
          disabled={allDone || checkResult?.allReady}
          onClick={handleDeployAll}
          style={{ marginTop: 14 }}
        >
          {allDone || checkResult?.allReady ? '全部完成' : '一键部署以上 4 项'}
        </Button>
      </Card>

      {/* Optional security hardening items */}
      <Card
        style={{ marginTop: 16 }}
        title={
          <Space>
            <SafetyCertificateOutlined style={{ color: '#0972d3' }} />
            <span>推荐加固项</span>
            <span style={{ fontSize: 12, color: '#8a97a8', fontWeight: 400 }}>按需启用 · 不影响部署流程</span>
          </Space>
        }
      >
        {checkResult && (
          <Alert
            type="info"
            showIcon
            message="以下项目为 CIS 合规推荐，可按需单独启用，不影响后续部署。"
            style={{ marginBottom: 12 }}
          />
        )}
        <List
          dataSource={OPTIONAL_ITEMS}
          renderItem={(item) => (
            <List.Item
              actions={[
                <Space key="s" size={8}>
                  {checkResult && renderCheckBadge(item.id)}
                  {optionalStatus[item.id] === 'done' ? (
                    <StatusChip key="sc" status="done" />
                  ) : (
                    <Button
                      size="small"
                      type="primary"
                      ghost
                      loading={optionalStatus[item.id] === 'running'}
                      disabled={optionalStatus[item.id] === 'done'}
                      onClick={() => handleOptionalDeploy(item.id)}
                    >
                      启用
                    </Button>
                  )}
                </Space>,
              ]}
            >
              <Space>
                <span style={{ fontWeight: 550 }}>{item.name}</span>
                <span style={{ fontSize: 11, color: '#8a97a8', fontFamily: 'monospace', background: '#f7f9fc', padding: '2px 7px', borderRadius: 5, border: '1px solid #eaeef4' }}>
                  {item.service}
                </span>
                <InfoTip label={item.tipLabel}>{item.tipContent}</InfoTip>
                {consoleLink(item.consoleUrl)}
              </Space>
            </List.Item>
          )}
        />
      </Card>

      {/* Support Plan check (info only) */}
      {checkResult && (
        <Card
          style={{ marginTop: 16 }}
          size="small"
          title={
            <Space>
              <span style={{ fontWeight: 550 }}>AWS Support Plan（仅检测）</span>
              <InfoTip label="为什么">Business 或 Enterprise 级 Support 才能获取 Trusted Advisor 完整检查和技术支持响应 SLA。</InfoTip>
            </Space>
          }
        >
          <Space>
            {renderCheckBadge('support_plan')}
            {!checkResult.supportPlan?.ok && (
              <span style={{ fontSize: 12, color: '#8a6116' }}>
                建议升级到 Business Support 以获取完整安全检查能力
              </span>
            )}
          </Space>
        </Card>
      )}

      <div className="footer-nav">
        <Button icon={<ArrowLeftOutlined />} onClick={onPrev}>上一步</Button>
        <Button 
          type="primary" 
          onClick={onNext} 
          icon={<ArrowRightOutlined />} 
          iconPosition="end"
          disabled={!allDone && !checkResult?.allReady}
        >
          下一步
        </Button>
      </div>
    </div>
  );
}
