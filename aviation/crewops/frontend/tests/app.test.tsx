// Author: Animesh Kumar Dubey
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import App from '../src/App';
import { DemoApi } from '../src/api/demo';
import { PERSONAS } from '../src/auth/identity';
import { Console } from '../src/Console';
import type { LiveEvent } from '../src/api/types';
import type { LiveState } from '../src/live/liveFeed';

describe('console in demo mode', () => {
  it('picks a persona and moves between every view', async () => {
    render(<App load={async () => ({ mode: 'demo', liveUrl: '/ws' })} />);
    await userEvent.click(await screen.findByRole('button', { name: /Dispatcher 1/ }));
    expect(screen.getByText('Demo data')).toBeInTheDocument();
    expect(await screen.findByTestId('deck')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('tab', { name: /Risk board/ }));
    expect(screen.getByRole('tab', { name: /Risk board/ })).toHaveTextContent('6');
    expect(await screen.findByText('Cluster ORD-1')).toBeInTheDocument();
    expect(window.location.hash).toBe('#risks');
    await userEvent.click(screen.getAllByRole('button', { name: 'Ask for recovery plans' })[0]!);
    expect(await screen.findByRole('heading', { name: /Scenario scn-ORD-1-1/ })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('tab', { name: 'NOTAM review' }));
    expect(await screen.findByText('A0412/26')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('tab', { name: 'Briefings' }));
    expect(await screen.findByRole('heading', { name: 'Briefings' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Switch user' }));
    expect(screen.getByRole('button', { name: /Viewer 1/ })).toBeInTheDocument();
  });

  it('opens the view named in the address and stops on a bad config', async () => {
    window.history.replaceState(null, '', '/#notams');
    const { unmount } = render(<Console api={new DemoApi()} identity={PERSONAS[0]!} onSignOut={vi.fn()} />);
    expect(await screen.findByRole('heading', { name: 'NOTAM review' })).toBeInTheDocument();
    unmount();
    render(<App load={async () => { throw new Error('The console settings are incomplete.'); }} />);
    expect(await screen.findByRole('alert')).toHaveTextContent('incomplete');
  });

  it('reloads what a live event is about and shows the connection state', async () => {
    const api = new DemoApi();
    const riskBoard = vi.spyOn(api, 'riskBoard');
    const scenarios = vi.spyOn(api, 'scenarios');
    let push: (event: LiveEvent) => void = () => undefined;
    let state: (s: LiveState) => void = () => undefined;
    const close = vi.fn();
    const live = vi.fn((onEvent: (event: LiveEvent) => void, onState: (s: LiveState) => void) => {
      push = onEvent;
      state = onState;
      return { close };
    });
    window.history.replaceState(null, '', '/#recovery');
    const { unmount } = render(<Console api={api} identity={PERSONAS[0]!} live={live} onSignOut={vi.fn()} />);
    await screen.findByRole('button', { name: /ORD-1/ });
    expect(screen.getByText('Offline')).toBeInTheDocument();
    act(() => state('reconnecting'));
    expect(screen.getByText('Reconnecting')).toBeInTheDocument();
    const before = { risks: riskBoard.mock.calls.length, scenarios: scenarios.mock.calls.length };
    act(() => push({ type: 'risk.items', data: {} }));
    act(() => push({ type: 'scenario', data: {} }));
    act(() => push({ type: 'briefing.ready', data: {} }));
    act(() => push({ type: 'something.else', data: {} }));
    await waitFor(() => expect(riskBoard.mock.calls.length).toBe(before.risks + 1));
    await waitFor(() => expect(scenarios.mock.calls.length).toBe(before.scenarios + 1));

    // Events may have passed while the connection was away: everything loads again when it is back.
    const gap = { risks: riskBoard.mock.calls.length, scenarios: scenarios.mock.calls.length };
    act(() => state('reconnecting'));
    act(() => state('live'));
    await waitFor(() => expect(riskBoard.mock.calls.length).toBe(gap.risks + 1));
    await waitFor(() => expect(scenarios.mock.calls.length).toBe(gap.scenarios + 1));
    act(() => state('live'));
    act(() => push({ type: 'refresh', data: null }));
    await waitFor(() => expect(riskBoard.mock.calls.length).toBe(gap.risks + 2));
    unmount();
    expect(close).toHaveBeenCalled();
  });
});
