// Author: Animesh Kumar Dubey
// The few GeoJSON types the map needs, so the console carries no GeoJSON type package.

export interface Polygon {
  type: 'Polygon';
  coordinates: [number, number][][];
}

export interface Feature<G> {
  type: 'Feature';
  properties: Record<string, unknown>;
  geometry: G;
}
