import { useState, useEffect } from 'react';
import { Card, Button, Input, Alert, Space, List, Tag } from 'antd';
import {
  NodeIndexOutlined,
  MailOutlined,
  SlackOutlined,
  SendOutlined,
  ArrowLeftOutlined,
  ArrowRightOutlined,
  CheckCircleFilled,
  CloseCircleFilled,
  RocketOutlined,
  SearchOutlined,
  ReloadOutlined,
  LinkOutlined,
} from '@ant-design/icons';
import InfoTip from '../components/InfoTip';
import StatusChip, { type DeployStatus } from '../components/StatusChip';
import type { useDeployment } from '../services/useDeployment';
import { api, type Phase3CheckResult } from '../services/api';

interface Phase3PageProps {
  onNext: () => void;
  onPrev: () => void;
  deployment: ReturnType<typeof useDeployment>;
  savedState?: any;
  onSaveState?: (state: any) => void;
}

export default function Phase3Page({ onNext, onPrev, deployment, savedState, onSaveState }: Phase3PageProps) {
  const [ebHighStatus, setEbHighStatus] = useState<DeployStatus>(savedState?.ebHighStatus || 'pending');
  const [ebMedStatus, setEbMedStatus] = useState<DeployStatus>(savedState?.ebMedStatus || 'pending');
  const [snsStatus, setSnsStatus] = useState<DeployStatus>(savedState?.snsStatus || 'pending');

  const region = deployment.state.region || 'us-east-1';
  const consoleLink = (url: string) => {
    const href = url.replace(/\{region\}/g, region);
    return (
      <a href={href} target="_blank" rel="noopener noreferrer" title="在 AWS 控制台中查看" style={{ color: '#8a97a8', fontSize: 12, marginLeft: 4 }}>
        <LinkOutlined />
      </a>
    );
  };
  const [email, setEmail] = useState('');
  const [emailSent, setEmailSent] = useState(false);
  const [emailSending, setEmailSending] = useState(false);
  const [emailError, setEmailError] = useState('');
  const [slackLinked, setSlackLinked] = useState(false);
  const [testSent, setTestSent] = useState(false);
  const [testSending, setTestSending] = useState(false);
  const [testResult, setTestResult] = useState<{ message: string; note?: string; emailSubscriptions?: number } | null>(null);
  const [testError, setTestError] = useState('');
  const [deploying, setDeploying] = useState(false);
  const [checking, setChecking] = useState(false);
  const [checkResult, setCheckResult] = useState<Phase3CheckResult | null>(savedState?.checkResult || null);

  // Persist state changes
  useEffect(() => {
    try {
      onSaveState?.({ ebHighStatus, ebMedStatus, snsStatus, checkResult, emailSent });
    } catch { /* ignore */ }
  }, [ebHighStatus, ebMedStatus, snsStatus, checkResult, emailSent]);

  const allDone = ebHighStatus === 'done' && ebMedStatus === 'done' && snsStatus === 'done';

  const handleCheck = async () => {
    setChecking(true);
    try {
      const result = await api.checkRouting();
      setCheckResult(result);
      if (result.highSeverityRule.exists) setEbHighStatus('done');
      if (result.mediumSeverityRule.exists) setEbMedStatus('done');
      if (result.snsTopic.exists) setSnsStatus('done');
    } catch { /* ignore */ }
    finally { setChecking(false); }
  };

  const checkBadge = (ok: boolean, detail: string) => (
    <Tag color={ok ? 'success' : 'warning'} icon={ok ? <CheckCircleFilled /> : <CloseCircleFilled />} style={{ fontSize: 11 }}>
      {detail}
    </Tag>
  );

  const handleDeploy = async () => {
    if (checkResult?.allReady) { setEbHighStatus('done'); setEbMedStatus('done'); setSnsStatus('done'); return; }
    setDeploying(true);
    setEbHighStatus('running');
    setEbMedStatus('running');
    setSnsStatus('running');
    setEbHighStatus('running');
    try {
      await deployment.deployPhase('p3', { email });
      setEbHighStatus('done');
      setEbMedStatus('done');
      setSnsStatus('done');
    } catch {
      setEbHighStatus('failed');
      setEbMedStatus('failed');
      setSnsStatus('failed');
    } finally {
      setDeploying(false);
    }
  };

  return (
    <div>
      <div className="page-kicker">Phase 3 · 1 天</div>
      <div className="page-title">
        通知路由
        <span style={{ fontSize: 11, padding: '3px 10px', borderRadius: 20, background: '#eaf3fc', color: '#0972d3', fontWeight: 600 }}>1 天</span>
        <span style={{ fontSize: 11, padding: '3px 10px', borderRadius: 20, background: '#fdf3e0', color: '#8a6116', fontWeight: 600 }}>半自动</span>
        <Button size="small" icon={checkResult ? <ReloadOutlined /> : <SearchOutlined />} loading={checking} onClick={handleCheck} style={{ marginLeft: 8 }}>
          {checkResult ? '重新检测' : '检测当前状态'}
        </Button>
      </div>
      <div className="page-desc">
        将安全发现按严重级别实时推送给相关人。工具会先检测通知路由是否已配置，已就绪的项自动跳过。
      </div>

      {checkResult && (
        <Alert
          type={checkResult.allReady ? 'success' : 'info'}
          showIcon
          message={checkResult.allReady ? '通知路由已全部就绪，无需重复部署' : '部分通知组件尚未配置，请点击下方按钮部署'}
          style={{ marginTop: 16 }}
        />
      )}

      {/* EventBridge Rules */}
      <Card
        style={{ marginTop: checkResult ? 12 : 24 }}
        title={
          <Space>
            <NodeIndexOutlined style={{ color: '#ff9900' }} />
            <span>EventBridge 路由规则</span>
            <InfoTip label="作用">按发现<b>严重级别</b>分流：高危→立即告警+自动修复；中危→告警；低危→仅记录。</InfoTip>
            {consoleLink(`https://{region}.console.aws.amazon.com/events/home?region={region}#/rules`)}
          </Space>
        }
      >
        <List size="small">
          <List.Item actions={[
            checkResult && checkBadge(checkResult.highSeverityRule.exists, checkResult.highSeverityRule.detail),
            <StatusChip key="s" status={ebHighStatus} />,
          ].filter(Boolean)}>
            <Space>
              <span style={{ fontWeight: 550 }}>高危 (CRITICAL/HIGH) → 立即通知 + 自动修复</span>
              <InfoTip label="规则">匹配 severity≥7 的发现，触发通知并进入修复编排。</InfoTip>
            </Space>
          </List.Item>
          <List.Item actions={[
            checkResult && checkBadge(checkResult.mediumSeverityRule.exists, checkResult.mediumSeverityRule.detail),
            <StatusChip key="s" status={ebMedStatus} />,
          ].filter(Boolean)}>
            <Space>
              <span style={{ fontWeight: 550 }}>中危 (MEDIUM) → 通知</span>
              <InfoTip label="规则">匹配中等风险发现，推送通知供人工研判。</InfoTip>
            </Space>
          </List.Item>
        </List>
      </Card>

      {/* SNS */}
      <Card
        style={{ marginTop: 16 }}
        title={
          <Space>
            <MailOutlined style={{ color: '#0972d3' }} />
            <span>SNS 邮件通知</span>
            <span style={{ fontSize: 12, color: '#8a97a8' }}>半自动 · 需收件人确认订阅</span>
          </Space>
        }
        extra={checkResult && (
          <Space>
            {checkBadge(checkResult.snsTopic.exists, checkResult.snsTopic.exists ? 'Topic 已创建' : 'Topic 未创建')}
            {checkResult.snsTopic.exists && checkBadge(checkResult.subscriptions.confirmed > 0, checkResult.subscriptions.detail)}
          </Space>
        )}
      >
        {checkResult?.snsTopic.arn && (
          <div style={{ fontSize: 12, color: '#4a5a70', fontFamily: 'monospace', background: '#f7f9fc', padding: '6px 10px', borderRadius: 6, marginBottom: 10, border: '1px solid #eaeef4' }}>
            Topic ARN: {checkResult.snsTopic.arn}
          </div>
        )}
        <List size="small">
          <List.Item actions={[<StatusChip key="s" status={snsStatus} />]}>
            <Space>
              <span style={{ fontWeight: 550 }}>创建 SNS Topic</span>
              <InfoTip label="作用">告警分发中枢。一个 Topic 可同时推送邮件、短信、Lambda 等多个订阅端。</InfoTip>
              {consoleLink(`https://{region}.console.aws.amazon.com/sns/v3/home?region={region}#/topics`)}
            </Space>
          </List.Item>
        </List>
        <Space style={{ marginTop: 10 }}>
          <Input
            placeholder="ops@company.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            style={{ width: 240, fontFamily: 'monospace' }}
          />
          <Button
            loading={emailSending}
            onClick={async () => {
              setEmailSending(true);
              setEmailError('');
              try {
                await api.subscribeSnsEmail(email);
                setEmailSent(true);
              } catch (e: unknown) {
                setEmailError(e instanceof Error ? e.message : '发送失败');
              } finally {
                setEmailSending(false);
              }
            }}
            disabled={emailSent || !email}
          >
            {emailSent ? '已发送确认邮件' : '发送确认'}
          </Button>
        </Space>
        {emailError && (
          <Alert type="error" showIcon message={emailError} style={{ marginTop: 8 }} />
        )}
        <Alert
          type="warning"
          showIcon
          message={<b>需手动确认</b>}
          description="AWS 会向该邮箱发送订阅确认邮件，收件人须点击链接才生效——这是防止垃圾订阅的机制。"
          style={{ marginTop: 10 }}
        />
      </Card>

      {/* Slack */}
      <Card
        style={{ marginTop: 16 }}
        title={
          <Space>
            <SlackOutlined style={{ color: '#6f42c1' }} />
            <span>AWS Chatbot · Slack（可选）</span>
          </Space>
        }
      >
        <Button
          icon={<SlackOutlined />}
          onClick={() => setSlackLinked(true)}
          disabled={slackLinked}
        >
          {slackLinked ? '已连接 #security-alerts' : '连接 Slack 工作区'}
        </Button>
        <Alert
          type="info"
          showIcon
          message="连接 Slack 需在 Slack 侧点击一次 OAuth 授权，之后告警会自动推送到指定频道。"
          style={{ marginTop: 10 }}
        />
      </Card>

      {/* Test */}
      <Card
        style={{ marginTop: 16 }}
        title={
          <Space>
            <SendOutlined style={{ color: '#037f51' }} />
            <span>发送测试通知</span>
          </Space>
        }
      >
        <Space direction="vertical" size={8} style={{ width: '100%' }}>
          <Button
            icon={<SendOutlined />}
            loading={testSending}
            onClick={async () => {
              setTestSending(true);
              setTestError('');
              setTestResult(null);
              try {
                const res = await api.sendTestNotification();
                setTestSent(true);
                setTestResult({ message: res.message, note: res.note, emailSubscriptions: res.emailSubscriptions });
              } catch (e: unknown) {
                setTestError(e instanceof Error ? e.message : '发送失败');
              } finally {
                setTestSending(false);
              }
            }}
            disabled={testSent}
          >
            发送测试告警
          </Button>
          {testResult && (
            <Alert
              type={testResult.emailSubscriptions && testResult.emailSubscriptions > 0 ? 'success' : 'warning'}
              showIcon
              message={testResult.message}
              description={testResult.note}
            />
          )}
          {testError && <Alert type="error" showIcon message={testError} />}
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
          {allDone || checkResult?.allReady ? '通知路由已就绪' : '一键部署通知路由'}
        </Button>
      </div>

      <div className="footer-nav">
        <Button icon={<ArrowLeftOutlined />} onClick={onPrev}>上一步</Button>
        <Button type="primary" onClick={onNext} icon={<ArrowRightOutlined />} iconPosition="end">下一步</Button>
      </div>
    </div>
  );
}
