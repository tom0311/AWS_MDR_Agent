import { useState, useCallback, useRef } from 'react';
import { api, type AuthResult, type StatusResult, type StatusAllResult } from '../services/api';

export type PhaseStatus = 'pending' | 'running' | 'done' | 'manual' | 'failed';

export interface DeploymentState {
  deploymentId: string;
  accountId: string;
  region: string;
  externalId: string;
  roleArn: string;
  connected: boolean;
  phases: Record<string, PhaseStatus>;
}

const INITIAL_STATE: DeploymentState = {
  deploymentId: '',
  accountId: '',
  region: '',
  externalId: '',
  roleArn: '',
  connected: false,
  phases: {
    p1: 'pending',
    p2: 'pending',
    p3: 'pending',
    p4: 'pending',
    p5: 'pending',
  },
};

/** Whether to use real API calls or local mock mode. */
const USE_MOCK = !import.meta.env.VITE_API_URL;

/**
 * Central deployment state hook.
 * Talks to the real API when VITE_API_URL is set, otherwise uses mock delays.
 */
export function useDeployment() {
  const [state, setState] = useState<DeploymentState>(INITIAL_STATE);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pollingRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const clearError = useCallback(() => setError(null), []);

  /** Step 0: Initialize authorization (generate External ID). */
  const initAuth = useCallback(async (accountId: string, region: string) => {
    setLoading(true);
    setError(null);
    try {
      if (USE_MOCK) {
        const externalId = `norvex-mdr-${crypto.randomUUID().slice(0, 8)}-${accountId.slice(-4)}`;
        const result: AuthResult = {
          deploymentId: `deploy-${accountId}-${region}`,
          externalId,
          roleArn: `arn:aws:iam::${accountId}:role/MDR-CrossAccount-Role`,
          templateUrl: 'https://norvex-mdr.s3.amazonaws.com/trust-role.yaml',
        };
        setState((s) => ({
          ...s,
          ...result,
          accountId,
          region,
        }));
        return result;
      }

      const result = await api.auth({ accountId, region });
      setState((s) => ({
        ...s,
        deploymentId: result.deploymentId,
        externalId: result.externalId,
        roleArn: result.roleArn,
        accountId,
        region,
      }));
      return result;
    } catch (e: any) {
      setError(e.message);
      throw e;
    } finally {
      setLoading(false);
    }
  }, []);

  /** Step 0: Verify AssumeRole connection. */
  const verifyConnection = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      if (USE_MOCK) {
        await new Promise((r) => setTimeout(r, 1500));
        setState((s) => ({ ...s, connected: true }));
        return { connected: true };
      }

      const result = await api.verify({
        roleArn: state.roleArn,
        externalId: state.externalId,
        deploymentId: state.deploymentId,
      });
      if (result.connected) {
        setState((s) => ({ ...s, connected: true }));
      } else {
        setError(result.error || 'Connection failed');
      }
      return result;
    } catch (e: any) {
      setError(e.message);
      throw e;
    } finally {
      setLoading(false);
    }
  }, [state.roleArn, state.externalId]);

  /** Deploy a phase. */
  const deployPhase = useCallback(
    async (phase: string, params?: Record<string, string>) => {
      setLoading(true);
      setError(null);
      setState((s) => ({
        ...s,
        phases: { ...s.phases, [phase]: 'running' },
      }));
      try {
        if (USE_MOCK) {
          // Mock: simulate deployment with delay
          await new Promise((r) => setTimeout(r, 2000));
          setState((s) => ({
            ...s,
            phases: { ...s.phases, [phase]: 'done' },
          }));
          return { status: 'done' };
        }

        const result = await api.deploy(phase, {
          deploymentId: state.deploymentId,
          params,
        });
        // Start polling for status
        startPolling(phase);
        return result;
      } catch (e: any) {
        setState((s) => ({
          ...s,
          phases: { ...s.phases, [phase]: 'failed' },
        }));
        setError(e.message);
        throw e;
      } finally {
        setLoading(false);
      }
    },
    [state.deploymentId],
  );

  /** Poll phase status until done/failed. */
  const startPolling = useCallback(
    (phase: string) => {
      if (pollingRef.current) {
        clearInterval(pollingRef.current);
      }
      pollingRef.current = setInterval(async () => {
        try {
          const result = await api.status(phase);
          if (result.status === 'done' || result.status === 'failed') {
            if (pollingRef.current) {
              clearInterval(pollingRef.current);
              pollingRef.current = null;
            }
            setState((s) => ({
              ...s,
              phases: { ...s.phases, [phase]: result.status as PhaseStatus },
            }));
          }
        } catch {
          // Silently retry on polling errors
        }
      }, 5000);
    },
    [],
  );

  /** Fetch all phase statuses (for re-entry/refresh recovery). */
  const refreshStatus = useCallback(async () => {
    if (USE_MOCK) return;
    try {
      const phases = ['p1', 'p2', 'p3', 'p4', 'p5'];
      const results = await Promise.all(phases.map((p) => api.status(p)));
      const phaseMap: Record<string, PhaseStatus> = {};
      results.forEach((r: StatusResult, i: number) => {
        phaseMap[phases[i]] = (r.status as PhaseStatus) || 'pending';
      });
      setState((s) => ({ ...s, phases: phaseMap }));
    } catch {
      // Non-critical: ignore errors
    }
  }, []);

  /** Mark a phase done (for manual steps). */
  const markPhaseDone = useCallback((phase: string) => {
    setState((s) => ({
      ...s,
      phases: { ...s.phases, [phase]: 'done' },
    }));
  }, []);

  /** Recover full deployment state from backend (for page refresh). */
  const recover = useCallback(async (): Promise<StatusAllResult | null> => {
    try {
      const result = await api.statusAll();
      if (result && result.deploymentId) {
        const phases: Record<string, PhaseStatus> = {};
        for (const [k, v] of Object.entries(result.phases || {})) {
          phases[k] = (v as PhaseStatus) || 'pending';
        }
        setState({
          deploymentId: result.deploymentId,
          accountId: result.accountId || '',
          region: result.region || '',
          externalId: result.externalId || '',
          roleArn: result.accountId
            ? `arn:aws:iam::${result.accountId}:role/MDR-CrossAccount-Role`
            : '',
          connected: result.connected,
          phases,
        });
        return result;
      }
      return null;
    } catch {
      return null;
    }
  }, []);

  return {
    state,
    loading,
    error,
    clearError,
    initAuth,
    verifyConnection,
    deployPhase,
    refreshStatus,
    markPhaseDone,
    recover,
  };
}
