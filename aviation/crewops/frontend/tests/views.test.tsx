// Author: Animesh Kumar Dubey
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import type { CrewOpsApi } from '../src/api/client';
import { DemoApi, sampleBoard } from '../src/api/demo';
import { ApiError } from '../src/api/http';
import type { ApprovalResult, Change } from '../src/api/types';
import { PERSONAS } from '../src/auth/identity';
import { BriefingsView } from '../src/views/BriefingsView';
import { NotamView } from '../src/views/NotamView';
import { describeChange, describeOutcome, RecoveryView } from '../src/views/RecoveryView';
import { RiskBoardView } from '../src/views/RiskBoardView';

const [dispatcher, scheduler, viewer] = PERSONAS as [typeof PERSONAS[number], typeof PERSONAS[number], typeof PERSONAS[number]];

describe('risk board', () => {
  it('groups crews by cluster, filters by kind and asks for plans', async () => {
    const api = new DemoApi();
    const opened = vi.fn();
    render(<RiskBoardView api={api} identity={scheduler} board={sampleBoard()} onOpened={opened} />);
    expect(screen.getByText(/Run run-20260115T1400 at 14:00 UTC, threshold 30%/)).toBeInTheDocument();
    const clusters = screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent);
    expect(clusters).toEqual(['Cluster ORD-1', 'Cluster ATL-2', 'Cluster DFW-3']);
    await userEvent.selectOptions(screen.getByLabelText('Show'), 'MISSED_CONNECTION');
    expect(screen.queryByText('Cluster DFW-3')).toBeNull();
    expect(screen.getAllByRole('cell', { name: 'Missed connection' })).toHaveLength(2);
    await userEvent.selectOptions(screen.getByLabelText('Show'), 'ALL');
    const cluster = screen.getByText('Cluster ATL-2').closest('article') as HTMLElement;
    await userEvent.click(within(cluster).getByRole('button', { name: 'Ask for recovery plans' }));
    expect(await screen.findByText(/asked the solver for plans/)).toBeInTheDocument();
    expect(opened).toHaveBeenCalledWith(expect.stringMatching(/^scn-ATL-2-/));
  });

  it('shows stale, empty, loading and failing states and hides actions from viewers', async () => {
    const api = new DemoApi();
    vi.spyOn(api, 'openScenario').mockRejectedValue(new ApiError(403, 'HTTP_403', 'Your role does not allow this.'));
    const stale = { ...sampleBoard(), stale: true, items: [{ ...sampleBoard().items[0]!, type: 'NEW_KIND' }] };
    const { rerender } = render(<RiskBoardView api={api} identity={dispatcher} board={stale} onOpened={vi.fn()} />);
    expect(screen.getByText(/This board is stale/)).toBeInTheDocument();
    expect(screen.getByText('NEW_KIND')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Ask for recovery plans' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Your role does not allow this.');
    rerender(<RiskBoardView api={api} identity={viewer} board={{ ...sampleBoard(), items: [], run_id: null, generated_at: null, threshold: null }} onOpened={vi.fn()} />);
    expect(screen.getByText('No crew is above the threshold.')).toBeInTheDocument();
    expect(screen.getByText(/Run none yet/)).toBeInTheDocument();
    rerender(<RiskBoardView api={api} identity={viewer} board={sampleBoard()} onOpened={vi.fn()} />);
    expect(screen.queryByRole('button', { name: 'Ask for recovery plans' })).toBeNull();
    rerender(<RiskBoardView api={api} identity={viewer} board={undefined} onOpened={vi.fn()} />);
    expect(screen.getByText('Loading the risk board…')).toBeInTheDocument();
    rerender(<RiskBoardView api={api} identity={viewer} board={undefined} error="risk board is down" onOpened={vi.fn()} />);
    expect(screen.getByText('risk board is down')).toHaveAttribute('role', 'alert');
  });
});

