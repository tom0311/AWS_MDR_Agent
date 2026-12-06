import { Timeline, Typography } from 'antd';
import type { TimelineEvent } from './types';

const COLOR: Record<TimelineEvent['kind'], string> = {
  user: 'blue',
  agent: 'green',
  approval: 'orange',
  error: 'red',
};
const LABEL: Record<TimelineEvent['kind'], string> = {
  user: '用户',
  agent: 'Agent',
  approval: '审批',
  error: '错误',
};

export default function ExecutionTimeline({ events }: { events: TimelineEvent[] }) {
  if (events.length === 0) return <Typography.Text type="secondary">暂无记录</Typography.Text>;
  return (
    <Timeline
      items={events.map((e) => ({
        color: COLOR[e.kind],
        content: (
          <div>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {new Date(e.at).toLocaleTimeString()} · {LABEL[e.kind]}
            </Typography.Text>
            <div style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>{e.text}</div>
          </div>
        ),
      }))}
    />
  );
}
