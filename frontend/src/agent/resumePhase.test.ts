import { describe, expect, it } from 'vitest';
import fc from 'fast-check';
import { ORDER, resolveResumePhase } from './resumePhase';

const STATUSES = ['pending', 'running', 'done', 'failed', 'unknown'] as const;

const phaseMap = fc.record({
  p1: fc.constantFrom(...STATUSES),
  p2: fc.constantFrom(...STATUSES),
  p3: fc.constantFrom(...STATUSES),
  p4: fc.constantFrom(...STATUSES),
  p5: fc.constantFrom(...STATUSES),
});

describe('resolveResumePhase', () => {
  // Feature: mdr-agentcore-migration, Property 28: 向导从 Repository 状态续接
  it('Property 28: running first, else first non-done, all done -> p5', () => {
    fc.assert(
      fc.property(phaseMap, (phases) => {
        const result = resolveResumePhase(phases);
        expect(ORDER).toContain(result);
        const running = ORDER.find((p) => phases[p] === 'running');
        if (running) {
          expect(result).toBe(running);
        } else if (ORDER.every((p) => phases[p] === 'done')) {
          expect(result).toBe('p5');
        } else {
          expect(result).toBe(ORDER.find((p) => phases[p] !== 'done'));
        }
      }),
      { numRuns: 500 },
    );
  });

  it('treats missing keys as not done', () => {
    fc.assert(
      fc.property(fc.dictionary(fc.constantFrom(...ORDER), fc.constantFrom(...STATUSES)), (phases) => {
        expect(ORDER).toContain(resolveResumePhase(phases));
      }),
    );
  });

  it('examples', () => {
    const d = 'done';
    expect(resolveResumePhase({ p1: d, p2: d, p3: d, p4: d, p5: d })).toBe('p5');
    expect(resolveResumePhase({ p1: d, p2: d, p3: 'failed', p4: 'pending', p5: 'pending' })).toBe('p3');
    expect(resolveResumePhase({ p1: d, p2: 'pending', p3: 'running', p4: 'running', p5: 'pending' })).toBe('p3');
    expect(resolveResumePhase({ p1: 'failed', p2: 'running', p3: 'pending', p4: 'pending', p5: 'pending' })).toBe('p2');
    expect(resolveResumePhase({})).toBe('p1');
    expect(resolveResumePhase({ p1: d, p2: d, p3: d, p4: d, p5: 'failed' })).toBe('p5');
  });
});