describe('recovery', () => {
  function Harness({ api, identity = dispatcher, newKey }: { api: CrewOpsApi; identity?: typeof dispatcher; newKey?: () => string }) {
    return <RecoveryView api={api} identity={identity} liveTick={0} selected="scn-ORD-1" onSelect={vi.fn()} newKey={newKey} />;
  }

  it('compares plans and approves one with an idempotency key', async () => {
    const api = new DemoApi();
    const approve = vi.spyOn(api, 'approve');
    render(<Harness api={api} newKey={() => 'key-1'} />);
    const plans = await screen.findAllByRole('article');
    expect(plans).toHaveLength(3);
    expect(within(plans[0]!).getByText('91%')).toBeInTheDocument();
    expect(within(plans[0]!).getByText(/Swap C-1042 \(P-042\) with C-1180 \(P-180\)/)).toBeInTheDocument();
    await userEvent.click(within(plans[0]!).getByRole('button', { name: 'Approve plan 1' }));
    expect(await screen.findByText(/Applied. The roster is now at version 419./)).toBeInTheDocument();
    expect(approve).toHaveBeenCalledWith('scn-ORD-1', 'scn-ORD-1-opt-1', 'key-1');
    await waitFor(() => expect(screen.queryByRole('button', { name: /Approve plan/ })).toBeNull());
  });

  it('reuses the key after a lost answer and offers new plans when the roster moved', async () => {
    const api = new DemoApi();
    const keys: string[] = [];
    let call = 0;
    vi.spyOn(api, 'approve').mockImplementation(async (_s, _o, key) => {
      keys.push(key);
      call += 1;
      if (call === 1) throw new Error('The CrewOps gateway cannot be reached.');
      return { decision_id: 'd', scenario_id: 'scn-ORD-1', option_id: 'o', outcome: 'REJECTED_VERSION', current_version: 420, resolve_required: true, replayed: false };
    });
    const resolve = vi.spyOn(api, 'resolve');
    render(<Harness api={api} />);
    const button = await screen.findByRole('button', { name: 'Approve plan 2' });
    await userEvent.click(button);
    expect(await screen.findByRole('alert')).toHaveTextContent('cannot be reached');
    await userEvent.click(screen.getByRole('button', { name: 'Approve plan 2' }));
    expect(await screen.findByText(/moved to version 420/)).toBeInTheDocument();
    expect(keys[0]).toBe(keys[1]);
    await userEvent.click(screen.getByRole('button', { name: 'Ask for new plans' }));
    expect(await screen.findByText(/New plans were requested/)).toBeInTheDocument();
    expect(resolve).toHaveBeenCalledWith('scn-ORD-1');
    expect(await screen.findByText(/The solver is working/)).toBeInTheDocument();
  });

  it('sends a new key once an approval was answered', async () => {
    const api = new DemoApi();
    const keys: string[] = [];
    vi.spyOn(api, 'approve').mockImplementation(async (_s, _o, key) => {
      keys.push(key);
      return { decision_id: 'd', scenario_id: 'scn-ORD-1', option_id: 'o', outcome: 'REJECTED_GUARD', resolve_required: false, replayed: false };
    });
    render(<Harness api={api} />);
    await userEvent.click(await screen.findByRole('button', { name: 'Approve plan 1' }));
    await screen.findByText(/legality guard refused/);
    await userEvent.click(await screen.findByRole('button', { name: 'Approve plan 1' }));
    await waitFor(() => expect(keys).toHaveLength(2));
    expect(keys[1]).not.toBe(keys[0]);
  });

  it('offers new plans in every state that allows them, and no approval of a plan without changes', async () => {
    const api = new DemoApi();
    const detail = api.details.get('scn-ORD-1')!;
    detail.options[0]!.changes = [];
    const { unmount } = render(<Harness api={api} />);
    expect(await screen.findByRole('button', { name: 'Ask for new plans' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Approve plan 1' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Approve plan 2' })).toBeInTheDocument();
    expect(screen.getByText('This plan changes nothing, so there is nothing to approve.')).toBeInTheDocument();
    unmount();
    for (const [status, offered, text] of [['NO_LEGAL_PLAN', true, /found no legal plan/], ['EXPIRED', true, /no answer in time, or could not plan/],
      ['REJECTED', true, /Scenario scn-ORD-1/], ['REQUESTED', false, /solver is working/], ['APPLYING', false, /being applied/],
      ['APPLIED', false, /Scenario scn-ORD-1/]] as const) {
      detail.scenario.status = status;
      const view = render(<Harness api={api} />);
      expect(await screen.findByText(text)).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Ask for new plans' }) !== null).toBe(offered);
      view.unmount();
    }
  });

  it('rejects every plan with a reason', async () => {
    const api = new DemoApi();
    const reject = vi.spyOn(api, 'reject');
    render(<Harness api={api} />);
    const submit = await screen.findByRole('button', { name: 'Reject plans' });
    expect(submit).toBeDisabled();
    await userEvent.type(screen.getByLabelText('Reason for rejecting every plan'), 'storm is clearing');
    await userEvent.click(submit);
    expect(await screen.findByText(/rejected. No roster change was made./)).toBeInTheDocument();
    expect(reject).toHaveBeenCalledWith('scn-ORD-1', 'storm is clearing');
    expect(await screen.findAllByText('Rejected')).not.toHaveLength(0);
  });

  it('shows the list, no-plan scenarios and read-only roles', async () => {
    const api = new DemoApi();
    const detail = api.details.get('scn-ORD-1')!;
    detail.scenario.status = 'NO_LEGAL_PLAN';
    detail.options = [];
    const select = vi.fn();
    render(<RecoveryView api={api} identity={viewer} liveTick={0} selected={undefined} onSelect={select} />);
    expect(screen.getByText('Choose a scenario to compare its plans.')).toBeInTheDocument();
    await userEvent.click(await screen.findByRole('button', { name: /ORD-1/ }));
    expect(select).toHaveBeenCalledWith('scn-ORD-1');
  });

  it('says so when there is nothing or the scenario cannot be read', async () => {
    const api = new DemoApi();
    api.details.get('scn-ORD-1')!.scenario.status = 'NO_LEGAL_PLAN';
    const { unmount } = render(<Harness api={api} identity={viewer} />);
    expect(await screen.findByText(/found no legal plan/)).toBeInTheDocument();
    expect(screen.getByText(/Only a controller or dispatcher/)).toBeInTheDocument();
    unmount();
    const empty = new DemoApi();
    empty.details.clear();
    render(<Harness api={empty} />);
    expect(await screen.findByText(/No scenarios yet/)).toBeInTheDocument();
    expect(await screen.findByRole('alert')).toHaveTextContent('Not found.');
  });

  it('describes changes and outcomes in words', () => {
    const base: Change = { type: 'DEADHEAD', crew_id: 'C1', pairing_id: null, other_crew_id: null, other_pairing_id: null, leg_id: 'L1' };
    expect(describeChange(base)).toBe('Deadhead C1 on L1');
    expect(describeChange({ ...base, type: 'CANCEL' })).toBe('Cancel L1');
    expect(describeChange({ ...base, type: 'CANCEL', leg_id: null, pairing_id: 'P1' })).toBe('Cancel P1');
    expect(describeChange({ ...base, type: 'CANCEL', leg_id: null })).toBe('Cancel ?');
    expect(describeChange({ ...base, type: 'SWAP', crew_id: null })).toBe('Swap ? (?) with ? (?)');
    // contracts/roster-api.md: crew_id leaves, other_crew_id is the reserve who takes the pairing.
    expect(describeChange({ ...base, type: 'RESERVE', crew_id: 'C-041', other_crew_id: 'R-007', pairing_id: 'P-0412' }))
      .toBe('Call out reserve R-007 for P-0412 in place of C-041');
    expect(describeChange({ ...base, type: 'RESERVE', crew_id: null })).toBe('Call out reserve ? for ? in place of ?');
    expect(describeChange({ ...base, type: 'DEADHEAD', crew_id: null, leg_id: null })).toBe('Deadhead ? on ?');
    expect(describeChange({ ...base, type: 'OTHER' as never })).toBe('OTHER');
    const result: ApprovalResult = { decision_id: 'd', scenario_id: 's', option_id: 'o', outcome: 'REJECTED_GUARD', resolve_required: false, replayed: false };
    expect(describeOutcome(result).text).toBe('The legality guard refused this plan.');
    expect(describeOutcome({ ...result, violations: [{ crew_id: 'C1', code: 'FDP_MAX', detail: '13h > 12h' }] }).text).toContain('C1: FDP_MAX 13h > 12h');
    expect(describeOutcome({ ...result, outcome: 'INVALID_PLAN', reason: 'C1 does not hold pairing P1' }).text)
      .toBe('This plan no longer fits the roster: C1 does not hold pairing P1. Ask for new plans.');
    expect(describeOutcome({ ...result, outcome: 'INVALID_PLAN' }).text).toBe('This plan no longer fits the roster. Ask for new plans.');
    expect(describeOutcome({ ...result, outcome: 'APPLIED', replayed: true }).text).toBe('Applied. The roster is now at version ? (this approval was already recorded).');
    expect(describeOutcome({ ...result, outcome: 'REJECTED_VERSION' }).text).toContain('version ?');
  });
});

