// Generates host/twig/geo/land.json: a 0.5-degree land/sea bitmask of the
// world, used to draw the Exchange map's dotted continents.
//
// Source: Natural Earth 1:50m land, version 4.1.0 (public domain), as
// redistributed by the world-atlas npm package (ISC). This script is run by
// hand, not at build or run time; the console only reads the generated file.
//
//   npm install --prefix /tmp/geo world-atlas@2 topojson-client@3
//   NODE_PATH=/tmp/geo/node_modules node scripts/gen-land-mask.js
//
// Rasterisation: for every row's centre latitude, intersect it with every
// polygon edge and fill between pairs of crossings (even-odd rule), testing
// each cell's centre longitude. Bits are row-major from 90N/180W, MSB first.
const fs = require('fs');
const path = require('path');
const { feature } = require('topojson-client');
const topo = require('world-atlas/land-50m.json');
const meta = require('world-atlas/package.json');

const RES = 0.5, W = 360 / RES, H = 180 / RES;
const land = feature(topo, topo.objects.land);
const rings = [];
for (const f of land.features || [land]) {
  const g = f.geometry;
  const polys = g.type === 'Polygon' ? [g.coordinates] : g.coordinates;
  for (const p of polys) for (const r of p) rings.push(r);
}
const bits = new Uint8Array((W * H) / 8);
let set = 0;
for (let y = 0; y < H; y++) {
  const lat = 90 - (y + 0.5) * RES, xs = [];
  for (const r of rings) {
    for (let i = 0, j = r.length - 1; i < r.length; j = i++) {
      const [x1, y1] = r[j], [x2, y2] = r[i];
      if ((y1 > lat) !== (y2 > lat)) xs.push(x1 + ((lat - y1) * (x2 - x1)) / (y2 - y1));
    }
  }
  xs.sort((a, b) => a - b);
  for (let k = 0; k + 1 < xs.length; k += 2) {
    const a = Math.max(0, Math.ceil((xs[k] + 180) / RES - 0.5)), b = Math.min(W - 1, Math.floor((xs[k + 1] + 180) / RES - 0.5));
    for (let x = a; x <= b; x++) { const n = y * W + x; bits[n >> 3] |= 0x80 >> (n & 7); set++; }
  }
}
const out = {
  format: 'twig-land-mask', version: 1, resolution_deg: RES, width: W, height: H,
  origin: '90N 180W, row-major, MSB first',
  source: `Natural Earth 1:50m land v4.1.0 (public domain), via world-atlas ${meta.version} (ISC)`,
  land_fraction: +(set / (W * H)).toFixed(4),
  bits: Buffer.from(bits).toString('base64'),
};
const dest = path.join(__dirname, '..', 'host', 'twig', 'geo', 'land.json');
fs.mkdirSync(path.dirname(dest), { recursive: true });
fs.writeFileSync(dest, JSON.stringify(out) + '\n');
console.log(`wrote ${dest}: ${W}x${H}, land ${(100 * out.land_fraction).toFixed(1)} %, ${fs.statSync(dest).size} bytes`);
