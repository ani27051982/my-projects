// Author: Animesh Kumar Dubey
import { describe, expect, it, vi } from 'vitest';
import { loadConfig, socketUrl } from '../src/config';

const answer = (body: unknown, status = 200) => vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(body), { status })));

describe('runtime config', () => {
  it('reads demo and oidc settings', async () => {
    answer({ auth_mode: 'demo' });
    await expect(loadConfig()).resolves.toEqual({ mode: 'demo', liveUrl: '/ws/notifications' });
    answer({ auth_mode: 'oidc', oidc_authority: 'http://id.test/realms/crewops/', oidc_client_id: 'crewops-console', live_url: '/ws/live' });
    await expect(loadConfig()).resolves.toEqual({
      mode: 'oidc', authority: 'http://id.test/realms/crewops', clientId: 'crewops-console', liveUrl: '/ws/live',
    });
  });

  it('stops on missing or incomplete settings', async () => {
    answer({}, 404);
    await expect(loadConfig()).rejects.toThrow('could not be loaded');
    answer({ auth_mode: 'oidc', oidc_authority: 'x' });
    await expect(loadConfig()).rejects.toThrow('incomplete');
  });

  it('builds the socket address from the page address', () => {
    expect(socketUrl('/ws/notifications', { protocol: 'https:', host: 'ops.example' })).toBe('wss://ops.example/ws/notifications');
    expect(socketUrl('ws/n', { protocol: 'http:', host: 'localhost:8080' })).toBe('ws://localhost:8080/ws/n');
    expect(socketUrl('wss://other/ws')).toBe('wss://other/ws');
    expect(socketUrl('/ws')).toBe(`ws://${window.location.host}/ws`);
  });
});
