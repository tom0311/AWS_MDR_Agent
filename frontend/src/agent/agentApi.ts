import { request } from '../services/api';
import { refreshTokens } from './cognito';
import { getAccessToken } from './tokenStore';
import type { Approval, ApprovalStage, AgentResponse } from './types';

const RUNTIME_URL = import.meta.env.VITE_AGENT_RUNTIME_URL as string | undefined;
const TIMEOUT_MS = 120_000;

export const agentConfigured = (): boolean => Boolean(RUNTIME_URL);

/** Session id for the Runtime header (>= 33 chars). Generated once per chat session, kept in memory. */
export function newSessionId(): string {
  return `mdr-session-${crypto.randomUUID()}`;
}

export class AgentApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId?: string;
  readonly details?: Record<string, unknown>;
  constructor(status: number, code: string, message: string, requestId?: string, details?: Record<string, unknown>) {
    super(message);
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.details = details;
  }
}

export async function invokeAgent(sessionId: string, prompt: string): Promise<AgentResponse> {
  if (!RUNTIME_URL) throw new AgentApiError(0, 'CONFIG', '未配置 VITE_AGENT_RUNTIME_URL');
  if (!getAccessToken()) await refreshTokens();
  const token = getAccessToken();
  if (!token) throw new AgentApiError(401, 'UNAUTHENTICATED', '请先登录');

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
  try {
    const res = await fetch(RUNTIME_URL, {
      method: 'POST',
      signal: ctrl.signal,
      headers: {
        Authorization: `Bearer ${token}`,
        'Content-Type': 'application/json',
        'X-Amzn-Bedrock-AgentCore-Runtime-Session-Id': sessionId,
      },
      body: JSON.stringify({ prompt }),
    });
    const body = await res.json().catch(() => null);
    if (!res.ok) {
      throw new AgentApiError(
        res.status,
        typeof body?.code === 'string' ? body.code : 'HTTP_ERROR',
        typeof body?.message === 'string' ? body.message : `HTTP ${res.status}`,
        body?.requestId,
        body?.details,
      );
    }
    return body as AgentResponse;
  } catch (e) {
    if (e instanceof AgentApiError) throw e;
    if (e instanceof DOMException && e.name === 'AbortError') {
      throw new AgentApiError(0, 'TIMEOUT', 'Agent 响应超时，请重试');
    }
    throw new AgentApiError(0, 'NETWORK', '无法连接 Agent Runtime');
  } finally {
    clearTimeout(timer);
  }
}

/** User-facing text for an agent error. Shows the server `message`. */
export function describeAgentError(e: unknown): string {
  if (e instanceof AgentApiError) {
    if (e.code === 'LIMIT_EXCEEDED') return `${e.message}（已达调用上限：${String(e.details?.limit ?? '')}）`;
    if (e.details?.component === 'plan_validation') return `${e.message}（回答未通过证据校验）`;
    return e.message;
  }
  return e instanceof Error ? e.message : '未知错误';
}

// ---- Approval API (existing MDR API Gateway) ----

export const approvalsApi = {
  create: (p: { sessionId: string; toolName: string; args: Record<string, unknown>; stage?: ApprovalStage; parentApprovalId?: string }) =>
    request<{ approval: Approval }>('/approvals', { method: 'POST', body: JSON.stringify(p) }).then((r) => r.approval),
  approve: (id: string, confirmationPhrase?: string) =>
    request<{ approval: Approval }>(`/approvals/${encodeURIComponent(id)}/approve`, {
      method: 'POST',
      body: JSON.stringify(confirmationPhrase === undefined ? {} : { confirmationPhrase }),
    }).then((r) => r.approval),
  reject: (id: string) =>
    request<{ approval: Approval }>(`/approvals/${encodeURIComponent(id)}/reject`, { method: 'POST' }).then((r) => r.approval),
  get: (id: string) =>
    request<{ approval: Approval }>(`/approvals/${encodeURIComponent(id)}`).then((r) => r.approval),
};

export const statusAllFor = (deploymentId: string) =>
  request<{ phases: Record<string, string> }>(`/status/all?deploymentId=${encodeURIComponent(deploymentId)}`);

// ---- helpers ----

export function sortKeysDeep(v: unknown): unknown {
  if (Array.isArray(v)) return v.map(sortKeysDeep);
  if (v && typeof v === 'object') {
    return Object.fromEntries(
      Object.entries(v as Record<string, unknown>)
        .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
        .map(([k, val]) => [k, sortKeysDeep(val)]),
    );
  }
  return v;
}

export const canonicalArgs = (args: Record<string, unknown>): string => JSON.stringify(sortKeysDeep(args), null, 2);

/** `deploy-<12 digit account>-<region>` -> parts, or null. */
export function parseDeploymentId(id: string): { account: string; region: string } | null {
  const m = /^deploy-(\d{12})-(.+)$/.exec(id);
  return m ? { account: m[1], region: m[2] } : null;
}
