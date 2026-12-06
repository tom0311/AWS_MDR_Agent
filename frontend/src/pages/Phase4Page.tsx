import { useState, useEffect } from 'react';
import { Card, Button, Alert, Space, List, Tag } from 'antd';
import {
  BuildOutlined,
  SafetyCertificateOutlined,
  RocketOutlined,
  ArrowLeftOutlined,
  ArrowRightOutlined,
  CheckCircleFilled,
  LinkOutlined,
} from '@ant-design/icons';
import InfoTip from '../components/InfoTip';
import StatusChip, { type DeployStatus } from '../components/StatusChip';
import type { useDeployment } from '../services/useDeployment';

interface Phase4PageProps {
  onNext: () => void;
  onPrev: () => void;
  deployment: ReturnType<typeof useDeployment>;
  savedState?: any;
  onSaveState?: (state: any) => void;
}

export default function Phase4Page({ onNext, onPrev, deployment, savedState, onSaveState }: Phase4PageProps) {
  const [asrStatus, setAsrStatus] = useState<DeployStatus>(savedState?.asrStatus || 'pending');
  const [deploying, setDeploying] = useState(false);
  const backendStatus = deployment.state.phases.p4;

  // The ASR stack is a long-running background deployment. Treat the backend
  // phase state as the source of truth so refresh/re-entry can recover from a
  // stale locally persisted "running" status.
  useEffect(() => {
    if (backendStatus === 'done' || backendStatus === 'failed' || backendStatus === 'running') {
      setAsrStatus(backendStatus);
    }
  }, [backendStatus]);

  // Persist state changes
  useEffect(() => {
    try {
      onSaveState?.({ asrStatus });
    } catch { /* ignore */ }
  }, [asrStatus]);

  const region = deployment.state.region || 'us-east-1';
  const cfnLink = `https://${region}.console.aws.amazon.com/cloudformation/home?region=${region}#/stacks`;

  const handleDeploy = async () => {
    setDeploying(true);
    setAsrStatus('running');
    try {
      const result = await deployment.deployPhase('p4', {});
      setAsrStatus(result.status === 'done' ? 'done' : 'running');
    } catch {
      setAsrStatus('failed');
    } finally {
      setDeploying(false);
    }
  };

  return (
    <div>
      <div className="page-kicker">Phase 4 · 2 天</div>
      <div className="page-title">
        自动修复
        <span style={{ fontSize: 11, padding: '3px 10px', borderRadius: 20, background: '#eaf3fc', color: '#0972d3', fontWeight: 600 }}>2 天</span>
      </div>
      <div className="page-desc">
        部署 <b>AWS 官方 Automated Security Response (ASR)</b> 解决方案，内置 200+ 修复 Playbook，
        覆盖 FSBP/CIS 标准的常见安全问题。采用
        <b style={{ color: '#8a6116' }}>"手动批准→全自动"灰度策略</b>。
      </div>

      {/* Official ASR Info */}
      <Card
        style={{ marginTop: 24 }}
        title={
          <Space>
            <BuildOutlined style={{ color: '#ff9900' }} />
            <span>AWS 官方 ASR 方案</span>
            <InfoTip label="关于 ASR">
              <b>Automated Security Response on AWS (SO0111)</b> 是 AWS Solutions Library 中的官方开源方案。
              <br/><br/>• 200+ 修复 Playbook（覆盖 FSBP、CIS、PCI DSS）
              <br/>• 自动按 SecurityControlId 匹配对应修复动作
              <br/>• Step Functions 编排 + Lambda 执行
              <br/>• 支持 Security Hub Custom Actions 手动触发
              <br/>• 部署后可在 Security Hub 控制台通过 Actions 菜单操作
              <br/><br/>GitHub: aws-solutions/automated-security-response-on-aws
            </InfoTip>
            <a href={cfnLink} target="_blank" rel="noopener noreferrer" title="在 AWS 控制台中查看" style={{ color: '#8a97a8', fontSize: 12 }}>
              <LinkOutlined />
            </a>
          </Space>
        }
        extra={<StatusChip status={asrStatus} />}
      >
        <List size="small">
          <List.Item actions={[<StatusChip key="s" status={asrStatus} />]}>
            <Space>
              <span style={{ fontWeight: 550 }}>部署 SHARR 编排堆栈（含嵌套堆栈）</span>
              <Tag style={{ fontSize: 10 }}>SO0111</Tag>
              <InfoTip label="部署内容">
                • SHARR Orchestrator Step Functions（编排器）
                <br/>• Per-control 路由 Lambda（自动匹配 Finding → Playbook）
                <br/>• 修复 Lambda 函数集（200+ 覆盖）
                <br/>• EventBridge Rules（触发入口）
                <br/>• IAM Roles（最小权限）
                <br/><br/>⏱ 首次部署约 15-20 分钟（嵌套堆栈较多）
              </InfoTip>
            </Space>
          </List.Item>
        </List>

        {asrStatus === 'done' && (
          <Alert
            type="success"
            showIcon
            message="官方 ASR 已部署完成"
            description={
              <span>
                可在 Security Hub 控制台通过 Finding → Actions 菜单手动触发修复。
                <br/>全自动模式需在 ASR 堆栈参数中配置。
              </span>
            }
            style={{ marginTop: 12 }}
          />
        )}

        {asrStatus === 'failed' && (
          <Alert
            type="error"
            showIcon
            message="部署失败"
            description="请检查后端日志。常见原因：权限不足、区域不支持、堆栈已存在但状态异常。"
            style={{ marginTop: 12 }}
          />
        )}
      </Card>

      {/* Capabilities */}
      <Card
        style={{ marginTop: 16 }}
        title={
          <Space>
            <SafetyCertificateOutlined style={{ color: '#037f51' }} />
            <span>内置修复能力（部署后自动获得）</span>
          </Space>
        }
      >
        <List size="small" dataSource={[
          { label: 'S3 公开访问阻断', desc: '检测到公开桶自动开启 Block Public Access', control: 'S3.2' },
          { label: '安全组高危端口收敛', desc: '0.0.0.0/0 开放 22/3389 等端口自动收敛', control: 'EC2.18/EC2.19' },
          { label: 'CloudTrail 日志加密', desc: '未加密的 Trail 自动启用 KMS 加密', control: 'CloudTrail.2' },
          { label: 'IAM 密钥轮换', desc: '超期 Access Key 自动停用', control: 'IAM.3' },
          { label: 'RDS 公开访问阻断', desc: '公开 RDS 实例自动设为私有', control: 'RDS.2' },
          { label: 'EBS 默认加密', desc: '启用账户级 EBS 默认加密', control: 'EC2.7' },
          { label: '更多 200+ Playbook...', desc: '覆盖 FSBP/CIS 全部高危控制项', control: '' },
        ]} renderItem={(item) => (
          <List.Item>
            <Space>
              <CheckCircleFilled style={{ color: '#037f51', fontSize: 12 }} />
              <span style={{ fontWeight: 550 }}>{item.label}</span>
              {item.control && <Tag style={{ fontSize: 10 }}>{item.control}</Tag>}
              <span style={{ fontSize: 11.5, color: '#8a97a8' }}>{item.desc}</span>
            </Space>
          </List.Item>
        )} />
      </Card>

      {/* Links */}
      <Card
        style={{ marginTop: 16 }}
        title={<Space><LinkOutlined style={{ color: '#0972d3' }} /><span>相关链接</span></Space>}
      >
        <Space direction="vertical" size={4}>
          <a href="https://github.com/aws-solutions/automated-security-response-on-aws" target="_blank" rel="noreferrer">
            GitHub: automated-security-response-on-aws ↗
          </a>
          <a href="https://docs.aws.amazon.com/solutions/latest/automated-security-response-on-aws/solution-overview.html" target="_blank" rel="noreferrer">
            AWS 官方文档 ↗
          </a>
          <a href="https://us-east-1.console.aws.amazon.com/securityhub/home?region=us-east-1#/findings" target="_blank" rel="noreferrer">
            Security Hub 控制台（触发修复入口） ↗
          </a>
        </Space>
      </Card>

      <div style={{ textAlign: 'center', marginTop: 20 }}>
        <Button
          type="primary"
          size="large"
          icon={asrStatus === 'done' ? <CheckCircleFilled /> : <RocketOutlined />}
          loading={deploying || asrStatus === 'running'}
          disabled={asrStatus === 'done' || asrStatus === 'running'}
          onClick={handleDeploy}
        >
          {asrStatus === 'done' ? '自动修复层已部署' : asrStatus === 'running' ? '自动修复层部署中' : '部署自动修复层'}
        </Button>
      </div>

      <div className="footer-nav">
        <Button icon={<ArrowLeftOutlined />} onClick={onPrev}>上一步</Button>
        <Button type="primary" onClick={onNext} icon={<ArrowRightOutlined />} iconPosition="end">下一步</Button>
      </div>
    </div>
  );
}
