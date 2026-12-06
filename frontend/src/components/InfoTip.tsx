import { Tooltip } from 'antd';
import { InfoCircleOutlined } from '@ant-design/icons';

interface InfoTipProps {
  label: string;
  children: React.ReactNode;
}

/** Self-explanatory tooltip icon (ⓘ) matching PRD G-4 requirement. */
export default function InfoTip({ label, children }: InfoTipProps) {
  return (
    <Tooltip
      title={
        <div>
          <div style={{ fontSize: 10, color: '#5edba0', textTransform: 'uppercase', letterSpacing: '0.06em', fontWeight: 700, marginBottom: 4 }}>
            {label}
          </div>
          <div style={{ fontSize: 12.5, lineHeight: 1.6 }}>{children}</div>
        </div>
      }
      color="#232f3e"
      overlayStyle={{ maxWidth: 320 }}
    >
      <InfoCircleOutlined
        style={{
          fontSize: 14,
          color: '#8a97a8',
          cursor: 'help',
          marginLeft: 4,
          verticalAlign: 'middle',
        }}
      />
    </Tooltip>
  );
}
