// Author: Animesh Kumar Dubey
import type { ReactNode } from 'react';

interface Props {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
  children: ReactNode;
}

/** A setting that is on or off, with a sentence on what it means. */
export function Switch({ label, checked, onChange, children }: Props) {
  return (
    <label className="choice">
      <input type="checkbox" role="switch" checked={checked} onChange={(event) => onChange(event.target.checked)} />
      <span>
        <strong>{label}</strong>
        <small>{children}</small>
      </span>
    </label>
  );
}
