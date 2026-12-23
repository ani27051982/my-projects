// Author: Animesh Kumar Dubey
import { MapView } from '@deck.gl/core';
import DeckGL from '@deck.gl/react';
import { useMemo, useState } from 'react';
import type { RiskBoard } from '../api/types';
import { buildLayers, tooltipFor } from './layers';
import { buildNetwork, percent } from './network';

const VIEW = new MapView({ repeat: false });
const INITIAL = { longitude: -96, latitude: 38.4, zoom: 3.3, minZoom: 2.5, maxZoom: 8, pitch: 0, bearing: 0 };

export interface NetworkMapProps {
  board: RiskBoard | undefined;
}

/** Airports and legs coloured by the highest crew risk on them. No map tiles: a plain outline only. */
export default function NetworkMap({ board }: NetworkMapProps) {
  const [selected, setSelected] = useState<string>();
  const view = useMemo(() => buildNetwork(board), [board]);
  const layers = useMemo(() => buildLayers(view, selected), [view, selected]);
  const atRisk = view.airports.filter((airport) => airport.risk > 0).sort((a, b) => b.risk - a.risk);

  return (
    <section className="panel map-panel" aria-labelledby="map-title">
      <header className="panel-head">
        <h2 id="map-title">Network</h2>
        <ul className="legend" aria-label="Colour key">
          <li><span className="swatch low" /> under 15%</li>
          <li><span className="swatch mid" /> 15 to 30%</li>
          <li><span className="swatch high" /> over 30%</li>
        </ul>
      </header>
      <div className="map-canvas" data-testid="map-canvas">
        <DeckGL
          views={VIEW}
          initialViewState={INITIAL}
          controller={{ dragRotate: false }}
          layers={layers}
          getTooltip={({ object }) => tooltipFor(object)}
          onClick={({ object }) => {
            const picked: unknown = object;
            setSelected(picked && typeof picked === 'object' && 'iata' in picked ? (picked as { iata: string }).iata : undefined);
          }}
        />
      </div>
      <table className="compact" aria-label="Airports with crew risk">
        <thead><tr><th>Airport</th><th>Highest risk</th><th>Crews</th></tr></thead>
        <tbody>
          {atRisk.length === 0 && <tr><td colSpan={3}>No airport has a crew at risk.</td></tr>}
          {atRisk.map((airport) => (
            <tr key={airport.iata} className={airport.iata === selected ? 'selected' : undefined}>
              <td><button type="button" className="link" onClick={() => setSelected(airport.iata)}>{airport.iata}</button> {airport.name}</td>
              <td>{percent(airport.risk)}</td>
              <td>{airport.crews}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
