// Zone planning: splitting an area into rectangular zones, coverage, labels and exports.
const fs = require('fs'), os = require('os'), path = require('path');
const { execFileSync } = require('child_process');
const Z = require('../zone-core.js');
const IO = require('../route-io.js');

let fails = 0;
const ok = (cond, msg) => { console.log((cond ? 'PASS ' : 'FAIL ') + msg); if (!cond) fails++; };

// Build lat/lon outlines from metres east/north. Shapes are moved so their corners average
// to REF, which is where makeZones centres its own projection, so sizes come out exact.
const REF = { lat: 41.2, lon: -112.2 };
const P = Z.projector(REF);
const ll = pts => {
  const mx = pts.reduce((s, p) => s + p[0], 0) / pts.length, my = pts.reduce((s, p) => s + p[1], 0) / pts.length;
  return pts.map(([x, y]) => P.inv({ x: x - mx, y: y - my }));
};
const xOf = p => P.fwd(p).x, yOf = p => P.fwd(p).y;
const distM = (a, b) => { const p = P.fwd(a), q = P.fwd(b); return Math.hypot(q.x - p.x, q.y - p.y); };
const near = (a, b, tol) => Math.abs(a - b) <= tol;

(async () => {
  // 3 km x 2 km rectangle, north-up, 1 km zones: exactly 6 zones, full coverage.
  const rect = ll([[0, 0], [3000, 0], [3000, 2000], [0, 2000]]);
  let r = Z.makeZones(rect);
  ok(!r.error && r.zones.length === 6 && r.rows === 2 && r.cols === 3, `3 x 2 km area, 1 km zones: ${r.zones && r.zones.length} zones (${r.rows} rows x ${r.cols} cols)`);
  ok(near(r.areaM2, 6e6, 6e6 * 0.002) && near(r.coverage, 1, 1e-6), `area ${(r.areaM2 / 1e6).toFixed(3)} km², coverage ${(r.coverage * 100).toFixed(2)}%`);
  ok(r.zones.map(z => z.label).join(' ') === 'A1 A2 A3 B1 B2 B3', `labels row by row from the top-left: ${r.zones.map(z => z.label).join(' ')}`);
  const a1 = r.zones[0];
  ok(near(distM(a1.corners[0], a1.corners[1]), 1000, 0.5) && near(distM(a1.corners[1], a1.corners[2]), 1000, 0.5), 'each zone is 1 km on each side');
  ok(distM(a1.corners[0], rect[3]) < 0.5, 'A1 is the north-west zone; corners start at its NW corner');
  ok(a1.corners[0].lat > a1.corners[3].lat && a1.corners[1].lon > a1.corners[0].lon, 'corner order NW, NE, SE, SW');

  // Zones line up edge to edge with no gaps or overlaps.
  const a2 = r.zones[1], b1 = r.zones[3];
  ok(distM(a1.corners[1], a2.corners[0]) < 0.01 && distM(a1.corners[3], b1.corners[0]) < 0.01, 'neighbouring zones share corners exactly');

  // Custom size: 500 m x 250 m -> 6 x 8 = 48
  r = Z.makeZones(rect, { w: 500, h: 250 });
  ok(r.zones.length === 48 && near(distM(r.zones[0].corners[0], r.zones[0].corners[1]), 500, 0.5) && near(distM(r.zones[0].corners[1], r.zones[0].corners[2]), 250, 0.5),
    `500 x 250 m zones: ${r.zones.length}`);

  // Area not a multiple of the zone size: grid is centred, overhang split evenly.
  const odd = ll([[0, 0], [2500, 0], [2500, 1500], [0, 1500]]);
  r = Z.makeZones(odd, { minPct: 0 });
  const west = xOf(odd[0]) - Math.min(...r.zones.map(z => xOf(z.corners[0]))), east = Math.max(...r.zones.map(z => xOf(z.corners[1]))) - xOf(odd[1]);
  ok(r.zones.length === 6 && near(west, 250, 1) && near(east, 250, 1), `2.5 x 1.5 km: ${r.zones.length} zones, grid centred (overhang ${west.toFixed(0)} m and ${east.toFixed(0)} m)`);

  // Rounding in pasted coordinates: 3000.4 m wide still gives 3 columns (not 4 half-empty ones).
  r = Z.makeZones(ll([[0, 0], [3000.4, 0], [3000.4, 2000.3], [0, 2000.3]]));
  ok(r.zones.length === 6 && r.coverage > 0.9997, `3000.4 x 2000.3 m: ${r.zones.length} zones, ${(r.coverage * 100).toFixed(3)}% covered`);
  r = Z.makeZones(ll([[0, 0], [3010, 0], [3010, 2000], [0, 2000]]));
  ok(r.zones.length === 8 && near(r.coverage, 1, 1e-6), `3010 m wide: ${r.zones.length} zones (a real overhang adds a column)`);

  // An L whose upright is 1.5 km tall: centred on the area the grid needs 5 zones; shifted, 4.
  const Lb = ll([[0, 0], [2000, 0], [2000, 1000], [1000, 1000], [1000, 2500], [0, 2500]]);
  const cen = Z.makeZones(Lb, { minPct: 0 }), few = Z.makeZones(Lb, { minPct: 0, fewest: true });
  ok(cen.zones.length === 5 && few.zones.length === 4 && near(few.coverage, 1, 1e-6) && near(cen.coverage, 1, 1e-6),
    `fewest zones: ${cen.zones.length} centred -> ${few.zones.length} shifted, both covering all of it`);
  // Threshold: the centred grid's zone with 25% inside is left out at 30%, and coverage says what is missed.
  const thr = Z.makeZones(Lb, { minPct: 30 });
  ok(thr.zones.length === 4 && thr.left === 1 && near(thr.coverage, 1 - 0.25 / 3.5, 1e-3) && /left out/.test(thr.warnings.join(' ')),
    `30% threshold: ${thr.zones.length} zones, ${(thr.coverage * 100).toFixed(1)}% covered, "${thr.warnings.join(' ')}"`);
  const dflt = Z.makeZones(Lb);
  ok(dflt.zones.length === 5 && dflt.left === 0 && near(dflt.coverage, 1, 1e-6), 'default (5%) keeps the zone with 25% inside');

  // Concave L-shaped area: the empty corner gets no zone.
  const L = ll([[0, 0], [3000, 0], [3000, 1000], [1000, 1000], [1000, 3000], [0, 3000]]);
  r = Z.makeZones(L);
  ok(r.zones.length === 5 && near(r.coverage, 1, 1e-6), `L-shaped area (5 km²): ${r.zones.length} zones`);
  ok(!r.zones.some(z => z.label === 'A2' || z.label === 'B3'), `no zones in the missing corner: ${r.zones.map(z => z.label).join(' ')}`);

  // Rotation: a 3 x 1 km strip at 30° fits exactly with the grid turned to 30°.
  const t = 30 * Math.PI / 180, rot = ([u, v]) => [u * Math.cos(t) + v * Math.sin(t), -u * Math.sin(t) + v * Math.cos(t)];
  const strip = ll([[0, 0], [3000, 0], [3000, 1000], [0, 1000]].map(([u, v]) => rot([v, u])));   // long side runs 030°
  ok(near(Z.longestSideAngle(strip), 30, 0.5), `longest side direction: ${Z.longestSideAngle(strip).toFixed(1)}°`);
  const north = Z.makeZones(strip), turned = Z.makeZones(strip, { angle: Z.longestSideAngle(strip) });
  ok(turned.zones.length === 3 && north.zones.length > 3 && near(turned.coverage, 1, 1e-6), `30° strip: ${north.zones.length} zones north-up, ${turned.zones.length} lined up with it`);
  const tz = turned.zones[0];
  const brg = Math.atan2(P.fwd(tz.corners[0]).x - P.fwd(tz.corners[3]).x, P.fwd(tz.corners[0]).y - P.fwd(tz.corners[3]).y) * 180 / Math.PI;
  ok(near(brg, 30, 0.1), `rotated zones' SW->NW side runs ${brg.toFixed(1)}°`);
  ok(near(Z.longestSideAngle(ll([[0, 0], [3000, 0], [3000, 500], [0, 500]])), 0, 1e-6), 'east-west longest side keeps the grid north-up');

  // Small area inside one zone: one zone.
  r = Z.makeZones(ll([[100, 100], [300, 100], [200, 300]]));
  ok(r.zones.length === 1 && r.zones[0].label === 'A1', 'small triangle: one zone');
  // Small area across four zones, each with a small share: all kept with a note.
  r = Z.makeZones(ll([[-100, -100], [100, -100], [100, 100], [-100, 100]].map(([x, y]) => [x + 500, y + 500])), { w: 1000, h: 1000, minPct: 5, fewest: false });
  ok(r.zones.length >= 1 && near(r.coverage, 1, 1e-6), `small square: ${r.zones.length} zone(s), all of it covered`);

  // Errors
  ok(/at least 3/.test(Z.makeZones(rect.slice(0, 2)).error || ''), 'two points: asks for 3');
  ok(/crosses itself/.test(Z.makeZones([rect[0], rect[2], rect[1], rect[3]]).error || ''), 'bow-tie outline: says it crosses itself');
  ok(/zones/.test(Z.makeZones(ll([[0, 0], [100000, 0], [100000, 100000], [0, 100000]]), { w: 1000 }).error || ''), '100 x 100 km at 1 km: too many zones, explains');
  ok(Z.rowLabel(0) === 'A' && Z.rowLabel(25) === 'Z' && Z.rowLabel(26) === 'AA' && Z.rowLabel(27) === 'AB', 'row labels A..Z, AA, AB');

  // Speed: 40 x 30 km at 1 km with an irregular 60-point outline.
  const blob = [];
  for (let i = 0; i < 60; i++) { const a = i / 60 * 2 * Math.PI, k = 1 + 0.2 * Math.sin(5 * a); blob.push([20000 * k * Math.cos(a), 15000 * k * Math.sin(a)]); }
  let t0 = Date.now();
  r = Z.makeZones(ll(blob));
  const t1 = Date.now() - t0;
  t0 = Date.now();
  const rf = Z.makeZones(ll(blob), { w: 2000, h: 2000, fewest: true });
  const t2 = Date.now() - t0;
  ok(r.zones.length > 500 && t1 < 400 && t2 < 3000, `irregular 60-point area: ${r.zones.length} zones in ${t1} ms; fewest search (2 km) ${t2} ms`);

  // ---------- Exports ----------
  r = Z.makeZones(rect);
  const kml = Z.zonesToKML(r, rect, { name: 'Willard Bay', prefix: 'WB' });
  const back = await IO.readRouteFile('z.kml', new TextEncoder().encode(kml), async x => x);
  const outlines = back.candidates.filter(c => c.kind === 'outline');
  ok(outlines.length === 7 && outlines.some(c => c.name === 'WB-B3') && outlines.some(c => c.name === 'Willard Bay area'), `KML: area + 6 zone polygons (${outlines.map(c => c.name).join(', ')})`);
  ok(/NW N41 /.test(kml) && /100% inside/.test(kml), 'KML zone descriptions list corners in degrees + minutes');
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'zones-'));
  const gpxPath = path.join(dir, 'z.gpx');
  fs.writeFileSync(gpxPath, Z.zonesToGPX(r, rect, { name: 'Willard Bay', prefix: 'WB' }));
  const rtes = execFileSync('gpsbabel', ['-r', '-i', 'gpx', '-f', gpxPath, '-o', 'unicsv', '-F', '-']).toString().trim().split('\n').length - 1;
  const wpts = execFileSync('gpsbabel', ['-w', '-i', 'gpx', '-f', gpxPath, '-o', 'unicsv', '-F', '-']).toString().trim().split('\n').length - 1;
  ok(rtes === 5 + 6 * 5 && wpts === 6, `GPX read by GPSBabel: ${wpts} zone labels, ${rtes} route points (area + 6 closed zones)`);
  const csv = Z.zonesToCSV(r, { prefix: 'WB' }).trim().split('\n');
  ok(csv.length === 1 + 24 && csv[1].startsWith('WB-A1,NW,') && csv[0] === 'zone,corner,lat,lon,lat_ddm,lon_ddm,inside_pct', `CSV: ${csv.length - 1} corner rows`);

  console.log(fails ? `\n${fails} check(s) failed` : '\nAll checks passed');
  process.exit(fails ? 1 : 0);
})();
