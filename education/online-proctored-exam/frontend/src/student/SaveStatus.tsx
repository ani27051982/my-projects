// Author: Animesh Kumar Dubey
import { timeText } from '../lib/format';
import type { SaverState } from './answerSaver';

function describe({ phase, savedAt, rejected, others }: SaverState): string {
  if (Object.keys(rejected).length > 0) return 'One answer was not accepted';
  if (Object.keys(others).length > 0) return 'One answer has two versions';
  if (phase === 'retrying') return 'Offline, will retry';
  if (phase === 'saving') return 'Saving…';
  if (phase === 'editing') return 'Not saved yet';
  return savedAt ? `Saved at ${timeText(savedAt)}` : 'Answers save by themselves';
}

/** Only trouble is announced. Reading out every save would drown the question. */
export function SaveStatus({ state }: { state: SaverState }) {
  const twoVersions = Object.keys(state.others).length > 0;
  const trouble = state.phase === 'retrying' || twoVersions || Object.keys(state.rejected).length > 0;
  return (
    <p className={trouble ? 'save-status save-trouble' : 'save-status'}>
      {describe(state)}
      <span className="visually-hidden" role="status">
        {state.phase === 'retrying' && 'You are offline. Keep writing, your answers are kept and will be sent later.'}
        {twoVersions && 'One answer was also changed somewhere else. Both versions are kept. Choose one below the question.'}
      </span>
    </p>
  );
}
