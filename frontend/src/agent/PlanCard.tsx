import { Button, Card, List, Tag, Typography } from 'antd';
import { canonicalArgs } from './agentApi';
import type { AgentFinding, AgentResult, PlanStep, RiskLevel } from './types';

const RISK_COLOR: Record<RiskLevel, string> = { READ: 'default', CHANGE: 'orange', DESTRUCTIVE: 'red' };
const FINDING_COLOR = { ok: 'success', gap: 'error', unknown: 'default' } as const;

interface Props {
  result: AgentResult;
  onRequestApproval: (step: PlanStep) => void;
  disabled?: boolean;
}

function Finding({ f }: { f: AgentFinding }) {
  return (
    <List.Item>
      <div>
        <Tag color={FINDING_COLOR[f.status]}>{f.status}</Tag>
        {f.item}
        {f.evidence.length > 0 && (
          <div style={{ fontSize: 12, color: '#6b7a90' }}>证据：{f.evidence.join(', ')}</div>
        )}
      </div>
    </List.Item>
  );
}

export default function PlanCard({ result, onRequestApproval, disabled }: Props) {
  const { findings, plan } = result;
  if (!findings?.length && !plan?.length) return null;
  return (
    <Card size="small" style={{ marginTop: 8 }}>
      {findings && findings.length > 0 && (
        <List size="small" header="差距分析" dataSource={findings} renderItem={(f) => <Finding f={f} />} />
      )}
      {plan && plan.length > 0 && (
        <List
          size="small"
          header="计划"
          dataSource={plan}
          renderItem={(s, i) => (
            <List.Item
              actions={
                s.risk !== 'READ' && s.requiresApproval
                  ? [
                      <Button key="a" size="small" type="primary" disabled={disabled} onClick={() => onRequestApproval(s)}>
                        申请审批
                      </Button>,
                    ]
                  : []
              }
            >
              <div style={{ minWidth: 0 }}>
                <div>
                  {i + 1}. {s.step} <Tag color={RISK_COLOR[s.risk]}>{s.risk}</Tag>
                  <Typography.Text code>{s.tool}</Typography.Text>
                </div>
                <pre style={{ margin: 0, fontSize: 12, whiteSpace: 'pre-wrap' }}>{canonicalArgs(s.args)}</pre>
              </div>
            </List.Item>
          )}
        />
      )}
    </Card>
  );
}
