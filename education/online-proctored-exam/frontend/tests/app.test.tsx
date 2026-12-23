// Author: Animesh Kumar Dubey
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import axe from 'axe-core';
import { expect, it, vi } from 'vitest';
import App from '../src/App';

function serve(config: unknown) {
  const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => {
    if (url === '/config.json') return config ? new Response(JSON.stringify(config)) : new Response('', { status: 500 });
    return new Response('[]');
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

it('switches the workspace with the demo user and remembers the choice', async () => {
  const fetchMock = serve({ auth_mode: 'local' });
  const view = render(<App />);
  expect(await screen.findByRole('heading', { name: 'Your exams' })).toBeInTheDocument();
  await userEvent.selectOptions(screen.getByLabelText('Demo user'), 'Reviewer 1');
  expect(await screen.findByRole('heading', { name: 'Review queue' })).toBeInTheDocument();
  expect(fetchMock.mock.lastCall?.[1]?.headers).toMatchObject({ 'X-User-ID': 'reviewer-1', 'X-User-Role': 'reviewer' });
  view.unmount();
  render(<App />);
  expect(await screen.findByRole('heading', { name: 'Review queue' })).toBeInTheDocument();
  await userEvent.click(screen.getByRole('link', { name: 'Skip to content' }));
  expect(screen.getByRole('main')).toHaveFocus();
  // Colours need a real browser; e2e/mock.spec.ts checks those.
  const audit = await axe.run(document.body, { rules: { 'color-contrast': { enabled: false } } });
  expect(audit.violations).toEqual([]);
});

it('says so when the server refuses the demo user', async () => {
  const refused = JSON.stringify({ error: { code: 'UNAUTHENTICATED', message: 'sign in first' } });
  vi.stubGlobal('fetch', vi.fn(async (url: string) => (
    url === '/config.json' ? new Response(JSON.stringify({ auth_mode: 'local' })) : new Response(refused, { status: 401 }))));
  render(<App />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Sign in first.');
  expect(screen.getByLabelText('Demo user')).toHaveValue('student-1');
});

it('stops with a clear message when the settings cannot be read', async () => {
  serve(null);
  render(<App />);
  expect(await screen.findByRole('alert')).toHaveTextContent('The app settings could not be loaded.');
  serve({ auth_mode: 'local' });
  await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByRole('heading', { name: 'Your exams' })).toBeInTheDocument();
});
