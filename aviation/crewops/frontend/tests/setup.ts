// Author: Animesh Kumar Dubey
import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach, vi } from 'vitest';

// jsdom has no WebGL, so the deck.gl canvas is replaced by a stand-in that keeps its props for checks.
vi.mock('@deck.gl/react', async () => (await import('./deckStub')).deckModule);

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  sessionStorage.clear();
  localStorage.clear();
  window.history.replaceState(null, '', '/');
});
