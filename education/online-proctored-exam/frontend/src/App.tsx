// Author: Animesh Kumar Dubey
import { LocalApp } from './auth/LocalApp';
import { OidcApp } from './auth/OidcApp';
import { LoadState } from './components/Message';
import { loadConfig } from './config';
import { useLoad } from './lib/useLoad';

export default function App() {
  const config = useLoad(loadConfig, 'config');
  const settings = config.data;
  if (!settings) {
    return (
      <main className="shell">
        <LoadState loading={config.loading} error={config.error} onRetry={() => void config.reload()} />
      </main>
    );
  }
  return settings.mode === 'local' ? <LocalApp /> : <OidcApp settings={settings} />;
}