describe('NOTAM review', () => {
  it('confirms a reading and corrects another', async () => {
    const api = new DemoApi();
    const correct = vi.spyOn(api, 'correctNotam');
    render(<NotamView api={api} identity={dispatcher} />);
    const first = (await screen.findByText('A0412/26')).closest('article') as HTMLElement;
    expect(within(first).getByText(/confidence 0.72 is below 0.80/)).toBeInTheDocument();
    expect(within(first).getByText('0.72')).toBeInTheDocument();
    await userEvent.click(within(first).getByRole('button', { name: 'Confirm reading' }));
    expect(await screen.findByText('A0412/26 confirmed.')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText('A0412/26')).toBeNull());

    await userEvent.click(screen.getByRole('button', { name: 'Correct' }));
    const form = screen.getByRole('form', { name: 'Correct A0415/26' });
    await userEvent.click(within(form).getByRole('button', { name: 'Cancel' }));
    await userEvent.click(screen.getByRole('button', { name: 'Correct' }));
    const again = screen.getByRole('form', { name: 'Correct A0415/26' });
    await userEvent.clear(within(again).getByLabelText('Runway'));
    await userEvent.selectOptions(within(again).getByLabelText('Effect'), 'CLOSED');
    await userEvent.clear(within(again).getByLabelText('Capacity reduction %'));
    await userEvent.type(within(again).getByLabelText('Capacity reduction %'), '75');
    await userEvent.click(within(again).getByRole('button', { name: 'Save correction' }));
    expect(await screen.findByText('A0415/26 corrected.')).toBeInTheDocument();
    expect(correct).toHaveBeenCalledWith('A0415/26', expect.objectContaining({ runway: null, capacity_effect: 'CLOSED', capacity_reduction_pct: 75 }));
    expect(await screen.findByText('The review queue is empty.')).toBeInTheDocument();
  });

  it('shows errors, missing readings and hides actions from viewers', async () => {
    const api = new DemoApi();
    api.queue[0]!.proposal = null;
    api.queue[1]!.reasons = [];
    api.queue[1]!.proposal = {};
    vi.spyOn(api, 'correctNotam').mockRejectedValue(new Error('runway does not belong to KATL'));
    const { unmount } = render(<NotamView api={api} identity={dispatcher} />);
    expect(await screen.findByText('The model gave no reading.')).toBeInTheDocument();
    const second = screen.getByText('A0415/26').closest('article') as HTMLElement;
    await userEvent.click(within(second).getByRole('button', { name: 'Correct' }));
    const form = within(second).getByRole('form');
    await userEvent.type(within(form).getByLabelText('From (UTC)'), '2026-01-15T14:00Z');
    await userEvent.type(within(form).getByLabelText('To (UTC)'), '2026-01-15T18:00Z');
    await userEvent.clear(within(form).getByLabelText('Capacity reduction %'));
    await userEvent.click(within(form).getByRole('button', { name: 'Save correction' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('runway does not belong to KATL');
    unmount();
    render(<NotamView api={api} identity={viewer} />);
    await screen.findByText('A0415/26');
    expect(screen.queryByRole('button', { name: 'Confirm reading' })).toBeNull();
    vi.spyOn(api, 'notamQueue').mockRejectedValue(new Error('notam-service is down'));
    await userEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('notam-service is down');
  });
});

describe('briefings', () => {
  it('writes versions for a shift and lists them', async () => {
    const api = new DemoApi();
    render(<BriefingsView api={api} identity={dispatcher} liveTick={0} />);
    expect(await screen.findByText('No briefing for ORD-2026-01-15-PM yet.')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Write a briefing' }));
    expect(await screen.findByText('Version 1 written.')).toBeInTheDocument();
    expect(await screen.findByText(/Shift briefing v1/)).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText('For'), 'crew');
    await userEvent.click(screen.getByRole('button', { name: 'Write a briefing' }));
    expect(await screen.findByText(/Crew message v1/)).toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText('Shift'));
    await userEvent.type(screen.getByLabelText('Shift'), 'ATL-AM');
    await userEvent.click(screen.getByRole('button', { name: 'Show' }));
    expect(await screen.findByText('No briefing for ATL-AM yet.')).toBeInTheDocument();
  });

  it('offers writing only to roles that briefing-service lets write', async () => {
    const api = new DemoApi();
    for (const [identity, offered] of [[dispatcher, true], [scheduler, true], [viewer, false],
      [{ userId: 'ml-1', name: 'ML 1', roles: ['ml-owner'] }, false]] as [typeof viewer, boolean][]) {
      const { unmount } = render(<BriefingsView api={api} identity={identity} liveTick={0} />);
      expect(await screen.findByText(/^No briefing for/)).toBeInTheDocument();
      expect(screen.queryAllByRole('button', { name: 'Write a briefing' })).toHaveLength(offered ? 1 : 0);
      expect(screen.queryAllByLabelText('For')).toHaveLength(offered ? 1 : 0);
      unmount();
    }
  });

  it('marks template and ungrounded briefings and shows errors', async () => {
    const api = new DemoApi();
    api.briefingStore.push({
      briefing_id: 'b', shift_id: 'S', audience: 'dispatcher', version: 3, text: 'Plain text.', grounded: false,
      template_fallback: true, ungrounded: ['CX999'], created_at: '2026-01-15T14:00:00Z',
    });
    vi.spyOn(api, 'createBriefing').mockResolvedValueOnce({ ...api.briefingStore[0]!, version: 4 }).mockRejectedValueOnce(new Error('briefing-service is down'));
    render(<BriefingsView api={api} identity={dispatcher} liveTick={0} defaultShift="S" />);
    expect(await screen.findByText('Not grounded')).toBeInTheDocument();
    expect(screen.getByText('Template')).toBeInTheDocument();
    expect(screen.getByText('Rejected drafts mentioned: CX999')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Write a briefing' }));
    expect(await screen.findByText('Version 4 written from the template.')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Write a briefing' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('briefing-service is down');
  });
});
