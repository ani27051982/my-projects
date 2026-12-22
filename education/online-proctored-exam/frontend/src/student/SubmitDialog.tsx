// Author: Animesh Kumar Dubey
import { useState } from 'react';
import { Dialog } from '../components/Dialog';
import { Message } from '../components/Message';
import { plural } from '../lib/format';

interface Props {
  unanswered: readonly { number: number; prompt: string }[];
  /** Resolves to an error to show, or '' when the attempt was submitted. */
  onSubmit: () => Promise<string>;
  onClose: () => void;
}

export function SubmitDialog({ unanswered, onSubmit, onClose }: Props) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function submit() {
    setBusy(true);
    setError('');
    setError(await onSubmit());
    setBusy(false);
  }

  return (
    <Dialog title="Submit your exam?" onClose={() => { if (!busy) onClose(); }}>
      {unanswered.length === 0
        ? <p>You answered every question. After submitting you can't change anything.</p>
        : <>
            <p>
              {plural(unanswered.length, 'question has', 'questions have')} no answer yet. After submitting you can't
              change anything.
            </p>
            <ul className="unanswered">
              {unanswered.map(({ number, prompt }) => <li key={number}><strong>Question {number}</strong> {prompt}</li>)}
            </ul>
          </>}
      <Message tone="error">{error}</Message>
      <div className="button-row">
        <button type="button" className="button" disabled={busy} onClick={onClose}>Keep working</button>
        <button type="button" className="button button-primary" disabled={busy} onClick={() => void submit()}>
          {busy ? 'Submitting…' : 'Submit now'}
        </button>
      </div>
    </Dialog>
  );
}
