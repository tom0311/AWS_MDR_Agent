/** API configuration and service layer. */

import { getIdToken } from '../agent/tokenStore';

const API_BASE = import.meta.env.VITE_API_URL || '/api';

export async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const token = getIdToken(); // in memory only; set by agent/cognito sign-in
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...options?.headers,
    },
  });

  if (!res.ok) {
    const err = await res.json().catch(() => ({ message: res.statusText }));
    throw new Error(err.message || `HTTP ${res.status}`);
  }

  return res.json();
}

export interface AuthParams {
  accountId: string;
  region: string;
}

export interface AuthResult {
  deploymentId: string;
  externalId: string;
  roleArn: string;
  templateUrl: string;
}

export interface VerifyParams {
  roleArn: string;
  externalId: string;
  deploymentId?: string;
}

export interface VerifyResult {
  connected: boolean;
  roleArn: string;
  expiration?: string;
  error?: string;
}

export interface DeployParams {
  deploymentId: string;
  params?: Record<string, string>;
}

export interface DeployResult {
  executionArn: string;
  phase: string;
  status: string;
}

export interface StatusResult {
  deploymentId: string;
  phase: string;
  status: string;
  accountId: string;
  region: string;
}

export interface ComplianceResult {
  overallScore: number | null;
  standards: Record<string, number | null>;
  severityDistribution?: Record<string, number>;
  message?: string;
  timestamp?: string;
}

export interface HealthCheck {
  name: string;
  passed: boolean;
  detail: string;
}

export interface HealthResult {
  checks: HealthCheck[];
  totalChecks: number;
  passedChecks: number;
  allPassed: boolean;
}

export interface Finding {
  id: string;
  title: string;
  severity: string;
  severityNormalized: number;
  controlId: string;
  standards: string[];
  resourceId: string;
  resourceType: string;
  description: string;
  remediation: string;
  remediationUrl: string;
  consoleUrl: string;
}

export interface FindingsResult {
  findings: Finding[];
  total: number;
  consoleLinks?: {
    findings: string;
    standards: string;
    controls: string;
  };
  region?: string;
}

export interface ReportResult {
  title: string;
  generatedAt: string;
  reportType: string;
  [key: string]: unknown;
}

export interface StatusAllResult {
  deploymentId: string;
  accountId: string;
  region: string;
  externalId: string;
  connected: boolean;
  phases: Record<string, string>;
}

export interface CleanupResult {
  success: boolean;
  results: Array<{ stack: string; status: string; error?: string }>;
  summary: string;
}

export interface CleanupStatusResult {
  inProgress: boolean;
  done: boolean;
  results: Array<{ stack: string; status: string; error?: string }>;
  progress: string;
  elapsedTotal: number;
  success: boolean | null;
  hasErrors: boolean;
}

export interface CleanupPreflightResult {
  hasBucketsWithData: boolean;
  buckets: Array<{ bucket: string; stack: string; objectCount: number | string }>;
}

export interface RemediationExecution {
  name: string;
  status: string;
  startDate: string;
  stopDate: string;
  input: { playbook?: string; resource?: string; account?: string };
  executionArn?: string;
}

export interface RemediationHistoryResult {
  executions: RemediationExecution[];
  total: number;
  stateMachineArn?: string;
  consoleUrl?: string;
  error?: string;
}

export interface VpcCoverage {
  vpcId: string;
  name: string;
  covered: boolean;
}

export interface PrerequisiteCheckResult {
  rootMfa: { checked: boolean; enabled: boolean; detail: string };
  iamAdmin: { checked: boolean; found: boolean; users: string[]; detail: string };
  cloudtrail: { exists: boolean; detail: string };
  config: { exists: boolean; detail: string };
  vpc_flow_logs: { exists: boolean; detail: string; coverage?: { total: number; covered: number; vpcs: VpcCoverage[] } };
  budgets: { exists: boolean; detail: string };
  s3PublicBlock: { enabled: boolean; detail: string };
  ebsEncryption: { enabled: boolean; detail: string };
  passwordPolicy: { ok: boolean; detail: string };
  supportPlan: { ok: boolean; detail: string };
  allReady: boolean;
}

export interface Phase2CheckResult {
  guardduty: { enabled: boolean; frequency: string; detectorId: string; detail: string };
  securityhub: { enabled: boolean; detail: string };
  standards: { FSBP: boolean; CIS: boolean; PCI_DSS: boolean };
  accessAnalyzer: { enabled: boolean; detail: string };
  allReady: boolean;
}

export interface Phase3CheckResult {
  snsTopic: { exists: boolean; arn: string; detail: string };
  subscriptions: { count: number; confirmed: number; detail: string };
  highSeverityRule: { exists: boolean; state: string; detail: string };
  mediumSeverityRule: { exists: boolean; state: string; detail: string };
  guarddutyRule: { exists: boolean; state: string; detail: string };
  allReady: boolean;
}

export const api = {
  auth: (params: AuthParams) =>
    request<AuthResult>('/auth', {
      method: 'POST',
      body: JSON.stringify(params),
    }),

  verify: (params: VerifyParams) =>
    request<VerifyResult>('/verify', {
      method: 'POST',
      body: JSON.stringify(params),
    }),

  deploy: (phase: string, params: DeployParams) =>
    request<DeployResult>(`/deploy/${phase}`, {
      method: 'POST',
      body: JSON.stringify(params),
    }),

  status: (phase: string) => request<StatusResult>(`/status/${phase}`),

  statusAll: () => request<StatusAllResult>('/status/all'),

  compliance: () => request<ComplianceResult>('/compliance'),

  healthCheck: () => request<HealthResult>('/health'),

  getFindings: () => request<FindingsResult>('/findings'),

  getRemediationHistory: () => request<RemediationHistoryResult>('/remediation-history'),

  generateReport: (reportType: string) =>
    request<ReportResult>('/report', {
      method: 'POST',
      body: JSON.stringify({ action: 'generate_report', reportType }),
    }),

  checkPrerequisites: () =>
    request<PrerequisiteCheckResult>('/check/p1'),

  checkDetection: () =>
    request<Phase2CheckResult>('/check/p2'),

  checkRouting: () =>
    request<Phase3CheckResult>('/check/p3'),

  subscribeSnsEmail: (email: string) =>
    request<{ success: boolean; message: string; subscriptionArn: string }>('/sns/subscribe', {
      method: 'POST',
      body: JSON.stringify({ email, topicName: 'mdr-security-alerts' }),
    }),

  sendTestNotification: () =>
    request<{ success: boolean; message: string; messageId: string; confirmedSubscriptions?: number; emailSubscriptions?: number; note?: string }>('/sns/test', {
      method: 'POST',
      body: JSON.stringify({}),
    }),

  cleanup: (options: { resetState?: boolean; emptyBuckets?: boolean }) =>
    request<{ started: boolean; message: string }>('/cleanup', {
      method: 'POST',
      body: JSON.stringify(options),
    }),

  cleanupPreflight: () =>
    request<CleanupPreflightResult>('/cleanup/preflight'),

  cleanupStatus: () =>
    request<CleanupStatusResult>('/cleanup/status'),

  cleanupRetry: () =>
    request<{ started: boolean; message: string }>('/cleanup/retry', { method: 'POST' }),

  deployOptionalItem: (item: string) =>
    request<{ status: string; message: string }>('/deploy/optional', {
      method: 'POST',
      body: JSON.stringify({ item }),
    }),
};
