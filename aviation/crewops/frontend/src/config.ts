// Author: Animesh Kumar Dubey

export type AppConfig =
  | { mode: 'demo'; liveUrl: string }
  | { mode: 'oidc'; authority: string; clientId: string; liveUrl: string };

/** Read at start, so one built image serves every environment. A bad config stops the app instead of guessing. */
export async function loadConfig(): Promise<AppConfig> {
  const response = await fetch('/config.json', { cache: 'no-store' });
  if (!response.ok) throw new Error('The console settings could not be loaded.');
  const raw = (await response.json()) as Record<string, string | undefined>;
  const liveUrl = raw.live_url || '/ws/notifications';
  if (raw.auth_mode === 'demo') return { mode: 'demo', liveUrl };
  if (raw.auth_mode === 'oidc' && raw.oidc_authority && raw.oidc_client_id) {
    return { mode: 'oidc', authority: raw.oidc_authority.replace(/\/+$/, ''), clientId: raw.oidc_client_id, liveUrl };
  }
  throw new Error('The console settings are incomplete. Tell the person who runs this site.');
}

/** Turns a path such as /ws/notifications into ws(s)://this-host/ws/notifications. */
export function socketUrl(liveUrl: string, location: Pick<Location, 'protocol' | 'host'> = window.location): string {
  if (/^wss?:\/\//.test(liveUrl)) return liveUrl;
  const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
  return `${scheme}://${location.host}${liveUrl.startsWith('/') ? '' : '/'}${liveUrl}`;
}
