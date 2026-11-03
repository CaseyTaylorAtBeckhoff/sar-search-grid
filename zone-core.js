/* Split a drawn search area into rectangular zones, each defined by four corners.
 *
 * makeZones(area, opts) -> { zones, areaM2, coveredM2, coverage, rows, cols, angle, warnings } | { error }
 *   area: [{lat, lon}, ...] outline, 3 or more points, in order around the area
 *   opts: { w, h }       zone size in metres (w across, h up the grid); default 1000 x 1000
 *         angle          direction of the grid's "up" side, degrees clockwise from north (default 0)
 *         minPct         leave out zones with less than this % of their own area inside the area (default 5)
 *         fewest         shift the grid to use as few zones as possible (default: centred on the area)
 *   zone: { label, row, col, corners: [NW, NE, SE, SW] (in the grid's frame), center, overlap (0..1 of the zone), insideM2 }
 *
 * Works in browsers and in Node (tests).
 */
(function (root) {
  'use strict';

  const R = 6371008.8;
  const MAX_CELLS = 6000;

  function projector(ref) {
    const ky = R * Math.PI / 180, kx = Math.cos(ref.lat * Math.PI / 180) * ky;
    return {
      fwd: p => ({ x: (p.lon - ref.lon) * kx, y: (p.lat - ref.lat) * ky }),
      inv: q => ({ lat: ref.lat + q.y / ky, lon: ref.lon + q.x / kx })
    };
  }

  function polyArea(pts) {
    let a = 0;
    for (let i = 0, j = pts.length - 1; i < pts.length; j = i++) a += (pts[j].x + pts[i].x) * (pts[j].y - pts[i].y);
    return Math.abs(a) / 2;
  }

  function segCross(a, b, c, d) {
    const o = (p, q, r) => Math.sign((q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x));
    return o(a, b, c) * o(a, b, d) < 0 && o(c, d, a) * o(c, d, b) < 0;
  }
  // True when two edges that don't share a corner cross each other.
  function selfCrossing(pts) {
    const n = pts.length;
    for (let i = 0; i < n; i++) for (let j = i + 2; j < n; j++) {
      if (i === 0 && j === n - 1) continue;
      if (segCross(pts[i], pts[(i + 1) % n], pts[j], pts[(j + 1) % n])) return true;
    }
    return false;
  }

  // Sutherland-Hodgman clip of any polygon against an axis-aligned box; the area of the
  // result is the overlap even when the polygon is concave.
  function clipBox(pts, x0, x1, y0, y1) {
    let out = pts;
    const edges = [
      [p => p.x >= x0, (a, b) => ({ x: x0, y: a.y + (b.y - a.y) * (x0 - a.x) / (b.x - a.x) })],
      [p => p.x <= x1, (a, b) => ({ x: x1, y: a.y + (b.y - a.y) * (x1 - a.x) / (b.x - a.x) })],
      [p => p.y >= y0, (a, b) => ({ x: a.x + (b.x - a.x) * (y0 - a.y) / (b.y - a.y), y: y0 })],
      [p => p.y <= y1, (a, b) => ({ x: a.x + (b.x - a.x) * (y1 - a.y) / (b.y - a.y), y: y1 })]
    ];
    for (const [inside, cut] of edges) {
      const inp = out;
      out = [];
      if (!inp.length) break;
      for (let i = 0; i < inp.length; i++) {
        const cur = inp[i], prev = inp[(i + inp.length - 1) % inp.length];
        const ci = inside(cur), pi = inside(prev);
        if (ci) { if (!pi) out.push(cut(prev, cur)); out.push(cur); }
        else if (pi) out.push(cut(prev, cur));
      }
    }
    return out;
  }

  const normAngle = a => { a = ((a % 360) + 360) % 360; return a > 180 ? a - 360 : a; };

  // Grid direction that lines up with the area's longest side, kept within 45° of north.
  function longestSideAngle(area) {
    const proj = projector(centroidLL(area)), xy = area.map(proj.fwd);
    let best = -1, brg = 0;
    for (let i = 0; i < xy.length; i++) {
      const a = xy[i], b = xy[(i + 1) % xy.length], L = Math.hypot(b.x - a.x, b.y - a.y);
      if (L > best) { best = L; brg = Math.atan2(b.x - a.x, b.y - a.y) * 180 / Math.PI; }
    }
    return ((brg + 45) % 90 + 90) % 90 - 45;
  }

  function centroidLL(pts) {
    return { lat: pts.reduce((s, p) => s + p.lat, 0) / pts.length, lon: pts.reduce((s, p) => s + p.lon, 0) / pts.length };
  }

  // Row labels A..Z, AA, AB... from the top; columns 1, 2... from the left.
  function rowLabel(i) {
    let s = '';
    i++;
    while (i > 0) { const m = (i - 1) % 26; s = String.fromCharCode(65 + m) + s; i = Math.floor((i - 1) / 26); }
    return s;
  }

  function makeZones(area, opts) {
    opts = opts || {};
    const w = opts.w > 0 ? opts.w : 1000, h = opts.h > 0 ? opts.h : 1000;
    const minFrac = Math.max(0, Math.min(100, opts.minPct === undefined ? 5 : opts.minPct)) / 100;
    const angle = normAngle(opts.angle || 0);
    if (!area || area.length < 3) return { error: 'Draw at least 3 points around the area.' };

    const ref = centroidLL(area), proj = projector(ref);
    const xy = area.map(proj.fwd);
    if (selfCrossing(xy)) return { error: 'The outline crosses itself. Move or remove a point so the sides go around the area without crossing.' };
    const areaM2 = polyArea(xy);
    if (areaM2 < 1) return { error: 'The area is too small. Spread the points out.' };

    // Into the grid's frame: v points "up" (the angle), u to its right.
    const t = angle * Math.PI / 180, c = Math.cos(t), s = Math.sin(t);
    const uv = xy.map(p => ({ x: p.x * c - p.y * s, y: p.x * s + p.y * c }));
    const toLL = (u, v) => proj.inv({ x: u * c + v * s, y: -u * s + v * c });
    const umin = Math.min(...uv.map(p => p.x)), umax = Math.max(...uv.map(p => p.x));
    const vmin = Math.min(...uv.map(p => p.y)), vmax = Math.max(...uv.map(p => p.y));

    // An overhang of up to 2 m per km (rounding in pasted coordinates, at least 0.5 m) doesn't add a row or column.
    const eu = Math.max(0.5, 0.002 * w) / w, ev = Math.max(0.5, 0.002 * h) / h;
    const layout = (u0, vTop) => {
      const cols = Math.max(1, Math.ceil((umax - u0) / w - eu)), rows = Math.max(1, Math.ceil((vTop - vmin) / h - ev));
      return { u0, vTop, cols, rows };
    };
    const cellsOf = L => {
      const cells = [];
      for (let r = 0; r < L.rows; r++) for (let k = 0; k < L.cols; k++) {
        const x0 = L.u0 + k * w, x1 = x0 + w, y1 = L.vTop - r * h, y0 = y1 - h;
        if (x1 < umin || x0 > umax || y1 < vmin || y0 > vmax) continue;
        const clip = clipBox(uv, x0, x1, y0, y1);
        const ins = clip.length >= 3 ? polyArea(clip) : 0;
        if (ins > 0.5) cells.push({ r, k, x0, x1, y0, y1, ins });
      }
      return cells;
    };

    // Centred on the area, or shifted to need the fewest zones.
    const nc = Math.max(1, Math.ceil((umax - umin) / w - eu)), nr = Math.max(1, Math.ceil((vmax - vmin) / h - ev));
    if (nc * nr > MAX_CELLS) {
      return { error: `That would be about ${(nc * nr).toLocaleString()} zones. Use bigger zones or a smaller area (up to ${MAX_CELLS.toLocaleString()}).` };
    }
    let L = layout((umin + umax) / 2 - nc * w / 2, (vmin + vmax) / 2 + nr * h / 2);
    let cells = cellsOf(L);
    const warnings = [];
    if (opts.fewest && nc * nr > 1500) warnings.push('Too many zones to search for the fewest; the grid is centred on the area.');
    else if (opts.fewest) {
      // Try 12 x 12 shifts of the grid; keep the centred grid unless a shift needs fewer zones.
      const steps = 12, centred = L;
      let best = { n: cells.length, L, cells, d: 0 };
      for (let i = 0; i < steps; i++) for (let j = 0; j < steps; j++) {
        const Lt = layout(umin - w * i / steps, vmax + h * j / steps);
        const ct = cellsOf(Lt);
        const d = Math.abs(Lt.u0 - centred.u0) + Math.abs(Lt.vTop - centred.vTop);
        if (ct.length < best.n || (ct.length === best.n && d < best.d)) best = { n: ct.length, L: Lt, cells: ct, d };
      }
      L = best.L; cells = best.cells;
    }

    let kept = cells.filter(cl => cl.ins / (w * h) >= minFrac);
    if (!kept.length) {
      kept = cells;
      warnings.push('Every zone is mostly outside the area, so all zones that touch it are kept.');
    }
    // Re-number so labels start at A1 for the top-left zone that is kept.
    const r0 = Math.min(...kept.map(cl => cl.r)), k0 = Math.min(...kept.map(cl => cl.k));
    const zones = kept.map(cl => {
      const corners = [toLL(cl.x0, cl.y1), toLL(cl.x1, cl.y1), toLL(cl.x1, cl.y0), toLL(cl.x0, cl.y0)];
      return {
        label: rowLabel(cl.r - r0) + (cl.k - k0 + 1), row: cl.r - r0, col: cl.k - k0,
        corners, center: toLL((cl.x0 + cl.x1) / 2, (cl.y0 + cl.y1) / 2),
        overlap: Math.min(1, cl.ins / (w * h)), insideM2: cl.ins
      };
    });
    const coveredM2 = kept.reduce((sum, cl) => sum + cl.ins, 0);
    const left = cells.length - kept.length;
    if (left && kept !== cells) warnings.push(`${left} zone${left === 1 ? '' : 's'} with less than ${Math.round(minFrac * 100)}% inside the area left out.`);
    return {
      zones, areaM2, coveredM2, coverage: Math.min(1, coveredM2 / areaM2), left,
      rows: Math.max(...kept.map(cl => cl.r)) - r0 + 1, cols: Math.max(...kept.map(cl => cl.k)) - k0 + 1,
      angle, w, h, warnings
    };
  }

  // ---------- Exports ----------
  const xmlEsc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const CORNER = ['NW', 'NE', 'SE', 'SW'];
  function ddm(v, isLat) {
    const hemi = isLat ? (v < 0 ? 'S' : 'N') : (v < 0 ? 'W' : 'E');
    const a = Math.abs(v);
    let d = Math.floor(a), m = (a - d) * 60;
    if (m >= 59.9995) { d++; m = 0; }
    return `${hemi}${String(d).padStart(isLat ? 2 : 3, '0')} ${m.toFixed(3).padStart(6, '0')}`;
  }
  const zname = (z, prefix) => (prefix ? prefix + '-' : '') + z.label;
  const sizeText = res => res.w === res.h ? `${fmtM(res.w)} zones` : `${fmtM(res.w)} x ${fmtM(res.h)} zones`;
  const fmtM = m => m >= 1000 ? (m / 1000).toFixed(m % 1000 ? 2 : 0).replace(/\.?0+$/, '') + ' km' : Math.round(m) + ' m';

  function zonesToKML(res, area, o) {
    o = o || {};
    const name = o.name || 'Search zones', prefix = o.prefix || '';
    const coord = p => `${p.lon.toFixed(7)},${p.lat.toFixed(7)},0`;
    const ring = pts => pts.concat([pts[0]]).map(coord).join(' ');
    const out = ['<?xml version="1.0" encoding="UTF-8"?>',
      '<kml xmlns="http://www.opengis.net/kml/2.2"><Document>',
      `<name>${xmlEsc(name)}</name>`,
      `<description>${xmlEsc(`${res.zones.length} ${sizeText(res)}, grid ${res.angle ? res.angle.toFixed(0) + '° from north' : 'north-up'}. Zones cover ${(res.coverage * 100).toFixed(1)}% of the area.`)}</description>`,
      '<Style id="area"><LineStyle><color>ff0000ff</color><width>3</width></LineStyle><PolyStyle><fill>0</fill></PolyStyle></Style>',
      '<Style id="zone"><LineStyle><color>ff00a5ff</color><width>2</width></LineStyle><PolyStyle><color>2000a5ff</color></PolyStyle></Style>',
      `<Placemark><name>${xmlEsc(name)} area</name><styleUrl>#area</styleUrl><Polygon><outerBoundaryIs><LinearRing><coordinates>${ring(area)}</coordinates></LinearRing></outerBoundaryIs></Polygon></Placemark>`,
      '<Folder><name>Zones</name>'];
    res.zones.forEach(z => {
      const desc = z.corners.map((p, i) => `${CORNER[i]} ${ddm(p.lat, true)} ${ddm(p.lon, false)}`).join('\n') + `\n${Math.round(z.overlap * 100)}% inside the area`;
      out.push(`<Placemark><name>${xmlEsc(zname(z, prefix))}</name><description>${xmlEsc(desc)}</description><styleUrl>#zone</styleUrl>` +
        `<Polygon><outerBoundaryIs><LinearRing><coordinates>${ring(z.corners)}</coordinates></LinearRing></outerBoundaryIs></Polygon></Placemark>`);
    });
    out.push('</Folder></Document></kml>', '');
    return out.join('\n');
  }

  // Each zone as a closed route of its corners, plus a waypoint at its centre for the label.
  function zonesToGPX(res, area, o) {
    o = o || {};
    const name = o.name || 'Search zones', prefix = o.prefix || '';
    const pt = (tag, p, nm) => `<${tag} lat="${p.lat.toFixed(7)}" lon="${p.lon.toFixed(7)}"><name>${xmlEsc(nm)}</name></${tag}>`;
    const out = ['<?xml version="1.0" encoding="UTF-8"?>',
      '<gpx version="1.1" creator="Sidescan Search Grid" xmlns="http://www.topografix.com/GPX/1/1">',
      `  <metadata><name>${xmlEsc(name)}</name><desc>${xmlEsc(`${res.zones.length} ${sizeText(res)}`)}</desc></metadata>`];
    res.zones.forEach(z => out.push('  ' + pt('wpt', z.center, zname(z, prefix))));
    out.push(`  <rte><name>${xmlEsc(name)} area</name>${area.concat([area[0]]).map((p, i) => pt('rtept', p, `AREA${i % area.length + 1}`)).join('')}</rte>`);
    res.zones.forEach(z => {
      const nm = zname(z, prefix);
      out.push(`  <rte><name>${xmlEsc(nm)}</name>${z.corners.concat([z.corners[0]]).map((p, i) => pt('rtept', p, `${nm} ${CORNER[i % 4]}`)).join('')}</rte>`);
    });
    out.push('</gpx>', '');
    return out.join('\n');
  }

  function zonesToCSV(res, o) {
    o = o || {};
    const rows = ['zone,corner,lat,lon,lat_ddm,lon_ddm,inside_pct'];
    res.zones.forEach(z => z.corners.forEach((p, i) => rows.push([zname(z, o.prefix), CORNER[i], p.lat.toFixed(7), p.lon.toFixed(7),
      ddm(p.lat, true), ddm(p.lon, false), Math.round(z.overlap * 100)].join(','))));
    return rows.join('\n') + '\n';
  }

  const api = { makeZones, longestSideAngle, polyArea, selfCrossing, clipBox, rowLabel, projector, zonesToKML, zonesToGPX, zonesToCSV, ddm, CORNER, MAX_CELLS };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.ZoneCore = api;
})(typeof window !== 'undefined' ? window : globalThis);
