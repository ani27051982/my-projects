// Author: Animesh Kumar Dubey
import { timeText } from '../lib/format';
import type { SaverState } from './answerSaver';

function describe({ phase, savedAt, rejected }: SaverState): string {
  if (Object.keys(rejected).length > 0) return 'One answer was not accepted';
  if (phase === 'retrying') return 'Offline, will retry';
  if (phase === 'saving') return 'Saving…';
  if (phase === 'editing') return 'Not saved yet';
  return savedAt ? `Saved at ${timeText(savedAt)}` : 'Answers save by themselves';
}

/** Only trouble is announced. Reading out every save would drown the question. */
export function SaveStatus({ state }: { state: SaverState }) {
  const trouble = state.phase === 'retrying' || Object.keys(state.rejected).length > 0;
  return (
    <p className={trouble ? 'save-status save-trouble' : 'save-status'}>
      {describe(state)}
      <span className="visually-hidden" role="status">
        {state.phase === 'retrying' && 'You are offline. Keep writing, your answers are kept and will be sent later.'}
      </span>
    </p>
  );
}
