import { useState, useCallback, useEffect } from 'react';
import { Progress, Segmented, Tag, message } from 'antd';
import {
  SafetyCertificateOutlined,
  LockOutlined,
  HomeOutlined,
  CheckOutlined,
} from '@ant-design/icons';
import WelcomePage from './pages/WelcomePage';
import AuthPage from './pages/AuthPage';
import Phase1Page from './pages/Phase1Page';
import Phase2Page from './pages/Phase2Page';
import Phase3Page from './pages/Phase3Page';
import Phase4Page from './pages/Phase4Page';
import Phase5Page from './pages/Phase5Page';
import { useDeployment } from './services/useDeployment';
import AgentChat from './agent/AgentChat';
import { resolveResumePhase } from './agent/resumePhase';
import { statusAllFor } from './agent/agentApi';

interface StepDef {
  id: string;
  title: string;
  desc: string;
}

const STEPS: StepDef[] = [
  { id: 'welcome', title: '工具介绍', desc: '开始' },
  { id: 'auth', title: '账户授权', desc: 'Step 0' },
  { id: 'p1', title: '前提准备', desc: 'Phase 1 · 0.5天' },
  { id: 'p2', title: '检测启用', desc: 'Phase 2 · 0.5天' },
  { id: 'p3', title: '通知路由', desc: 'Phase 3 · 1天' },
  { id: 'p4', title: '自动修复', desc: 'Phase 4 · 2天' },
  { id: 'p5', title: '验收交接', desc: 'Phase 5 · 1天' },
];

