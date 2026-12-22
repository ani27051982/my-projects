// Author: Animesh Kumar Dubey

export type AppConfig =
  | { mode: 'local' }
  | { mode: 'oidc'; authority: string; clientId: string };

/** Read at start, so one built image serves every environment. A bad config stops the app instead of guessing. */
export async function loadConfig(): Promise<AppConfig> {
  const response = await fetch('/config.json', { cache: 'no-store' });
  if (!response.ok) throw new Error('The app settings could not be loaded.');
  const raw = (await response.json()) as Record<string, string>;
  if (raw.auth_mode === 'local') return { mode: 'local' };
  if (raw.auth_mode === 'oidc' && raw.oidc_authority && raw.oidc_client_id) {
    return { mode: 'oidc', authority: raw.oidc_authority.replace(/\/+$/, ''), clientId: raw.oidc_client_id };
  }
  throw new Error('The app settings are incomplete. Tell the person who runs this site.');
}
