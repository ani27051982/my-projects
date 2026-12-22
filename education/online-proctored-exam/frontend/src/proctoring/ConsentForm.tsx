// Author: Animesh Kumar Dubey
import { useState } from 'react';
import type { ConsentChoices, ProctoringNotice } from '../api/types';
import { CameraCheck } from './CameraCheck';
import { OPTIONAL_SIGNALS } from './signals';

export const NO_CONSENT: ConsentChoices = { camera: false, microphone: false, keystrokes: false };

const CHOICES: Record<keyof ConsentChoices, { label: string; detail: string }> = {
  camera: {
    label: 'Camera',
    detail: 'Seconds with no face, several faces, looking away or poor light. Worked out on this device.',
  },
  microphone: {
    label: 'Microphone',
    detail: 'Seconds in which a voice can be heard. Never what is said.',
  },
  keystrokes: {
    label: 'Typing rhythm',
    detail: 'How long keys are held and the time between them. Never which keys.',
  },
};

interface Props {
  notice: ProctoringNotice;
  busy: boolean;
  /** What pressing a button leads to, for example "Start exam". */
  action: string;
  onChoose: (choices: ConsentChoices) => void;
}

/** The notice and three separate choices. Nothing is ticked beforehand and both buttons look the same. */
export function ConsentForm({ notice, busy, action, onChoose }: Props) {
  const [choices, setChoices] = useState(NO_CONSENT);
  return (
    <div className="stack">
      {notice.sections.map(({ title, text }) => (
        <section key={title}>
          <h3>{title}</h3>
          <p>{text}</p>
        </section>
      ))}
      <p className="muted">Notice version {notice.version}.</p>
      <fieldset className="choices">
        <legend>What may be measured during this exam?</legend>
        <p className="hint">Each one is your choice. Saying no has no effect on your exam or your marks.</p>
        {OPTIONAL_SIGNALS.map((signal) => (
          <label key={signal} className="choice">
            <input
              type="checkbox"
              checked={choices[signal]}
              onChange={(event) => setChoices({ ...choices, [signal]: event.target.checked })}
            />
            <span>
              <strong>{CHOICES[signal].label}</strong>
              <small>{CHOICES[signal].detail}</small>
            </span>
          </label>
        ))}
      </fieldset>
      {choices.camera && <CameraCheck />}
      <div className="button-row">
        <button type="button" className="button button-strong" disabled={busy} onClick={() => onChoose(choices)}>
          {action} with my choices
        </button>
        <button type="button" className="button button-strong" disabled={busy} onClick={() => onChoose(NO_CONSENT)}>
          {action} without camera, microphone or typing rhythm
        </button>
      </div>
    </div>
  );
}
