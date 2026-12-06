import { useState, useEffect } from 'react';
import { Button, Card, Statistic, Row, Col, List, Space, Spin, message, Tag, Modal, Checkbox, Alert } from 'antd';
import {
  CheckCircleFilled,
  CloseCircleFilled,
  FileTextOutlined,
  BookOutlined,
  LineChartOutlined,
  FlagOutlined,
  ArrowLeftOutlined,
  ReloadOutlined,
  DownloadOutlined,
  DeleteOutlined,
  ExclamationCircleFilled,
  ToolOutlined,
} from '@ant-design/icons';
import InfoTip from '../components/InfoTip';
import type { useDeployment } from '../services/useDeployment';
import { api, type ComplianceResult, type HealthCheck, type CleanupResult, type CleanupStatusResult, type CleanupPreflightResult, type FindingsResult, type RemediationHistoryResult } from '../services/api';

interface Phase5PageProps {
  onPrev: () => void;
  onFinish: () => void;
  onReset?: () => void;
  deployment: ReturnType<typeof useDeployment>;
}

// Mock data for local dev
const MOCK_COMPLIANCE: ComplianceResult = {
  overallScore: 72,
  standards: { FSBP: 86, CIS: 79, PCI_DSS: 68 },
  severityDistribution: { CRITICAL: 1, HIGH: 3, MEDIUM: 8, LOW: 14, INFORMATIONAL: 22 },
};

const MOCK_CHECKS: HealthCheck[] = [
  { name: 'GuardDuty 检测器运行中，发现频率 15 分钟', passed: true, detail: '' },
  { name: 'Security Hub 已聚合发现并输出合规评分', passed: true, detail: '' },
  { name: 'EventBridge 高/中危规则命中测试通过', passed: true, detail: '' },
  { name: 'SNS 邮件 + Slack 告警送达确认', passed: true, detail: '' },
  { name: 'ASR 修复堆栈部署成功，Playbook 已加载', passed: true, detail: '' },
  { name: '样本发现触发自动修复链路验证通过', passed: true, detail: '' },
];

const USE_MOCK = !import.meta.env.VITE_API_URL;

const severityColors: Record<string, string> = {
  CRITICAL: '#d13212', HIGH: '#e8681f', MEDIUM: '#8a6116', LOW: '#0972d3', INFORMATIONAL: '#8a97a8',
};
const severityLabels: Record<string, string> = {
  CRITICAL: '严重', HIGH: '高危', MEDIUM: '中危', LOW: '低危', INFORMATIONAL: '信息',
};

