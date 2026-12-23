// Author: Animesh Kumar Dubey
import { useId, useMemo, useState } from 'react';
import type { ProctorWindow } from '../api/types';
import { plural } from '../lib/format';
import { LANES, LEVELS, NO_READING, span, toColumns, type Column } from './timelineModel';

/** One row per signal, one column per moment. Brighter means more of that moment. */
export function Timeline({ windows }: { windows: readonly ProctorWindow[] }) {
  const columns = useMemo(() => toColumns(windows), [windows]);
  const [chosen, setChosen] = useState(0);
  const sliderId = useId();
  const column = columns[Math.min(chosen, columns.length - 1)];
  return (
    <section className="card" aria-labelledby="timeline-title">
      <h2 id="timeline-title">Timeline</h2>
      {!column && <p className="muted">No measurements were received for this attempt.</p>}
      {column && (
        <>
          <Legend />
          <Lanes columns={columns} chosen={chosen} onChoose={setChosen} />
          <div className="timeline-slider">
            <label htmlFor={sliderId}>Moment</label>
            <input
              id={sliderId}
              type="range"
              min={0}
              max={columns.length - 1}
              value={chosen}
              aria-valuetext={`${column.when}. ${inWords(column)}`}
              onChange={(event) => setChosen(Number(event.target.value))}
            />
          </div>
          <p className="readout"><strong>{column.when}</strong> {inWords(column)}</p>
          <details>
            <summary>Show all {plural(windows.length, 'window')} as a table</summary>
            <WindowTable windows={windows} />
          </details>
        </>
      )}
    </section>
  );
}

function inWords({ cells }: Column): string {
  const noticed = cells.flatMap(({ level, text }, lane) => (level ? [`${LANES[lane]?.name}: ${text}`] : []));
  return noticed.length > 0 ? `${noticed.join(', ')}.` : 'Nothing noticed.';
}

function Legend() {
  return (
    <p className="legend" aria-hidden="true">
      <span className="cell cell-unknown" /> No reading
      <span className="cell cell-0" /> None
      {Array.from({ length: LEVELS }, (_, index) => <span key={index} className={`cell cell-${index + 1}`} />)} Most of the time
    </p>
  );
}

interface LanesProps {
  columns: readonly Column[];
  chosen: number;
  onChoose: (column: number) => void;
}

/** A picture for people who can see it. The slider, the readout and the table carry the same facts. */
function Lanes({ columns, chosen, onChoose }: LanesProps) {
  const template = { gridTemplateColumns: `repeat(${columns.length}, minmax(0, 1fr))` };
  return (
    <div className="lanes" aria-hidden="true">
      {LANES.map(({ name }, lane) => (
        <div key={name} className="lane">
          <span className="lane-name">{name}</span>
          <div className="lane-cells" style={template}>
            {columns.map(({ when, cells }, index) => (
              <span
                key={when}
                className={`cell cell-${cells[lane]?.level ?? 'unknown'}${index === chosen ? ' cell-chosen' : ''}`}
                onPointerEnter={() => onChoose(index)}
              />
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

function WindowTable({ windows }: { windows: readonly ProctorWindow[] }) {
  const origin = Date.parse((windows[0] as ProctorWindow).started_at);
  return (
    <div className="table-scroll" tabIndex={0} role="region" aria-label="All windows">
      <table>
        <thead>
          <tr><th scope="col">Time</th>{LANES.map(({ name }) => <th key={name} scope="col">{name}</th>)}</tr>
        </thead>
        <tbody>
          {windows.map((item) => (
            <tr key={item.sequence}>
              <th scope="row">{span([item], origin)}</th>
              {LANES.map(({ name, read }) => <td key={name}>{read([item])?.text ?? NO_READING}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
