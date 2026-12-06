/** Types for the Agent mode (design §12, §13). */

export type RiskLevel = 'READ' | 'CHANGE' | 'DESTRUCTIVE';
export type FindingStatus = 'ok' | 'gap' | 'unknown';

export interface AgentFinding {
  item: string;
  status: FindingStatus;
  evidence: string[];
}

export interface PlanStep {
  step: string;
  tool: string;
  args: Record<string, unknown>;
  risk: RiskLevel;
  requiresApproval: boolean;
}

export interface AgentResult {
  summary: string;
  findings?: AgentFinding[];
  plan?: PlanStep[];
}

export interface AgentResponse {
  requestId: string;
  sessionId: string;
  message: string;
  result: AgentResult;
}

export type ApprovalStage = 'PRIMARY' | 'CONFIRM';
export type ApprovalStatus = 'PENDING' | 'APPROVED' | 'USED' | 'EXPIRED' | 'REJECTED';

export interface Approval {
  approvalId: string;
  toolName: string;
  deploymentId: string;
  riskLevel: RiskLevel;
  stage: ApprovalStage;
  status: ApprovalStatus;
  argumentsHash: string;
  expiresAt: number | string;
  approvedBy?: string;
}

export interface TimelineEvent {
  id: string;
  kind: 'user' | 'agent' | 'approval' | 'error';
  text: string;
  at: number;
}
