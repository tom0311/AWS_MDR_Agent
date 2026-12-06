import { useCallback, useRef, useState } from 'react';
import { Alert, Button, Card, Form, Input, Space, Typography } from 'antd';
import { SwapOutlined } from '@ant-design/icons';
import { agentConfigured, describeAgentError, invokeAgent, newSessionId } from './agentApi';
import { cognitoConfigured, login, logout } from './cognito';
import { getAccessToken } from './tokenStore';
import PlanCard from './PlanCard';
import ApprovalCard, { type ApprovedIds } from './ApprovalCard';
import ExecutionTimeline from './ExecutionTimeline';
import type { AgentResult, PlanStep, TimelineEvent } from './types';

interface Turn {
  id: string;
  prompt: string;
  message?: string;
  result?: AgentResult;
  error?: string;
}

interface Props {
  onSwitchToWizard: () => void;
  switching?: boolean;
}

const MAX_PROMPT = 4000;

export default function AgentChat({ onSwitchToWizard, switching }: Props) {
  const sessionIdRef = useRef<string>(newSessionId());
  const [signedIn, setSignedIn] = useState(() => Boolean(getAccessToken()));
  const [loginError, setLoginError] = useState('');
  const [turns, setTurns] = useState<Turn[]>([]);
  const [events, setEvents] = useState<TimelineEvent[]>([]);
  const [prompt, setPrompt] = useState('');
  const [busy, setBusy] = useState(false);
  const [approving, setApproving] = useState<{ step: PlanStep; key: number } | null>(null);

  const addEvent = useCallback((kind: TimelineEvent['kind'], text: string) => {
    setEvents((prev) => [...prev, { id: crypto.randomUUID(), kind, text, at: Date.now() }]);
  }, []);

  const send = useCallback(
    async (text: string) => {
      const p = text.trim();
      if (!p || p.length > MAX_PROMPT) return;
      const id = crypto.randomUUID();
      setBusy(true);
      addEvent('user', p);
      try {
        const res = await invokeAgent(sessionIdRef.current, p);
        setTurns((t) => [...t, { id, prompt: p, message: res.message, result: res.result }]);
        addEvent('agent', res.message);
      } catch (e) {
        const msg = describeAgentError(e);
        setTurns((t) => [...t, { id, prompt: p, error: msg }]);
        addEvent('error', msg);
      } finally {
        setBusy(false);
      }
    },
    [addEvent],
  );

  const handleSend = () => {
    const p = prompt;
    setPrompt('');
    void send(p);
  };

  const handleApproved = (step: PlanStep, ids: ApprovedIds) => {
    setApproving(null);
    const confirmPart = ids.confirmApprovalId ? `，confirmApprovalId=${ids.confirmApprovalId}` : '';
    void send(`已批准 approvalId=${ids.approvalId}${confirmPart}，请执行 ${step.tool}`);
  };

  const handleLogin = async (v: { username: string; password: string }) => {
    setLoginError('');
    try {
      await login(v.username, v.password);
      setSignedIn(true);
    } catch (e) {
      setLoginError(e instanceof Error ? e.message : '登录失败');
    }
  };

  if (!agentConfigured()) {
    return <Alert type="warning" showIcon message="未配置 VITE_AGENT_RUNTIME_URL，Agent 模式不可用" />;
  }

  if (!signedIn) {
    return (
      <Card title="登录" style={{ maxWidth: 420 }}>
        {!cognitoConfigured() && (
          <Alert type="warning" showIcon message="未配置 VITE_COGNITO_USER_POOL_ID / VITE_COGNITO_CLIENT_ID" style={{ marginBottom: 12 }} />
        )}
        {loginError && <Alert type="error" showIcon message={loginError} style={{ marginBottom: 12 }} />}
        <Form layout="vertical" onFinish={handleLogin} disabled={!cognitoConfigured()}>
          <Form.Item name="username" label="用户名" rules={[{ required: true }]}>
            <Input autoComplete="username" />
          </Form.Item>
          <Form.Item name="password" label="密码" rules={[{ required: true }]}>
            <Input.Password autoComplete="current-password" />
          </Form.Item>
          <Button type="primary" htmlType="submit">
            登录
          </Button>
        </Form>
      </Card>
    );
  }

  return (
    <div style={{ display: 'flex', gap: 16, alignItems: 'flex-start' }}>
      <div style={{ flex: 2, minWidth: 0 }}>
        <Space style={{ marginBottom: 12 }}>
          <Button icon={<SwapOutlined />} loading={switching} onClick={onSwitchToWizard}>
            切换到分步向导
          </Button>
          <Button
            onClick={() => {
              void logout();
              setSignedIn(false);
            }}
          >
            退出登录
          </Button>
        </Space>

        {turns.map((t) => (
          <Card key={t.id} size="small" style={{ marginBottom: 8 }}>
            <Typography.Paragraph style={{ whiteSpace: 'pre-wrap' }} type="secondary">
              {t.prompt}
            </Typography.Paragraph>
            {t.error && <Alert type="error" showIcon message={t.error} />}
            {t.message && <Typography.Paragraph style={{ whiteSpace: 'pre-wrap' }}>{t.message}</Typography.Paragraph>}
            {t.result && (
              <PlanCard
                result={t.result}
                disabled={busy}
                onRequestApproval={(step) => setApproving({ step, key: Date.now() })}
              />
            )}
          </Card>
        ))}

        {approving && (
          <ApprovalCard
            key={approving.key}
            sessionId={sessionIdRef.current}
            step={approving.step}
            onEvent={(text) => addEvent('approval', text)}
            onApproved={(ids) => handleApproved(approving.step, ids)}
            onClose={() => setApproving(null)}
          />
        )}

        <Space.Compact style={{ width: '100%', marginTop: 12 }}>
          <Input.TextArea
            value={prompt}
            maxLength={MAX_PROMPT}
            autoSize={{ minRows: 2, maxRows: 6 }}
            placeholder="向 MDR Agent 提问，例如：检查当前部署缺少什么"
            onChange={(e) => setPrompt(e.target.value)}
            onPressEnter={(e) => {
              if (!e.shiftKey && !busy) {
                e.preventDefault();
                handleSend();
              }
            }}
          />
          <Button type="primary" loading={busy} disabled={!prompt.trim()} onClick={handleSend} style={{ height: 'auto' }}>
            发送
          </Button>
        </Space.Compact>
      </div>

      <Card size="small" title="执行时间线" style={{ flex: 1, minWidth: 260 }}>
        <ExecutionTimeline events={events} />
      </Card>
    </div>
  );
}
