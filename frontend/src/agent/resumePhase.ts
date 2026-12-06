/** Wizard resume (design §13). Pure function; input is Repository state from GET /status/all. */

export const ORDER = ['p1', 'p2', 'p3', 'p4', 'p5'] as const;
export type Phase = (typeof ORDER)[number];

export function resolveResumePhase(phases: Record<string, string>): Phase {
  const running = ORDER.find((p) => phases[p] === 'running');
  if (running) return running;
  const firstNotDone = ORDER.find((p) => phases[p] !== 'done');
  return firstNotDone ?? 'p5';
}