export default function App() {
  const [current, setCurrent] = useState(0);
  const deployment = useDeployment();
  const { state: deployState } = deployment;
  const [done, setDone] = useState<Record<string, boolean>>({});
  const [recovering, setRecovering] = useState(true);
  const [mode, setMode] = useState<'wizard' | 'agent'>('wizard');
  const [switching, setSwitching] = useState(false);

  // Phase states persisted in localStorage (survives page switch + refresh)
  const [phaseStates, setPhaseStates] = useState<Record<string, any>>(() => {
    try {
      const saved = localStorage.getItem('mdr_phase_states');
      return saved ? JSON.parse(saved) : {};
    } catch { return {}; }
  });
  const updatePhaseState = useCallback((phase: string, state: any) => {
    setPhaseStates((prev) => {
      const next = { ...prev, [phase]: state };
      localStorage.setItem('mdr_phase_states', JSON.stringify(next));
      return next;
    });
  }, []);

  const [messageApi, contextHolder] = message.useMessage();

  // On mount: recover deployment progress from backend
  useEffect(() => {
    const timeout = setTimeout(() => setRecovering(false), 5000); // fallback timeout
    deployment.recover().then((result) => {
      if (result && result.connected) {
        const newDone: Record<string, boolean> = { welcome: true, auth: true };
        const phaseOrder = ['p1', 'p2', 'p3', 'p4', 'p5'];
        let lastDoneIndex = 1; // auth = index 1
        for (const p of phaseOrder) {
          if (result.phases[p] === 'done') {
            newDone[p] = true;
            lastDoneIndex = STEPS.findIndex((s) => s.id === p);
          }
        }
        setDone(newDone);
        // Jump to the next incomplete step (or last done step if all done)
        const nextStep = Math.min(lastDoneIndex + 1, STEPS.length - 1);
        setCurrent(nextStep);
      }
    }).catch(() => {}).finally(() => {
      clearTimeout(timeout);
      setRecovering(false);
    });
  }, []);

  // Show errors via message
  useEffect(() => {
    if (deployment.error) {
      messageApi.error(deployment.error);
      deployment.clearError();
    }
  }, [deployment.error]);

  // Switch to the wizard: read Repository state (GET /status/all) and resume at resolveResumePhase().
  // Local cache and agent chat content are not used.
  const switchToWizard = useCallback(async () => {
    const deploymentId = deployState.deploymentId;
    if (deploymentId) {
      setSwitching(true);
      try {
        const { phases } = await statusAllFor(deploymentId);
        const target = resolveResumePhase(phases || {});
        const newDone: Record<string, boolean> = { welcome: true, auth: true };
        for (const [k, v] of Object.entries(phases || {})) if (v === 'done') newDone[k] = true;
        setDone(newDone);
        await deployment.recover();
        setCurrent(STEPS.findIndex((st) => st.id === target));
      } catch (e) {
        messageApi.error(e instanceof Error ? e.message : '读取部署状态失败');
        setSwitching(false);
        return;
      }
      setSwitching(false);
    }
    setMode('wizard');
  }, [deployState.deploymentId, deployment, messageApi]);

  const markDone = useCallback((id: string) => {
    setDone((prev) => ({ ...prev, [id]: true }));
  }, []);

  const goNext = useCallback(() => {
    const stepId = STEPS[current].id;
    markDone(stepId);
    if (current < STEPS.length - 1) setCurrent(current + 1);
  }, [current, markDone]);

  const goPrev = useCallback(() => {
    if (current > 0) setCurrent(current - 1);
  }, [current]);

  const goTo = useCallback(
    (i: number) => {
      if (i > 1 && !deployState.connected) return;
      setCurrent(i);
    },
    [deployState.connected],
  );

  const handleConnected = useCallback(() => {
    markDone('auth');
  }, [markDone]);

  const handleFinish = useCallback(() => {
    markDone('p5');
  }, [markDone]);

  // Progress calculation
  const totalPhases = STEPS.length - 1; // exclude welcome
  const doneCount = STEPS.filter((s) => s.id !== 'welcome' && done[s.id]).length;
  const pct = Math.round((doneCount / totalPhases) * 100);

  const stepDotContent = (s: StepDef, i: number) => {
    if (done[s.id]) return <CheckOutlined style={{ fontSize: 12 }} />;
    if (s.id === 'welcome') return <HomeOutlined style={{ fontSize: 12 }} />;
    if (s.desc.startsWith('Step')) return '0';
    const match = s.desc.match(/Phase (\d)/);
    return match ? match[1] : i.toString();
  };

  const handleReset = useCallback(() => {
    setDone({});
    setPhaseStates({});
    localStorage.removeItem('mdr_phase_states');
    setCurrent(0);
  }, []);

  const renderPage = () => {
    switch (STEPS[current].id) {
      case 'welcome':
        return <WelcomePage onNext={goNext} />;
      case 'auth':
        return <AuthPage onNext={goNext} onPrev={goPrev} onConnected={handleConnected} deployment={deployment} />;
      case 'p1':
        return <Phase1Page onNext={goNext} onPrev={goPrev} deployment={deployment} savedState={phaseStates.p1} onSaveState={(s) => updatePhaseState('p1', s)} />;
      case 'p2':
        return <Phase2Page onNext={goNext} onPrev={goPrev} deployment={deployment} savedState={phaseStates.p2} onSaveState={(s) => updatePhaseState('p2', s)} />;
      case 'p3':
        return <Phase3Page onNext={goNext} onPrev={goPrev} deployment={deployment} savedState={phaseStates.p3} onSaveState={(s) => updatePhaseState('p3', s)} />;
      case 'p4':
        return <Phase4Page onNext={goNext} onPrev={goPrev} deployment={deployment} savedState={phaseStates.p4} onSaveState={(s) => updatePhaseState('p4', s)} />;
      case 'p5':
        return <Phase5Page onPrev={goPrev} onFinish={handleFinish} onReset={handleReset} deployment={deployment} />;
      default:
        return null;
    }
  };

  if (recovering) {
    return (
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100vh', color: '#6b7a90' }}>
        正在恢复部署进度...
      </div>
    );
  }

  return (
    <div className="app-layout">
      {contextHolder}
      {/* Sidebar */}
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-logo">
            <span className="brand-badge">
              <SafetyCertificateOutlined />
            </span>
            MDR 部署工具
          </div>
          <div className="brand-sub">
            Managed Detection & Response
            <br />
            for SMBs · Norvex
          </div>
          <div className="deploy-tag">
            <LockOutlined /> 客户账户内自部署
          </div>
        </div>

        <div style={{ padding: '0 16px 12px' }}>
          <Segmented
            block
            value={mode}
            options={[
              { label: '向导', value: 'wizard' },
              { label: 'Agent', value: 'agent' },
            ]}
            onChange={(v) => {
              if (v === 'agent') setMode('agent');
              else void switchToWizard();
            }}
            disabled={switching}
          />
        </div>

        <ul className="step-list">
          {STEPS.map((s, i) => (
            <li
              key={s.id}
              className={`step-item${i === current ? ' active' : ''}${done[s.id] ? ' done' : ''}`}
              onClick={() => goTo(i)}
            >
              <span className="step-dot">{stepDotContent(s, i)}</span>
              <span className="step-text">
                <span className="title">{s.title}</span>
                <span className="desc">{s.desc}</span>
              </span>
            </li>
          ))}
        </ul>
      </aside>

      {/* Main */}
      <main className="main-area">
        <div className="topbar">
          <div style={{ flex: 1, maxWidth: 420 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: '#4a5a70', marginBottom: 6 }}>
              <span>{pct === 100 ? '✅ 全部完成 — 可交付' : `已完成 ${doneCount}/${totalPhases} 阶段`}</span>
              <span>{pct}%</span>
            </div>
            <Progress percent={pct} showInfo={false} strokeColor="#0972d3" size="small" />
          </div>

          <Tag
            color={deployState.connected ? 'success' : 'default'}
            style={{ fontFamily: 'monospace', fontSize: 12, padding: '4px 12px' }}
          >
            <span
              style={{
                width: 8,
                height: 8,
                borderRadius: '50%',
                background: deployState.connected ? '#037f51' : '#8a97a8',
                display: 'inline-block',
                marginRight: 8,
                boxShadow: deployState.connected ? '0 0 6px #037f51' : 'none',
              }}
            />
            {deployState.connected
              ? `已连接 · ${deployState.accountId} (${deployState.region})`
              : '未连接目标账户'}
          </Tag>
        </div>

        <div className="content-area">
          {/* Agent chat stays mounted so the session survives mode switches */}
          <div style={{ display: mode === 'agent' ? 'block' : 'none' }}>
            <AgentChat onSwitchToWizard={() => void switchToWizard()} switching={switching} />
          </div>
          {mode === 'wizard' && renderPage()}
        </div>
      </main>
    </div>
  );
}
