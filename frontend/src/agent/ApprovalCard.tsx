import { useState } from 'react';
import { Alert, Button, Card, Descriptions, Input, Modal, Space, Tag, Typography } from 'antd';
import { approvalsApi, canonicalArgs, parseDeploymentId } from './agentApi';
import type { Approval, PlanStep } from './types';

export interface ApprovedIds {
  approvalId: string;
  confirmApprovalId?: string;
}

interface Props {
  sessionId: string;
  step: PlanStep;
  onEvent: (text: string) => void;
  onApproved: (ids: ApprovedIds) => void;
  onClose: () => void;
}

const errText = (e: unknown) => (e instanceof Error ? e.message : '未知错误');

export default function ApprovalCard({ sessionId, step, onEvent, onApproved, onClose }: Props) {
  const [modal, modalHolder] = Modal.useModal();
  const [primary, setPrimary] = useState<Approval | null>(null);
  const [confirm, setConfirm] = useState<Approval | null>(null);
  const [phrase, setPhrase] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const destructive = step.risk === 'DESTRUCTIVE';
  const current = confirm ?? primary;
  const target = current ? parseDeploymentId(current.deploymentId) : null;
  const expected = current ? `DELETE ${current.deploymentId}` : '';

  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError('');
    try {
      await fn();
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  };

  const create = () =>
    run(async () => {
      const a = await approvalsApi.create({ sessionId, toolName: step.tool, args: step.args, stage: 'PRIMARY' });
      setPrimary(a);
      onEvent(`已创建审批 ${a.approvalId}（${a.toolName}，${a.riskLevel}）`);
    });

  const approvePrimary = () => {
    if (!primary) return;
    modal.confirm({
      title: '确认执行？',
      content: (
        <div>
          <p>
            {destructive ? '请确认将被删除/变更的资源清单（PRIMARY 审批）：' : `工具 ${primary.toolName} 将使用以下参数执行：`}
          </p>
          <pre style={{ whiteSpace: 'pre-wrap', maxHeight: 240, overflow: 'auto' }}>{canonicalArgs(step.args)}</pre>
        </div>
      ),
      okText: '确认',
      cancelText: '取消',
      onOk: () =>
        run(async () => {
          const a = await approvalsApi.approve(primary.approvalId);
          setPrimary(a);
          onEvent(`审批 ${a.approvalId} 已批准`);
          if (destructive) {
            const c = await approvalsApi.create({
              sessionId,
              toolName: step.tool,
              args: step.args,
              stage: 'CONFIRM',
              parentApprovalId: a.approvalId,
            });
            setConfirm(c);
            onEvent(`已创建二次确认审批 ${c.approvalId}`);
          } else {
            onApproved({ approvalId: a.approvalId });
          }
        }),
    });
  };

  const approveConfirm = () =>
    run(async () => {
      if (!primary || !confirm) return;
      const c = await approvalsApi.approve(confirm.approvalId, phrase);
      setConfirm(c);
      onEvent(`二次确认审批 ${c.approvalId} 已批准`);
      onApproved({ approvalId: primary.approvalId, confirmApprovalId: c.approvalId });
    });

  const reject = () =>
    run(async () => {
      const id = confirm?.approvalId ?? primary?.approvalId;
      if (id) {
        await approvalsApi.reject(id);
        onEvent(`审批 ${id} 已拒绝`);
      }
      onClose();
    });

  const done = (confirm ?? primary)?.status === 'APPROVED' && (!destructive || confirm?.status === 'APPROVED');

  return (
    <Card size="small" title="审批" style={{ marginTop: 8 }} extra={<Button size="small" onClick={onClose}>关闭</Button>}>
      {modalHolder}
      <Descriptions size="small" column={1} bordered>
        <Descriptions.Item label="工具">{step.tool}</Descriptions.Item>
        <Descriptions.Item label="风险等级">
          <Tag color={destructive ? 'red' : 'orange'}>{step.risk}</Tag>
        </Descriptions.Item>
        <Descriptions.Item label="参数（规范化）">
          <pre style={{ margin: 0, whiteSpace: 'pre-wrap' }}>{canonicalArgs(step.args)}</pre>
        </Descriptions.Item>
        {current && (
          <>
            <Descriptions.Item label="目标账户">{target?.account ?? current.deploymentId}</Descriptions.Item>
            <Descriptions.Item label="区域">{target?.region ?? '-'}</Descriptions.Item>
            <Descriptions.Item label="审批状态">
              {current.stage} · {current.status}
            </Descriptions.Item>
          </>
        )}
      </Descriptions>

      {error && <Alert type="error" showIcon message={error} style={{ marginTop: 8 }} />}

      <Space direction="vertical" style={{ marginTop: 12, width: '100%' }}>
        {!primary && (
          <Button type="primary" loading={busy} onClick={create}>
            创建审批
          </Button>
        )}
        {primary?.status === 'PENDING' && (
          <Space>
            <Button type="primary" loading={busy} onClick={approvePrimary}>
              批准
            </Button>
            <Button danger loading={busy} onClick={reject}>
              拒绝
            </Button>
          </Space>
        )}
        {confirm?.status === 'PENDING' && (
          <>
            <Typography.Text>
              请输入 <Typography.Text code>{expected}</Typography.Text> 以确认删除：
            </Typography.Text>
            <Input value={phrase} onChange={(e) => setPhrase(e.target.value)} placeholder={expected} />
            <Space>
              <Button type="primary" danger disabled={phrase !== expected} loading={busy} onClick={approveConfirm}>
                确认删除
              </Button>
              <Button loading={busy} onClick={reject}>
                拒绝
              </Button>
            </Space>
          </>
        )}
        {done && <Alert type="success" showIcon message="已批准，正在通知 Agent 执行" />}
      </Space>
    </Card>
  );
}
