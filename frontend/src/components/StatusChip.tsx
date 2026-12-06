import { Tag } from 'antd';
import {
  CheckCircleFilled,
  ClockCircleOutlined,
  LoadingOutlined,
  ExclamationCircleFilled,
} from '@ant-design/icons';

export type DeployStatus = 'pending' | 'running' | 'done' | 'manual' | 'failed';

const STATUS_CONFIG: Record<
  DeployStatus,
  { color: string; icon: React.ReactNode; label: string }
> = {
  pending: { color: 'default', icon: <ClockCircleOutlined />, label: '待部署' },
  running: { color: 'processing', icon: <LoadingOutlined />, label: '部署中' },
  done: { color: 'success', icon: <CheckCircleFilled />, label: '已完成' },
  manual: { color: 'warning', icon: <ExclamationCircleFilled />, label: '需手动' },
  failed: { color: 'error', icon: <ExclamationCircleFilled />, label: '失败' },
};

interface StatusChipProps {
  status: DeployStatus;
}

export default function StatusChip({ status }: StatusChipProps) {
  const cfg = STATUS_CONFIG[status] || STATUS_CONFIG.pending;
  return (
    <Tag color={cfg.color} icon={cfg.icon}>
      {cfg.label}
    </Tag>
  );
}
