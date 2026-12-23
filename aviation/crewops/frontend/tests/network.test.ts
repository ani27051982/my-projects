// Author: Animesh Kumar Dubey
import { describe, expect, it } from 'vitest';
import { sampleBoard } from '../src/api/demo';
import { buildNetwork, originOf, percent, riskColour } from '../src/map/network';

describe('network from the risk board', () => {
  it('reads the origin from a leg id', () => {
    expect(originOf('CX1203-ORD-20260115T1340')).toBe('ORD');
    expect(originOf('garbage')).toBeUndefined();
  });

  it('colours airports by their highest risk and links neighbouring legs', () => {
    const view = buildNetwork(sampleBoard());
    const ord = view.airports.find((a) => a.iata === 'ORD');
    expect(ord?.risk).toBeCloseTo(0.71);
    expect(ord?.crews).toBe(3);
    expect(view.airports.find((a) => a.iata === 'SEA')?.risk).toBe(0);
    const keys = view.arcs.map((arc) => `${arc.from.iata}>${arc.to.iata}`);
    expect(keys).toContain('ORD>LGA');
    expect(keys).toContain('LGA>ORD');
    expect(keys).toContain('DEN>ORD');
    // ORD>LGA appears for two crews; the higher risk wins and arcs are sorted lowest first.
    expect(view.arcs.find((arc) => arc.from.iata === 'ORD' && arc.to.iata === 'LGA')?.risk).toBeCloseTo(0.71);
    expect(view.arcs.at(-1)?.risk).toBeCloseTo(0.71);
  });

  it('skips unknown airports, repeats and an empty board', () => {
    const board = sampleBoard();
    board.items = [{ ...board.items[0]!, leg_ids: ['X1-ZZZ-20260115T1000', 'X2-ORD-20260115T1100', 'X3-ORD-20260115T1300', 'bad'] }];
    const view = buildNetwork(board);
    expect(view.arcs).toHaveLength(0);
    expect(buildNetwork(undefined).airports.every((a) => a.risk === 0)).toBe(true);
  });

  it('blends green, amber and red', () => {
    expect(riskColour(0)).toEqual([46, 196, 132]);
    expect(riskColour(0.15)).toEqual([245, 185, 66]);
    expect(riskColour(0.3)).toEqual([232, 72, 85]);
    expect(riskColour(2)).toEqual([232, 72, 85]);
    expect(riskColour(-1)).toEqual([46, 196, 132]);
    expect(percent(0.456)).toBe('46%');
  });
});
