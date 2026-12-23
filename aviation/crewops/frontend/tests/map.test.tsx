// Author: Animesh Kumar Dubey
import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { sampleBoard } from '../src/api/demo';
import { buildLayers, tooltipFor } from '../src/map/layers';
import NetworkMap from '../src/map/NetworkMap';
import { buildNetwork } from '../src/map/network';
import { deck } from './deckStub';

type Accessors = Record<string, (value: unknown) => unknown>;

describe('map layers', () => {
  it('stacks outline, legs, airports and labels with risk colours', () => {
    const view = buildNetwork(sampleBoard());
    const layers = buildLayers(view, 'ORD');
    expect(layers.map((layer) => layer.id)).toEqual(['outline', 'legs', 'airports', 'labels']);
    const legs = layers[1]!.props as unknown as Accessors;
    const arc = view.arcs.at(-1);
    expect(legs.getSourcePosition!(arc)).toEqual([arc!.from.lon, arc!.from.lat]);
    expect(legs.getTargetPosition!(arc)).toEqual([arc!.to.lon, arc!.to.lat]);
    expect(legs.getSourceColor!(arc)).toEqual([232, 72, 85, 210]);
    expect(legs.getTargetColor!(arc)).toEqual([232, 72, 85, 210]);
    expect(legs.getWidth!(arc)).toBeGreaterThan(4);
    const airports = layers[2]!.props as unknown as Accessors;
    const ord = view.airports.find((a) => a.iata === 'ORD');
    const sea = view.airports.find((a) => a.iata === 'SEA');
    expect(airports.getPosition!(ord)).toEqual([ord!.lon, ord!.lat]);
    expect(airports.getRadius!(ord)).toBe(12);
    expect(airports.getRadius!(sea)).toBe(6);
    expect(airports.getFillColor!(sea)).toEqual([46, 196, 132, 235]);
    expect(airports.getLineColor!(ord)).toEqual([255, 255, 255, 255]);
    expect(airports.getLineColor!(sea)).toEqual([11, 23, 38, 255]);
    const labels = layers[3]!.props as unknown as Accessors & { data: { iata: string }[] };
    expect(labels.data.map((a) => a.iata)).toContain('LGA');
    expect(labels.data.map((a) => a.iata)).not.toContain('SEA');
    expect(labels.getText!(ord)).toBe('ORD');
    expect(labels.getPosition!(ord)).toEqual([ord!.lon, ord!.lat]);
  });

  it('describes what the pointer is over', () => {
    const view = buildNetwork(sampleBoard());
    expect(tooltipFor(view.airports[0])).toMatch(/^ATL Atlanta\nHighest crew risk 37%, 2 crews$/);
    expect(tooltipFor(view.arcs.at(-1))).toMatch(/^[A-Z]{3} to [A-Z]{3} \(CX.*\)\nHighest crew risk 71%$/);
    expect(tooltipFor(null)).toBeNull();
    expect(tooltipFor({ other: 1 })).toBeNull();
  });
});

describe('network map', () => {
  it('lists airports at risk and highlights the one picked on the map or in the list', async () => {
    render(<NetworkMap board={sampleBoard()} />);
    expect(screen.getByTestId('deck')).toHaveAttribute('data-layers', 'outline,legs,airports,labels');
    const table = screen.getByRole('table', { name: 'Airports with crew risk' });
    const rows = within(table).getAllByRole('row');
    expect(rows[1]).toHaveTextContent('ORD');
    expect(deck.props?.getTooltip({ object: null })).toBeNull();
    const ord = buildNetwork(sampleBoard()).airports.find((a) => a.iata === 'ORD');
    act(() => deck.props?.onClick({ object: ord }));
    expect(rows[1]).toHaveClass('selected');
    act(() => deck.props?.onClick({ object: undefined }));
    expect(rows[1]).not.toHaveClass('selected');
    await userEvent.click(within(table).getByRole('button', { name: 'LGA' }));
    expect(within(table).getByRole('button', { name: 'LGA' }).closest('tr')).toHaveClass('selected');
  });

  it('says so when nothing is at risk', () => {
    render(<NetworkMap board={undefined} />);
    expect(screen.getByText('No airport has a crew at risk.')).toBeInTheDocument();
  });
});
