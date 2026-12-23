// Author: Animesh Kumar Dubey
// Positions of the airports in the simulated network, from OurAirports (public domain), rounded.

export interface Airport {
  iata: string;
  name: string;
  lon: number;
  lat: number;
  hub?: boolean;
}

export const AIRPORTS: readonly Airport[] = [
  { iata: 'ATL', name: 'Atlanta', lon: -84.428, lat: 33.641, hub: true },
  { iata: 'ORD', name: 'Chicago O’Hare', lon: -87.907, lat: 41.974, hub: true },
  { iata: 'DFW', name: 'Dallas/Fort Worth', lon: -97.04, lat: 32.9, hub: true },
  { iata: 'BOS', name: 'Boston', lon: -71.01, lat: 42.366 },
  { iata: 'LGA', name: 'New York LaGuardia', lon: -73.874, lat: 40.777 },
  { iata: 'JFK', name: 'New York JFK', lon: -73.778, lat: 40.641 },
  { iata: 'EWR', name: 'Newark', lon: -74.175, lat: 40.69 },
  { iata: 'DCA', name: 'Washington National', lon: -77.04, lat: 38.851 },
  { iata: 'PHL', name: 'Philadelphia', lon: -75.242, lat: 39.874 },
  { iata: 'MIA', name: 'Miami', lon: -80.287, lat: 25.796 },
  { iata: 'MCO', name: 'Orlando', lon: -81.308, lat: 28.431 },
  { iata: 'TPA', name: 'Tampa', lon: -82.533, lat: 27.976 },
  { iata: 'CLT', name: 'Charlotte', lon: -80.947, lat: 35.214 },
  { iata: 'DTW', name: 'Detroit', lon: -83.355, lat: 42.216 },
  { iata: 'MSP', name: 'Minneapolis', lon: -93.222, lat: 44.885 },
  { iata: 'STL', name: 'St. Louis', lon: -90.37, lat: 38.749 },
  { iata: 'MCI', name: 'Kansas City', lon: -94.714, lat: 39.298 },
  { iata: 'DEN', name: 'Denver', lon: -104.674, lat: 39.856 },
  { iata: 'PHX', name: 'Phoenix', lon: -112.012, lat: 33.434 },
  { iata: 'LAS', name: 'Las Vegas', lon: -115.154, lat: 36.084 },
  { iata: 'IAH', name: 'Houston', lon: -95.337, lat: 29.99 },
  { iata: 'MSY', name: 'New Orleans', lon: -90.258, lat: 29.993 },
  { iata: 'BNA', name: 'Nashville', lon: -86.677, lat: 36.126 },
  { iata: 'RDU', name: 'Raleigh-Durham', lon: -78.788, lat: 35.88 },
  { iata: 'PIT', name: 'Pittsburgh', lon: -80.233, lat: 40.492 },
  { iata: 'CLE', name: 'Cleveland', lon: -81.85, lat: 41.412 },
  { iata: 'IND', name: 'Indianapolis', lon: -86.294, lat: 39.717 },
  { iata: 'LAX', name: 'Los Angeles', lon: -118.409, lat: 33.942 },
  { iata: 'SFO', name: 'San Francisco', lon: -122.379, lat: 37.621 },
  { iata: 'SEA', name: 'Seattle', lon: -122.309, lat: 47.45 },
];

export const AIRPORT_BY_CODE: ReadonlyMap<string, Airport> = new Map(AIRPORTS.map((airport) => [airport.iata, airport]));
