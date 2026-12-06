import { Button, Card, Row, Col } from 'antd';
import {
  RobotOutlined,
  DashboardOutlined,
  ThunderboltOutlined,
  DollarOutlined,
  SafetyCertificateOutlined,
  ArrowRightOutlined,
} from '@ant-design/icons';

interface WelcomePageProps {
  onNext: () => void;
}

export default function WelcomePage({ onNext }: WelcomePageProps) {
  const features = [
    {
      icon: <RobotOutlined style={{ fontSize: 22, color: '#0972d3' }} />,
      title: 'ML 自动威胁检测',
      desc: 'GuardDuty 分钟级发现，无需人工巡检',
    },
    {
      icon: <DashboardOutlined style={{ fontSize: 22, color: '#0972d3' }} />,
      title: '合规评分可视化',
      desc: 'Security Hub 持续输出 CIS / FSBP / PCI 评分',
    },
    {
      icon: <ThunderboltOutlined style={{ fontSize: 22, color: '#0972d3' }} />,
      title: '自动化修复',
      desc: 'ASR 预置 Playbook，常见问题自动处置',
    },
    {
      icon: <DollarOutlined style={{ fontSize: 22, color: '#0972d3' }} />,
      title: '按量付费',
      desc: '无固定许可费，成本可预测',
    },
  ];

  return (
    <div style={{ textAlign: 'center', maxWidth: 660, margin: '52px auto' }}>
      <div
        style={{
          width: 82,
          height: 82,
          background: 'linear-gradient(135deg, #0972d3, #3d9be9)',
          borderRadius: 22,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          margin: '0 auto 24px',
          boxShadow: '0 8px 24px rgba(9,114,211,0.3)',
        }}
      >
        <SafetyCertificateOutlined style={{ fontSize: 38, color: '#fff' }} />
      </div>

      <h1 style={{ fontSize: 31, marginBottom: 12 }}>
        SMB 托管检测与响应 · 一键部署
      </h1>
      <p style={{ color: '#4a5a70', fontSize: 15, marginBottom: 8 }}>
        无需安全专家，跟随向导逐步完成。工具运行在
        <b style={{ color: '#037f51' }}>您自己的 AWS 账户内</b>
        ，凭证与数据不出您的环境。
      </p>
      <p style={{ color: '#8a97a8', fontSize: 13 }}>
        预计 1–5 天完成 · 绝大部分步骤一键自动化 · 每个操作旁均可查看说明
      </p>

      <Row gutter={[14, 14]} style={{ marginTop: 32, textAlign: 'left' }}>
        {features.map((f) => (
          <Col span={12} key={f.title}>
            <Card size="small" hoverable>
              <div style={{ display: 'flex', gap: 12 }}>
                {f.icon}
                <div>
                  <div style={{ fontSize: 13.5, fontWeight: 600 }}>{f.title}</div>
                  <div style={{ fontSize: 12, color: '#8a97a8' }}>{f.desc}</div>
                </div>
              </div>
            </Card>
          </Col>
        ))}
      </Row>

      <Button
        type="primary"
        size="large"
        icon={<ArrowRightOutlined />}
        style={{ marginTop: 32, height: 48, paddingInline: 32, fontSize: 15 }}
        onClick={onNext}
      >
        开始部署
      </Button>
    </div>
  );
}
