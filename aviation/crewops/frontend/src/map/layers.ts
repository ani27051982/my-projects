// Author: Animesh Kumar Dubey
import { ArcLayer, GeoJsonLayer, ScatterplotLayer, TextLayer } from '@deck.gl/layers';
import type { Layer } from '@deck.gl/core';
import { riskColour, type AirportRisk, type LegArc, type NetworkView } from './network';
import { US_OUTLINE } from './usOutline';

/** The map's layers, from the outline at the bottom to the labels on top. */
export function buildLayers(view: NetworkView, selected?: string): Layer[] {
  return [
    new GeoJsonLayer({
      id: 'outline',
      data: [US_OUTLINE],
      stroked: true,
      filled: true,
      getFillColor: [22, 38, 58, 255],
      getLineColor: [64, 94, 128, 255],
      lineWidthMinPixels: 1,
    }),
    new ArcLayer<LegArc>({
      id: 'legs',
      data: view.arcs,
      pickable: true,
      getSourcePosition: (arc) => [arc.from.lon, arc.from.lat],
      getTargetPosition: (arc) => [arc.to.lon, arc.to.lat],
      getSourceColor: (arc) => [...riskColour(arc.risk), 210],
      getTargetColor: (arc) => [...riskColour(arc.risk), 210],
      getWidth: (arc) => 1.5 + arc.risk * 5,
      greatCircle: true,
    }),
    new ScatterplotLayer<AirportRisk>({
      id: 'airports',
      data: view.airports,
      pickable: true,
      stroked: true,
      getPosition: (airport) => [airport.lon, airport.lat],
      getRadius: (airport) => (airport.hub ? 9 : 6) + airport.crews,
      radiusUnits: 'pixels',
      getFillColor: (airport) => [...riskColour(airport.risk), 235],
      getLineColor: (airport) => (airport.iata === selected ? [255, 255, 255, 255] : [11, 23, 38, 255]),
      lineWidthMinPixels: 1.5,
      updateTriggers: { getLineColor: [selected] },
    }),
    new TextLayer<AirportRisk>({
      id: 'labels',
      data: view.airports.filter((airport) => airport.hub === true || airport.risk > 0),
      getPosition: (airport) => [airport.lon, airport.lat],
      getText: (airport) => airport.iata,
      getSize: 12,
      getColor: [230, 238, 248, 255],
      getPixelOffset: [0, -16],
      fontFamily: 'DM Sans Variable, system-ui, sans-serif',
    }),
  ];
}

/** Hover text for an airport or a leg. */
export function tooltipFor(object: unknown): string | null {
  if (!object || typeof object !== 'object') return null;
  if ('iata' in object) {
    const airport = object as AirportRisk;
    return `${airport.iata} ${airport.name}\nHighest crew risk ${Math.round(airport.risk * 100)}%, ${airport.crews} crews`;
  }
  if ('legId' in object) {
    const arc = object as LegArc;
    return `${arc.from.iata} to ${arc.to.iata} (${arc.legId})\nHighest crew risk ${Math.round(arc.risk * 100)}%`;
  }
  return null;
}
