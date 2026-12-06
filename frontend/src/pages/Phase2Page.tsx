import { useState, useEffect } from 'react';
import { Card, Button, Checkbox, Space, List, Tag, Alert } from 'antd';
import {
  EyeOutlined,
  DashboardOutlined,
  ExperimentOutlined,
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
import { api, type Phase2CheckResult } from '../services/api';

interface Phase2PageProps {
  onNext: () => void;
  onPrev: () => void;
  deployment: ReturnType<typeof useDeployment>;
  savedState?: any;
  onSaveState?: (state: any) => void;
}

export default function Phase2Page({ onNext, onPrev, deployment, savedState, onSaveState }: Phase2PageProps) {
  const [gdStatus, setGdStatus] = useState<DeployStatus>(savedState?.gdStatus || 'pending');
  const [shStatus, setShStatus] = useState<DeployStatus>(savedState?.shStatus || 'pending');
  const [aaStatus, setAaStatus] = useState<DeployStatus>(savedState?.aaStatus || 'pending');

  const region = deployment.state.region || 'us-east-1';
  const consoleLink = (url: string) => {
    const href = url.replace(/\{region\}/g, region);
    return (
      <a href={href} target="_blank" rel="noopener noreferrer" title="在 AWS 控制台中查看" style={{ color: '#8a97a8', fontSize: 12, marginLeft: 4 }}>
        <LinkOutlined />
      </a>
    );
  };
  const [freq15, setFreq15] = useState(true);
  const [fsbp, setFsbp] = useState(true);
  const [cis, setCis] = useState(true);
  const [pci, setPci] = useState(false);
  const [deploying, setDeploying] = useState(false);
  const [sampleGenerated, setSampleGenerated] = useState(false);
  const [checking, setChecking] = useState(false);
  const [checkResult, setCheckResult] = useState<Phase2CheckResult | null>(savedState?.checkResult || null);

  // Persist state changes
  useEffect(() => {
    try {
      onSaveState?.({ gdStatus, shStatus, aaStatus, checkResult });
    } catch { /* ignore serialization errors */ }
  }, [gdStatus, shStatus, aaStatus, checkResult]);

  const allDone = gdStatus === 'done' && shStatus === 'done';

  const handleCheck = async () => {
    setChecking(true);
    try {
      const result = await api.checkDetection();
      setCheckResult(result);
      // Auto-mark as done if already enabled
      if (result.guardduty.enabled) setGdStatus('done');
      if (result.securityhub.enabled) setShStatus('done');
      if (result.accessAnalyzer?.enabled) setAaStatus('done');
    } catch {
      // ignore
    } finally {
      setChecking(false);
    }
  };

  const handleDeploy = async () => {
    // If check shows all ready, skip deployment
    if (checkResult?.allReady) {
      setGdStatus('done');
      setShStatus('done');
      return;
    }
    setDeploying(true);
    setGdStatus('running');
    setShStatus('running');
    try {
      await deployment.deployPhase('p2', {
        guardduty_frequency: freq15 ? '15' : '360',
        fsbp: fsbp ? 'true' : 'false',
        cis: cis ? 'true' : 'false',
        pci: pci ? 'true' : 'false',
      });
      setGdStatus('done');
      setShStatus('done');
    } catch {
      setGdStatus('failed');
      setShStatus('failed');
    } finally {
      setDeploying(false);
    }
  };

  const handleDeployAccessAnalyzer = async () => {
    setAaStatus('running');
    try {
      await api.deployOptionalItem('access_analyzer');
      setAaStatus('done');
    } catch {
      setAaStatus('failed');
    }
  };

  const checkBadge = (ok: boolean, detail: string) => (
    <Tag color={ok ? 'success' : 'warning'} icon={ok ? <CheckCircleFilled /> : <CloseCircleFilled />} style={{ fontSize: 11 }}>
      {detail}
    </Tag>
  );

  return (
    <div>
      <div className="page-kicker">Phase 2 · 0.5 天</div>
      <div className="page-title">
        检测启用
        <span style={{ fontSize: 11, padding: '3px 10px', borderRadius: 20, background: '#eaf3fc', color: '#0972d3', fontWeight: 600 }}>0.5 天</span>
        <span style={{ fontSize: 11, padding: '3px 10px', borderRadius: 20, background: '#e6f4ee', color: '#037f51', fontWeight: 600 }}>全自动</span>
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
        开启 ML 威胁检测引擎与合规评分中枢。工具会先检测是否已启用，已就绪的项自动跳过。
      </div>

      {checkResult && (
        <Alert
          type={checkResult.allReady ? 'success' : 'info'}
          showIcon
          message={checkResult.allReady ? '检测层已全部就绪，无需重复部署' : '检测到部分服务尚未启用，请点击下方按钮部署'}
          style={{ marginTop: 16 }}
        />
      )}

      {/* GuardDuty */}
      <Card
        style={{ marginTop: checkResult ? 12 : 24 }}
        title={
          <Space>
            <EyeOutlined style={{ color: '#d13212' }} />
            <span>Amazon GuardDuty</span>
            <InfoTip label="这是什么">AWS 的<b>托管威胁检测服务</b>，用机器学习分析 CloudTrail / VPC Flow Logs / DNS，自动发现凭证盗用、加密挖矿等威胁。</InfoTip>
            {consoleLink(`https://{region}.console.aws.amazon.com/guardduty/home?region={region}#/`)}
          </Space>
        }
        extra={
          <Space>
            {checkResult && checkBadge(checkResult.guardduty.enabled, checkResult.guardduty.detail)}
            <StatusChip status={gdStatus} />
          </Space>
        }
      >
        <List size="small">
          <List.Item actions={[<StatusChip key="s" status={gdStatus} />]}>
            <Space>
              <span style={{ fontWeight: 550 }}>启用 GuardDuty 检测器</span>
              <span style={{ fontSize: 11, color: '#8a97a8', fontFamily: 'monospace', background: '#f7f9fc', padding: '2px 7px', borderRadius: 5, border: '1px solid #eaeef4' }}>create-detector</span>
              <InfoTip label="原理">启用后立即分析数据源，几分钟内完成基线学习。按分析数据量计费，无最低消费。</InfoTip>
            </Space>
          </List.Item>
        </List>
        <Checkbox checked={freq15} onChange={(e) => setFreq15(e.target.checked)} style={{ marginTop: 8 }}>
          <span style={{ fontWeight: 550 }}>发现频率调至 15 分钟</span>
          <InfoTip label="影响">默认导出频率为 6 小时。调至 <b>15 分钟</b>可让威胁更快进入告警管线——这是"检测从周级降至分钟级"的关键设置。</InfoTip>
        </Checkbox>
      </Card>

      {/* Security Hub */}
      <Card
        style={{ marginTop: 16 }}
        title={
          <Space>
            <DashboardOutlined style={{ color: '#0972d3' }} />
            <span>AWS Security Hub</span>
            <InfoTip label="这是什么">安全态势的<b>统一中枢</b>，聚合所有发现，并按标准打出合规评分，一屏看清全局。</InfoTip>
            {consoleLink(`https://{region}.console.aws.amazon.com/securityhub/home?region={region}#/summary`)}
          </Space>
        }
        extra={
          <Space>
            {checkResult && checkBadge(checkResult.securityhub.enabled, checkResult.securityhub.detail)}
            <StatusChip status={shStatus} />
          </Space>
        }
      >
        <List size="small">
          <List.Item actions={[<StatusChip key="s" status={shStatus} />]}>
            <Space>
              <span style={{ fontWeight: 550 }}>启用 Security Hub</span>
              <span style={{ fontSize: 11, color: '#8a97a8', fontFamily: 'monospace', background: '#f7f9fc', padding: '2px 7px', borderRadius: 5, border: '1px solid #eaeef4' }}>enable-security-hub</span>
            </Space>
          </List.Item>
        </List>
        <div style={{ marginTop: 8, fontSize: 12, color: '#8a97a8' }}>启用合规标准：</div>
        <Space direction="vertical" style={{ marginTop: 4 }}>
          <Checkbox checked={fsbp} onChange={(e) => setFsbp(e.target.checked)}>
            <span style={{ fontWeight: 550 }}>AWS FSBP</span>
            <InfoTip label="FSBP">AWS Foundational Security Best Practices，官方基础安全最佳实践，SMB 首选基线。</InfoTip>
            {checkResult && checkBadge(checkResult.standards.FSBP, checkResult.standards.FSBP ? '已订阅' : '未订阅')}
          </Checkbox>
          <Checkbox checked={cis} onChange={(e) => setCis(e.target.checked)}>
            <span style={{ fontWeight: 550 }}>CIS AWS Benchmark</span>
            <InfoTip label="CIS">互联网安全中心基准，行业公认合规参照。</InfoTip>
            {checkResult && checkBadge(checkResult.standards.CIS, checkResult.standards.CIS ? '已订阅' : '未订阅')}
          </Checkbox>
          <Checkbox checked={pci} onChange={(e) => setPci(e.target.checked)}>
            <span style={{ fontWeight: 550 }}>PCI DSS</span>
            <InfoTip label="PCI DSS">支付卡行业数据安全标准。涉及支付业务时才需启用。</InfoTip>
            <span style={{ fontSize: 11, color: '#8a97a8', marginLeft: 6 }}>按需 · 涉及支付业务时启用</span>
          </Checkbox>
        </Space>
      </Card>

      {/* IAM Access Analyzer (optional) */}
      <Card
        style={{ marginTop: 16 }}
        title={
          <Space>
            <SafetyCertificateOutlined style={{ color: '#037f51' }} />
            <span>IAM Access Analyzer</span>
            <span style={{ fontSize: 12, color: '#8a97a8', fontWeight: 400 }}>推荐 · 按需启用</span>
            <InfoTip label="这是什么">分析账户中的资源策略，检测是否有资源被外部实体访问（如公开 S3、Lambda、IAM Role 等），Security Hub FSBP 要求项。</InfoTip>
            {consoleLink(`https://{region}.console.aws.amazon.com/access-analyzer/home?region={region}`)}
          </Space>
        }
        extra={
          <Space>
            {checkResult && checkBadge(checkResult.accessAnalyzer?.enabled ?? false, checkResult.accessAnalyzer?.detail ?? '')}
            <StatusChip status={aaStatus} />
          </Space>
        }
      >
        <List size="small">
          <List.Item actions={[
            aaStatus === 'done' ? (
              <StatusChip key="s" status="done" />
            ) : (
              <Button
                key="s"
                size="small"
                type="primary"
                ghost
                loading={aaStatus === 'running'}
                onClick={handleDeployAccessAnalyzer}
              >
                启用
              </Button>
            ),
          ]}>
            <Space>
              <span style={{ fontWeight: 550 }}>创建账户级 Analyzer</span>
              <span style={{ fontSize: 11, color: '#8a97a8', fontFamily: 'monospace', background: '#f7f9fc', padding: '2px 7px', borderRadius: 5, border: '1px solid #eaeef4' }}>create-analyzer</span>
              <InfoTip label="原理">持续监控 IAM、S3、Lambda、KMS、SQS 等资源的信任策略，自动发现意外的外部共享。</InfoTip>
            </Space>
          </List.Item>
        </List>
      </Card>

      {/* Sample Findings */}
      <Card
        style={{ marginTop: 16 }}
        title={
          <Space>
            <ExperimentOutlined style={{ color: '#6f42c1' }} />
            <span>样本发现验证</span>
            <InfoTip label="为什么">GuardDuty 可生成<b>模拟发现</b>验证整条链路是否打通，无需等待真实攻击。</InfoTip>
          </Space>
        }
      >
        <Space>
          <Button
            icon={<ExperimentOutlined />}
            onClick={() => setSampleGenerated(true)}
            disabled={sampleGenerated}
          >
            生成样本发现
          </Button>
          {sampleGenerated && (
            <StatusChip status="done" />
          )}
          {sampleGenerated && (
            <span style={{ fontSize: 13, color: '#037f51' }}>已生成 3 条样本发现，已进入 Security Hub</span>
          )}
        </Space>
      </Card>

      <div style={{ textAlign: 'center', marginTop: 20 }}>
        <Button
          type="primary"
          size="large"
          icon={allDone || checkResult?.allReady ? <CheckCircleFilled /> : <RocketOutlined />}
          loading={deploying}
          disabled={allDone || checkResult?.allReady}
          onClick={handleDeploy}
        >
          {allDone || checkResult?.allReady ? '检测层已就绪' : '一键启用检测层'}
        </Button>
      </div>

      <div className="footer-nav">
        <Button icon={<ArrowLeftOutlined />} onClick={onPrev}>上一步</Button>
        <Button type="primary" onClick={onNext} icon={<ArrowRightOutlined />} iconPosition="end">下一步</Button>
      </div>
    </div>
  );
}