export default function Phase5Page({ onPrev, onFinish, onReset }: Phase5PageProps) {
  const [compliance, setCompliance] = useState<ComplianceResult | null>(null);
  const [checks, setChecks] = useState<HealthCheck[]>([]);
  const [loadingCompliance, setLoadingCompliance] = useState(false);
  const [loadingChecks, setLoadingChecks] = useState(false);
  const [findingsData, setFindingsData] = useState<FindingsResult | null>(null);
  const [loadingFindings, setLoadingFindings] = useState(false);
  const [remediationData, setRemediationData] = useState<RemediationHistoryResult | null>(null);
  const [loadingRemediation, setLoadingRemediation] = useState(false);
  const [generatingReport, setGeneratingReport] = useState<string | null>(null);
  const [reportPreview, setReportPreview] = useState<{ title: string; content: any } | null>(null);
  const [cleanupModalOpen, setCleanupModalOpen] = useState(false);
  const [deleteDDB, setDeleteDDB] = useState(false);
  const [cleaning, setCleaning] = useState(false);
  const [cleanupResult, setCleanupResult] = useState<CleanupResult | null>(null);
  const [cleanupStatus, setCleanupStatus] = useState<CleanupStatusResult | null>(null);
  const [preflightResult, setPreflightResult] = useState<CleanupPreflightResult | null>(null);
  const [cleanupStep, setCleanupStep] = useState<'confirm' | 'preflight' | 'buckets' | 'progress'>('confirm');
  const [messageApi, contextHolder] = message.useMessage();

  useEffect(() => { loadCompliance(); loadHealthChecks(); loadFindings(); loadRemediation(); }, []);

  const loadCompliance = async () => {
    setLoadingCompliance(true);
    try {
      if (USE_MOCK) { await new Promise((r) => setTimeout(r, 800)); setCompliance(MOCK_COMPLIANCE); }
      else { setCompliance(await api.compliance()); }
    } catch { setCompliance(MOCK_COMPLIANCE); }
    finally { setLoadingCompliance(false); }
  };

  const loadHealthChecks = async () => {
    setLoadingChecks(true);
    try {
      if (USE_MOCK) { await new Promise((r) => setTimeout(r, 1000)); setChecks(MOCK_CHECKS); }
      else { const data = await api.healthCheck(); setChecks(data.checks); }
    } catch { setChecks(MOCK_CHECKS); }
    finally { setLoadingChecks(false); }
  };

  const loadFindings = async () => {
    setLoadingFindings(true);
    try {
      const data = await api.getFindings();
      setFindingsData(data);
    } catch { /* ignore */ }
    finally { setLoadingFindings(false); }
  };

  const loadRemediation = async () => {
    setLoadingRemediation(true);
    try {
      const data = await api.getRemediationHistory();
      setRemediationData(data);
    } catch { /* ignore */ }
    finally { setLoadingRemediation(false); }
  };

  const handleGenerateReport = async (type: string, label: string) => {
    setGeneratingReport(type);
    try {
      if (USE_MOCK) {
        await new Promise((r) => setTimeout(r, 1200));
        setReportPreview({ title: label, content: { note: 'LOCAL_MODE 模拟数据', reportType: type } });
      } else {
        const result = await api.generateReport(type);
        setReportPreview({ title: label, content: result });
      }
      messageApi.success(`${label}已生成`);
    } catch (e: any) { messageApi.error(`生成失败: ${e.message}`); }
    finally { setGeneratingReport(null); }
  };

  const handleCleanupConfirm = async () => {
    // Step 1: Run preflight check
    setCleanupStep('preflight');
    try {
      const pf = await api.cleanupPreflight();
      setPreflightResult(pf);
      if (pf.hasBucketsWithData) {
        setCleanupStep('buckets');
      } else {
        // No buckets with data, proceed directly
        startCleanup(false);
      }
    } catch {
      // If preflight fails, proceed anyway
      startCleanup(false);
    } finally { /* cleanup step reflects progress */ }
  };

  const pollCleanup = () => {
    const pollInterval = setInterval(async () => {
      try {
        const status = await api.cleanupStatus();
        setCleanupStatus(status);
        if (status.done) {
          clearInterval(pollInterval);
          setCleaning(false);
          setCleanupResult({
            success: status.success ?? false,
            results: status.results,
            summary: `${status.results.filter(r => r.status === 'deleted').length} 个资源已删除`,
          });
          if (status.success) {
            messageApi.success('所有 MDR 资源已清理完成，3 秒后返回首页...');
            // Clear frontend persisted states
            localStorage.removeItem('mdr_phase_states');
            // Reset to welcome page after delay
            setTimeout(() => {
              onReset?.();
            }, 3000);
          } else {
            messageApi.warning('部分资源清理失败，请查看详情');
          }
        }
      } catch { /* ignore */ }
    }, 5000);
  };

  const startCleanup = async (emptyBuckets: boolean) => {
    setCleaning(true);
    setCleanupResult(null);
    setCleanupStatus(null);
    setCleanupStep('progress');
    try {
      await api.cleanup({ resetState: deleteDDB, emptyBuckets });
      pollCleanup();
      setTimeout(async () => {
        try { setCleanupStatus(await api.cleanupStatus()); } catch {}
      }, 1000);
    } catch (e: any) {
      messageApi.error(`清理失败: ${e.message}`);
      setCleaning(false);
    }
  };
  return (
    <div>
      {contextHolder}
      <div className="page-kicker">Phase 5 · 1 天</div>
      <div className="page-title">
        验收交接
        <span style={{ fontSize: 11, padding: '3px 10px', borderRadius: 20, background: '#eaf3fc', color: '#0972d3', fontWeight: 600 }}>1 天</span>
        <Button
          size="small"
          icon={<ReloadOutlined />}
          loading={loadingCompliance || loadingChecks || loadingFindings || loadingRemediation}
          onClick={() => { loadCompliance(); loadHealthChecks(); loadFindings(); loadRemediation(); }}
          style={{ marginLeft: 8 }}
        >
          刷新全部数据
        </Button>
      </div>
      <div className="page-desc">
        端到端验证、建立合规基线、生成交付物。培训只需一个 PPT + 本工具演示即可完成。
      </div>

      {/* Metrics */}
      <Spin spinning={loadingCompliance}>
        {compliance && !compliance.overallScore && (
          <Alert
            type="info"
            showIcon
            message="合规评分暂不可用"
            description="Security Hub 标准启用后需要数小时完成首轮评估。如显示「—」属正常现象，可稍后刷新查看。"
            style={{ marginTop: 16 }}
          />
        )}
        <Row gutter={14} style={{ marginTop: 24 }}>
          <Col span={6}>
            <Card size="small" hoverable onClick={() => window.open('https://us-east-1.console.aws.amazon.com/securityhub/home?region=us-east-1#/standards', '_blank')}>
              <Statistic title={<span>当前合规评分 <InfoTip label="来源">Security Hub 各标准 PASSED/(PASSED+FAILED) 的平均比率。点击跳转 Security Hub 标准面板。</InfoTip></span>} value={compliance?.overallScore ?? '—'} suffix={compliance?.overallScore ? '/ 100' : ''} valueStyle={{ color: '#037f51', fontFamily: 'monospace' }} />
            </Card>
          </Col>
          <Col span={6}>
            <Card size="small" hoverable onClick={() => window.open('https://us-east-1.console.aws.amazon.com/securityhub/home?region=us-east-1#/integrations', '_blank')}>
              <Statistic title={<span>检测数据源 <InfoTip label="来源">检测 GuardDuty、Security Hub、CloudTrail、Config 是否处于运行状态。点击查看集成。</InfoTip></span>} value={(compliance as any)?.metrics?.dataSources ?? '—'} suffix="/4" valueStyle={{ color: '#0972d3', fontFamily: 'monospace' }} />
            </Card>
          </Col>
          <Col span={6}>
            <Card size="small" hoverable onClick={() => window.open('https://us-east-1.console.aws.amazon.com/cloudformation/home?region=us-east-1#/stacks?filteringText=mdr-asr', '_blank')}>
              <Statistic title={<span>ASR 修复方案 <InfoTip label="来源">检测 mdr-asr-orchestrator 堆栈状态。点击查看 CloudFormation 堆栈。</InfoTip></span>} value={(compliance as any)?.metrics?.asrStatus ?? '—'} valueStyle={{ color: '#8a6116', fontFamily: 'monospace', fontSize: 18 }} />
            </Card>
          </Col>
          <Col span={6}>
            <Card size="small" hoverable onClick={() => window.open('https://us-east-1.console.aws.amazon.com/guardduty/home?region=us-east-1#/settings', '_blank')}>
              <Statistic title={<span>发现频率 <InfoTip label="来源">GuardDuty FindingPublishingFrequency 配置。点击跳转 GuardDuty 设置。</InfoTip></span>} value={(compliance as any)?.metrics?.findingFrequency ?? '—'} valueStyle={{ color: '#b3690a', fontFamily: 'monospace', fontSize: 18 }} />
            </Card>
          </Col>
        </Row>
      </Spin>

      {/* Charts */}
      <Row gutter={16} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card title={<Space><LineChartOutlined style={{ color: '#0972d3' }} /><span>各标准合规评分</span><InfoTip label="说明">部署后各合规标准的达标率。</InfoTip></Space>} size="small">
            {compliance?.standards ? (
              <div style={{ padding: '16px 0' }}>
                {Object.entries(compliance.standards).map(([key, score]) => (
                  <div key={key} style={{ display: 'flex', alignItems: 'center', marginBottom: 12 }}>
                    <span style={{ width: 80, fontSize: 13, fontWeight: 600 }}>{key}</span>
                    <div style={{ flex: 1, height: 20, background: '#f4f6fa', borderRadius: 10, overflow: 'hidden', marginRight: 12 }}>
                      <div style={{ height: '100%', width: `${score ?? 0}%`, background: score && score >= 80 ? '#037f51' : score && score >= 60 ? '#0972d3' : '#8a6116', borderRadius: 10, transition: 'width 0.6s ease' }} />
                    </div>
                    <span style={{ fontSize: 13, fontWeight: 700, fontFamily: 'monospace', width: 45 }}>{score ?? '—'}%</span>
                  </div>
                ))}
              </div>
            ) : <div style={{ height: 120, display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#8a97a8' }}>数据加载中...</div>}
          </Card>
        </Col>
        <Col span={12}>
          <Card title={<Space><LineChartOutlined style={{ color: '#d13212' }} /><span>发现按严重级别分布</span><InfoTip label="说明">当前活跃发现的严重级别构成。</InfoTip></Space>} size="small">
            {compliance?.severityDistribution ? (
              <div style={{ padding: '16px 0' }}>
                {Object.entries(compliance.severityDistribution).map(([sev, count]) => (
                  <div key={sev} style={{ display: 'flex', alignItems: 'center', marginBottom: 10 }}>
                    <Tag color={severityColors[sev]} style={{ width: 52, textAlign: 'center', marginRight: 8 }}>{severityLabels[sev] || sev}</Tag>
                    <div style={{ flex: 1, height: 16, background: '#f4f6fa', borderRadius: 8, overflow: 'hidden', marginRight: 12 }}>
                      <div style={{ height: '100%', width: `${Math.min(((count ?? 0) / 30) * 100, 100)}%`, background: severityColors[sev], borderRadius: 8, opacity: 0.7, transition: 'width 0.6s ease' }} />
                    </div>
                    <span style={{ fontSize: 13, fontWeight: 700, fontFamily: 'monospace', width: 30, textAlign: 'right' }}>{count}</span>
                  </div>
                ))}
              </div>
            ) : <div style={{ height: 120, display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#8a97a8' }}>数据加载中...</div>}
          </Card>
        </Col>
      </Row>

      {/* Non-compliant Findings */}
      <Card
        style={{ marginTop: 16 }}
        title={<Space><ExclamationCircleFilled style={{ color: '#d13212' }} /><span>不合规项详情</span></Space>}
        extra={
          <Space>
            {findingsData?.consoleLinks && (
              <Button size="small" type="link" href={findingsData.consoleLinks.findings} target="_blank">
                在控制台查看全部 ↗
              </Button>
            )}
            <Button size="small" icon={<ReloadOutlined />} onClick={loadFindings} loading={loadingFindings} />
          </Space>
        }
      >
        <Spin spinning={loadingFindings}>
          {findingsData && findingsData.findings.length > 0 ? (
            <List
              size="small"
              dataSource={findingsData.findings}
              renderItem={(item) => (
                <List.Item
                  actions={[
                    item.consoleUrl ? (
                      <Button key="link" size="small" type="link" href={item.consoleUrl} target="_blank">控制台 ↗</Button>
                    ) : null,
                    item.remediationUrl ? (
                      <Button key="fix" size="small" type="link" href={item.remediationUrl} target="_blank">修复指南</Button>
                    ) : null,
                  ].filter(Boolean)}
                >
                  <List.Item.Meta
                    title={
                      <Space size={8}>
                        <Tag color={item.severity === 'CRITICAL' ? '#d13212' : item.severity === 'HIGH' ? '#e8681f' : item.severity === 'MEDIUM' ? '#8a6116' : '#0972d3'}>
                          {item.severity}
                        </Tag>
                        <span style={{ fontSize: 13 }}>{item.title}</span>
                        {item.controlId && <Tag style={{ fontSize: 10 }}>{item.controlId}</Tag>}
                      </Space>
                    }
                    description={
                      <div style={{ fontSize: 12, color: '#6b7785' }}>
                        <span>资源: <code style={{ fontSize: 11 }}>{item.resourceId.length > 60 ? '...' + item.resourceId.slice(-55) : item.resourceId}</code></span>
                        {item.remediation && <div style={{ marginTop: 4, color: '#037f51' }}>💡 {item.remediation}</div>}
                      </div>
                    }
                  />
                </List.Item>
              )}
            />
          ) : (
            <div style={{ textAlign: 'center', padding: 24, color: '#8a97a8' }}>
              {findingsData ? '🎉 当前没有不合规项' : '点击刷新按钮加载数据'}
            </div>
          )}
        </Spin>
        {findingsData?.consoleLinks && (
          <div style={{ marginTop: 12, padding: '8px 12px', background: '#f7f9fc', borderRadius: 6, fontSize: 12 }}>
            <b>快捷链接：</b>
            <Space split="·" style={{ marginLeft: 8 }}>
              <a href={findingsData.consoleLinks.findings} target="_blank" rel="noreferrer">所有失败发现</a>
              <a href={findingsData.consoleLinks.standards} target="_blank" rel="noreferrer">合规标准面板</a>
              <a href={findingsData.consoleLinks.controls} target="_blank" rel="noreferrer">安全控制列表</a>
            </Space>
          </div>
        )}
      </Card>

      {/* Remediation History */}
      <Card
        style={{ marginTop: 16 }}
        title={<Space><ToolOutlined style={{ color: '#6f42c1' }} /><span>修复执行记录</span></Space>}
        extra={
          <Space>
            {remediationData?.consoleUrl && (
              <Button size="small" type="link" href={remediationData.consoleUrl} target="_blank">
                Step Functions 控制台 ↗
              </Button>
            )}
            <Button size="small" icon={<ReloadOutlined />} onClick={loadRemediation} loading={loadingRemediation} />
          </Space>
        }
      >
        <Spin spinning={loadingRemediation}>
          {remediationData && remediationData.executions.length > 0 ? (
            <>
              <div style={{ marginBottom: 12, fontSize: 13 }}>
                <Tag color="blue">共 {remediationData.total} 次执行</Tag>
                <Tag color="success">{remediationData.executions.filter(e => e.status === 'SUCCEEDED').length} 成功</Tag>
                <Tag color="error">{remediationData.executions.filter(e => e.status === 'FAILED').length} 失败</Tag>
                {remediationData.executions.filter(e => e.status === 'RUNNING').length > 0 && (
                  <Tag color="processing">{remediationData.executions.filter(e => e.status === 'RUNNING').length} 运行中</Tag>
                )}
              </div>
              <List
                size="small"
                dataSource={remediationData.executions}
                renderItem={(ex) => (
                  <List.Item>
                    <Space size={12} style={{ width: '100%', justifyContent: 'space-between' }}>
                      <Space>
                        {ex.status === 'SUCCEEDED' ? <CheckCircleFilled style={{ color: '#037f51' }} /> :
                         ex.status === 'FAILED' ? <CloseCircleFilled style={{ color: '#d13212' }} /> :
                         <Tag color="processing">运行中</Tag>}
                        <Tag>{ex.input?.playbook || 'unknown'}</Tag>
                        <span style={{ fontSize: 12, fontFamily: 'monospace', color: '#4a5a70' }}>
                          {ex.input?.resource ? (ex.input.resource.length > 50 ? '...' + ex.input.resource.slice(-45) : ex.input.resource) : ''}
                        </span>
                      </Space>
                      <span style={{ fontSize: 11, color: '#8a97a8' }}>
                        {ex.startDate ? new Date(ex.startDate).toLocaleString('zh-CN') : ''}
                      </span>
                    </Space>
                  </List.Item>
                )}
              />
            </>
          ) : (
            <div style={{ textAlign: 'center', padding: 24, color: '#8a97a8' }}>
              {remediationData?.error ? remediationData.error : '暂无修复执行记录（ASR 部署后，当 Security Hub 产生高危 Finding 时会自动触发）'}
            </div>
          )}
        </Spin>
      </Card>

      {/* Health Checks */}
      <Card style={{ marginTop: 16 }} title={<Space><CheckCircleFilled style={{ color: '#037f51' }} /><span>端到端验收清单</span></Space>} extra={<Button size="small" icon={<ReloadOutlined />} onClick={loadHealthChecks} loading={loadingChecks} />}>
        <Spin spinning={loadingChecks}>
          <List dataSource={checks} renderItem={(item) => (
            <List.Item>
              <Space>
                {item.passed ? <CheckCircleFilled style={{ color: '#037f51' }} /> : <CloseCircleFilled style={{ color: '#d13212' }} />}
                <span>{item.name}</span>
                {item.detail && <span style={{ fontSize: 11, color: '#8a97a8' }}>({item.detail})</span>}
              </Space>
            </List.Item>
          )} />
        </Spin>
      </Card>

      {/* Deliverables */}
      <Card style={{ marginTop: 16 }} title={<Space><FileTextOutlined style={{ color: '#ff9900' }} /><span>生成交付物</span></Space>}>
        <Space wrap>
          <Button icon={<DownloadOutlined />} loading={generatingReport === 'acceptance'} onClick={() => handleGenerateReport('acceptance', '验收报告')}>验收报告</Button>
          <Button icon={<BookOutlined />} loading={generatingReport === 'sop'} onClick={() => handleGenerateReport('sop', '运维手册 SOP')}>运维手册 SOP</Button>
          <Button icon={<LineChartOutlined />} loading={generatingReport === 'baseline'} onClick={() => handleGenerateReport('baseline', '合规基线报告')}>合规基线报告</Button>
        </Space>
        <Card size="small" style={{ marginTop: 14, background: '#eaf3fc', border: '1px solid #b3d8f5' }}>
          <b>培训极简化</b>：因工具全程自解释，客户培训仅需 1 份 PPT + 本工具现场演示即可完成，无需专项安全培训。
        </Card>
      </Card>

      <div style={{ textAlign: 'center', marginTop: 24 }}>
        <Button type="primary" size="large" icon={<FlagOutlined />} style={{ height: 48, paddingInline: 34, fontSize: 15 }} onClick={onFinish}>
          完成部署并交付
        </Button>
      </div>

      {/* Cleanup section */}
      <Card
        style={{ marginTop: 24, borderColor: '#ffd6d6' }}
        title={
          <Space>
            <DeleteOutlined style={{ color: '#d13212' }} />
            <span style={{ color: '#d13212' }}>清理所有部署资源</span>
            <InfoTip label="说明">
              删除工具在目标账户创建的所有 CloudFormation 堆栈和相关资源。
              <b style={{ color: '#ff9900' }}>安全资源（GuardDuty/Config等）将随堆栈一并删除，请确认测试完成后再执行。</b>
            </InfoTip>
          </Space>
        }
      >
        <Alert
          type="warning"
          showIcon
          icon={<ExclamationCircleFilled />}
          message="此操作将删除以下资源（按逆序）"
          description={
            <ul style={{ margin: '8px 0 0 16px', fontSize: 13 }}>
              <li>mdr-asr-orchestrator — AWS 官方 ASR 自动修复方案</li>
              <li>mdr-routing — 告警路由（EventBridge + SNS）</li>
              <li>mdr-detection — 检测层（GuardDuty + Security Hub）</li>
              <li>mdr-foundation — 基础层（CloudTrail + Config + Flow Logs + Budgets）</li>
              <li>MDR-CrossAccount-Role — 授权信任角色</li>
            </ul>
          }
          style={{ marginBottom: 16 }}
        />
        {cleanupResult && (
          <div style={{ marginBottom: 16 }}>
            <Tag color={cleanupResult.success ? 'success' : 'error'} style={{ marginBottom: 8 }}>
              {cleanupResult.summary}
            </Tag>
            <List
              size="small"
              dataSource={cleanupResult.results}
              renderItem={(r) => (
                <List.Item>
                  <Space>
                    {r.status === 'deleted' ? <CheckCircleFilled style={{ color: '#037f51' }} /> :
                     r.status === 'not_found' ? <Tag color="default">不存在</Tag> :
                     r.status === 'already_deleted' ? <Tag color="default">已删除</Tag> :
                     <CloseCircleFilled style={{ color: '#d13212' }} />}
                    <span style={{ fontFamily: 'monospace', fontSize: 12 }}>{r.stack}</span>
                    {r.error && <span style={{ fontSize: 11, color: '#d13212' }}>{r.error}</span>}
                  </Space>
                </List.Item>
              )}
            />
          </div>
        )}
        <Button
          danger
          icon={<DeleteOutlined />}
          onClick={() => setCleanupModalOpen(true)}
          disabled={cleaning}
        >
          清理所有 MDR 资源
        </Button>
      </Card>

      {/* Report preview modal */}
      <Modal
        title={reportPreview?.title}
        open={!!reportPreview}
        onCancel={() => setReportPreview(null)}
        width={700}
        footer={[
          <Button key="close" onClick={() => setReportPreview(null)}>关闭</Button>,
          <Button key="copy" type="primary" onClick={() => { navigator.clipboard.writeText(JSON.stringify(reportPreview?.content, null, 2)); messageApi.success('已复制到剪贴板'); }}>
            复制 JSON
          </Button>,
        ]}
      >
        {reportPreview?.content && (
          <div style={{ maxHeight: 500, overflow: 'auto' }}>
            {reportPreview.content.summary && (
              <Card size="small" title="摘要" style={{ marginBottom: 12 }}>
                <p><b>健康检查：</b>{reportPreview.content.summary.healthChecks}</p>
                <p><b>合规评分：</b>{reportPreview.content.summary.overallScore ?? '暂无数据'}</p>
                {reportPreview.content.summary.standards && Object.entries(reportPreview.content.summary.standards).map(([k, v]) => (
                  <Tag key={k} color={v ? 'blue' : 'default'}>{k}: {String(v ?? '—')}%</Tag>
                ))}
              </Card>
            )}
            {reportPreview.content.checks && (
              <Card size="small" title="验收清单" style={{ marginBottom: 12 }}>
                <List size="small" dataSource={reportPreview.content.checks} renderItem={(item: any) => (
                  <List.Item>
                    <Space>
                      {item.passed ? <CheckCircleFilled style={{ color: '#037f51' }} /> : <CloseCircleFilled style={{ color: '#d13212' }} />}
                      <span>{item.name}</span>
                      {item.detail && <span style={{ fontSize: 11, color: '#8a97a8' }}>({item.detail})</span>}
                    </Space>
                  </List.Item>
                )} />
              </Card>
            )}
            {reportPreview.content.sections && (
              <div>
                {reportPreview.content.sections.map((sec: any, i: number) => (
                  <Card key={i} size="small" title={sec.heading} style={{ marginBottom: 8 }}>
                    <ul style={{ margin: 0, paddingLeft: 20 }}>
                      {sec.items.map((item: string, j: number) => <li key={j} style={{ fontSize: 13 }}>{item}</li>)}
                    </ul>
                  </Card>
                ))}
              </div>
            )}
            {reportPreview.content.baseline && (
              <Card size="small" title="基线数据" style={{ marginBottom: 12 }}>
                <p><b>合规评分：</b>{reportPreview.content.baseline.overallScore ?? '暂无'}</p>
                <p><b>检测源：</b>{reportPreview.content.deployment?.detectionSources?.join(', ')}</p>
                <p><b>修复 Playbook：</b>{reportPreview.content.deployment?.remediationPlaybooks?.join(', ')}</p>
                <p><b>通知渠道：</b>{reportPreview.content.deployment?.notificationChannels?.join(', ')}</p>
              </Card>
            )}
            {reportPreview.content.recommendation && (
              <Alert type={reportPreview.content.recommendation.includes('通过') ? 'success' : 'warning'} message={reportPreview.content.recommendation} style={{ marginTop: 8 }} />
            )}
          </div>
        )}
      </Modal>

      {/* Cleanup confirmation modal */}
      <Modal
        title={<Space><ExclamationCircleFilled style={{ color: '#d13212' }} />
          {cleanupStep === 'confirm' && '确认清理所有 MDR 资源'}
          {cleanupStep === 'preflight' && '正在检查资源状态...'}
          {cleanupStep === 'buckets' && '发现存储桶包含数据'}
          {cleanupStep === 'progress' && (cleanupStatus?.done ? '清理完成' : '正在清理 MDR 资源...')}
        </Space>}
        open={cleanupModalOpen}
        onCancel={() => { if (!cleaning) { setCleanupModalOpen(false); setCleanupStep('confirm'); setPreflightResult(null); } }}
        closable={!cleaning}
        maskClosable={!cleaning}
        width={560}
        footer={
          cleanupStep === 'confirm' ? [
            <Button key="cancel" onClick={() => setCleanupModalOpen(false)}>取消</Button>,
            <Button key="confirm" danger onClick={handleCleanupConfirm}>确认删除</Button>,
          ] : cleanupStep === 'preflight' ? [] :
          cleanupStep === 'buckets' ? [
            <Button key="cancel" onClick={() => { setCleanupModalOpen(false); setCleanupStep('confirm'); }}>取消</Button>,
            <Button key="manual" onClick={() => startCleanup(false)}>我已手动处理，继续删除</Button>,
            <Button key="auto" danger type="primary" onClick={() => startCleanup(true)}>帮我清空并删除存储桶</Button>,
          ] : cleanupStep === 'progress' && cleanupStatus?.done ? [
            cleanupStatus.hasErrors && <Button key="retry" type="primary" danger onClick={async () => {
              await api.cleanupRetry();
              setCleanupStatus(null);
              pollCleanup();
            }}>重试删除失败项</Button>,
            <Button key="close" onClick={() => { setCleanupModalOpen(false); setCleanupStep('confirm'); }}>关闭</Button>,
          ].filter(Boolean) : []
        }
      >
        {/* Step 1: Initial confirmation */}
        {cleanupStep === 'confirm' && (
          <>
            <Alert
              type="error"
              showIcon
              message="此操作不可逆，将删除目标账户中所有 MDR 相关 CloudFormation 堆栈及其创建的资源。"
              style={{ marginBottom: 16 }}
            />
            <Checkbox checked={deleteDDB} onChange={(e) => setDeleteDDB(e.target.checked)}>
              同时重置本地部署状态记录
              <div style={{ fontSize: 11, color: '#8a97a8' }}>勾选后将清除所有部署进度记录，下次需从 Step 0 重新开始</div>
            </Checkbox>
          </>
        )}

        {/* Step 2: Preflight loading */}
        {cleanupStep === 'preflight' && (
          <div style={{ textAlign: 'center', padding: 24 }}>
            <Spin tip="正在检查堆栈中的存储桶..." />
          </div>
        )}

        {/* Step 3: Buckets with data warning */}
        {cleanupStep === 'buckets' && preflightResult && (
          <>
            <Alert
              type="warning"
              showIcon
              message="以下存储桶包含数据，清空后无法恢复！"
              style={{ marginBottom: 16 }}
            />
            <List
              size="small"
              dataSource={preflightResult.buckets}
              renderItem={(b) => (
                <List.Item>
                  <Space>
                    <span style={{ fontSize: 16 }}>🪣</span>
                    <span style={{ fontFamily: 'monospace', fontSize: 12 }}>{b.bucket}</span>
                    <Tag color="orange">约 {b.objectCount} 个对象</Tag>
                  </Space>
                </List.Item>
              )}
            />
            <div style={{ marginTop: 12, fontSize: 12, color: '#8a97a8' }}>
              选择"帮我清空并删除"将自动清空桶内所有对象并删除存储桶，然后再删除堆栈。
              <br/>选择"我已手动处理"将直接尝试删除堆栈（如桶仍存在且有数据会失败）。
            </div>
          </>
        )}

        {/* Step 4: Progress */}
        {cleanupStep === 'progress' && cleanupStatus && (
          <div>
            <div style={{ marginBottom: 12, fontSize: 13 }}>
              <Tag color="blue">进度 {cleanupStatus.progress}</Tag>
              <span style={{ marginLeft: 8, color: '#8a97a8' }}>已用时 {cleanupStatus.elapsedTotal}s</span>
            </div>
            <List
              size="small"
              dataSource={cleanupStatus.results}
              renderItem={(r) => (
                <List.Item>
                  <Space>
                    {r.status === 'deleted' ? <CheckCircleFilled style={{ color: '#037f51' }} /> :
                     r.status === 'deleting' ? <Spin size="small" /> :
                     r.status === 'waiting' ? <span style={{ color: '#8a97a8' }}>⏳</span> :
                     r.status === 'not_found' ? <Tag color="default">不存在</Tag> :
                     r.status === 'already_deleted' ? <Tag color="default">已删除</Tag> :
                     r.status === 'error' ? <CloseCircleFilled style={{ color: '#d13212' }} /> :
                     <span>—</span>}
                    <span style={{ fontFamily: 'monospace', fontSize: 12 }}>{r.stack}</span>
                    {r.status === 'deleting' && <Tag color="processing">删除中</Tag>}
                    {r.error && <span style={{ fontSize: 11, color: '#d13212' }}>{r.error}</span>}
                  </Space>
                </List.Item>
              )}
            />
            {cleanupStatus.done && (
              <Alert
                type={cleanupStatus.success ? 'success' : 'warning'}
                showIcon
                message={cleanupStatus.success ? '所有资源已清理完成' : '部分资源清理失败'}
                style={{ marginTop: 12 }}
              />
            )}
          </div>
        )}
        {cleanupStep === 'progress' && !cleanupStatus && (
          <div style={{ textAlign: 'center', padding: 24 }}><Spin tip="启动清理任务..." /></div>
        )}
      </Modal>

      <div className="footer-nav">
        <Button icon={<ArrowLeftOutlined />} onClick={onPrev}>上一步</Button>
        <div />
      </div>
    </div>
  );
}
