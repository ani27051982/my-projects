// Author: Animesh Kumar Dubey
import type { RiskBoard } from '../api/types';
import { AIRPORT_BY_CODE, AIRPORTS, type Airport } from './airports';

export type Rgb = [number, number, number];

export interface AirportRisk extends Airport {
  risk: number;
  crews: number;
}

export interface LegArc {
  from: AirportRisk;
  to: AirportRisk;
  risk: number;
  legId: string;
}

export interface NetworkView {
  airports: AirportRisk[];
  arcs: LegArc[];
}

/** Leg ids look like CX1203-ORD-20260115T1340: flight, origin, scheduled departure. */
export function originOf(legId: string): string | undefined {
  return /-([A-Z]{3})-\d{8}T\d{4}$/.exec(legId)?.[1];
}

/**
 * Builds the map from the risk board alone. A pairing's legs are in order, so the next leg's origin is
 * this leg's destination: every pair of neighbouring legs gives one arc. Each airport and arc keeps the
 * highest risk that touches it.
 */
export function buildNetwork(board: RiskBoard | undefined): NetworkView {
  const airportRisk = new Map<string, { risk: number; crews: Set<string> }>();
  const arcRisk = new Map<string, { from: string; to: string; risk: number; legId: string }>();
  const touch = (code: string, risk: number, crew: string) => {
    const entry = airportRisk.get(code) ?? { risk: 0, crews: new Set<string>() };
    entry.risk = Math.max(entry.risk, risk);
    entry.crews.add(crew);
    airportRisk.set(code, entry);
  };
  for (const item of board?.items ?? []) {
    const origins = item.leg_ids.map((legId) => ({ legId, code: originOf(legId) }));
    origins.forEach(({ code }) => { if (code && AIRPORT_BY_CODE.has(code)) touch(code, item.probability, item.crew_id); });
    for (let index = 0; index + 1 < origins.length; index += 1) {
      const from = origins[index]?.code;
      const to = origins[index + 1]?.code;
      if (!from || !to || from === to || !AIRPORT_BY_CODE.has(from) || !AIRPORT_BY_CODE.has(to)) continue;
      const key = `${from}>${to}`;
      const earlier = arcRisk.get(key);
      if (!earlier || earlier.risk < item.probability) {
        arcRisk.set(key, { from, to, risk: item.probability, legId: origins[index]?.legId ?? '' });
      }
    }
  }
  const airports: AirportRisk[] = AIRPORTS.map((airport) => ({
    ...airport,
    risk: airportRisk.get(airport.iata)?.risk ?? 0,
    crews: airportRisk.get(airport.iata)?.crews.size ?? 0,
  }));
  const byCode = new Map(airports.map((airport) => [airport.iata, airport]));
  const arcs: LegArc[] = [...arcRisk.values()].map((arc) => ({
    from: byCode.get(arc.from) as AirportRisk,
    to: byCode.get(arc.to) as AirportRisk,
    risk: arc.risk,
    legId: arc.legId,
  }));
  return { airports, arcs: arcs.sort((a, b) => a.risk - b.risk) };
}

/** Green below 0.15, amber to 0.3 (the default threshold), red above, blended in between. */
export function riskColour(risk: number): Rgb {
  const clamp = Math.max(0, Math.min(1, risk));
  const green: Rgb = [46, 196, 132];
  const amber: Rgb = [245, 185, 66];
  const red: Rgb = [232, 72, 85];
  const blend = (x: number, y: number, t: number) => Math.round(x + (y - x) * t);
  const mix = (a: Rgb, b: Rgb, t: number): Rgb => [blend(a[0], b[0], t), blend(a[1], b[1], t), blend(a[2], b[2], t)];
  if (clamp <= 0.15) return mix(green, amber, clamp / 0.15);
  if (clamp <= 0.3) return mix(amber, red, (clamp - 0.15) / 0.15);
  return red;
}

export const percent = (value: number): string => `${Math.round(value * 100)}%`;
