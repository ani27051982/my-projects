// Author: Animesh Kumar Dubey
import { describe, expect, it } from 'vitest';
import { DemoApi } from '../src/api/demo';

describe('demo data', () => {
  it('approves a ready scenario once and refuses a second time', async () => {
    const api = new DemoApi();
    const [first] = await api.scenarios();
    const detail = await api.scenario(first!.scenario_id);
    expect(detail.options).toHaveLength(3);
    expect(detail.options[1]!.crews_changed).toBe(4);
    expect(detail.options[1]!.changes[0]).toMatchObject({ type: 'RESERVE', crew_id: 'C-1043', other_crew_id: 'C-9001' });
    const result = await api.approve(first!.scenario_id, detail.options[0]!.option_id, 'abcdef123456');
    expect(result).toMatchObject({ outcome: 'APPLIED', roster_version: 419, decision_id: 'dec-abcdef12' });
    await expect(api.approve(first!.scenario_id, 'x', 'k')).rejects.toMatchObject({ status: 409 });
    await expect(api.approve('missing', 'x', 'k')).rejects.toMatchObject({ status: 404 });
  });

  it('opens, rejects and re-solves scenarios', async () => {
    const api = new DemoApi();
    const board = await api.riskBoard();
    const opened = await api.openScenario('ATL-2', board.items.filter((i) => i.cluster_id === 'ATL-2'));
    expect(opened).toMatchObject({ status: 'REQUESTED', crew_ids: ['C-3307', 'C-3308'] });
    await expect(api.reject(opened.scenario_id)).resolves.toMatchObject({ status: 'REJECTED' });
    await expect(api.resolve(opened.scenario_id)).resolves.toMatchObject({ status: 'REQUESTED' });
    await expect(api.resolve('missing')).rejects.toMatchObject({ status: 404 });
    await expect(api.scenario('missing')).rejects.toMatchObject({ status: 404 });
  });

  it('confirms and corrects NOTAMs and writes briefing versions', async () => {
    const api = new DemoApi();
    await api.confirmNotam('A0412/26');
    await api.correctNotam('A0415/26', { capacity_reduction_pct: 20 });
    expect(await api.notamQueue()).toHaveLength(0);
    expect(api.queue[1]!.proposal?.capacity_reduction_pct).toBe(20);
    await expect(api.confirmNotam('nope')).rejects.toMatchObject({ status: 404 });
    await api.createBriefing('S1', 'dispatcher');
    const second = await api.createBriefing('S1', 'dispatcher');
    expect(second.version).toBe(2);
    expect(second.text).toContain('C-1042 at 71%');
    expect((await api.briefings('S1')).map((b) => b.version)).toEqual([2, 1]);
    api.board.items = [];
    api.board.threshold = null;
    expect((await api.createBriefing('S2', 'crew')).text).toContain('0 crews are above the 30% threshold.');
  });
});
