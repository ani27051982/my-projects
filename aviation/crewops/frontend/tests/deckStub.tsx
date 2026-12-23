// Author: Animesh Kumar Dubey
import type { ReactNode } from 'react';

export interface DeckProps {
  layers: { id: string }[];
  getTooltip: (info: { object: unknown }) => string | null;
  onClick: (info: { object: unknown }) => void;
  children?: ReactNode;
}

export const deck: { props?: DeckProps } = {};

function DeckGL(props: DeckProps) {
  // A test double: keeping the last props outside the component is the point.
  // eslint-disable-next-line react-hooks/immutability
  deck.props = props;
  return <div data-testid="deck" data-layers={props.layers.map((layer) => layer.id).join(',')} />;
}

export const deckModule = { default: DeckGL, DeckGL };
