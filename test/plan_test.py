"""Browser checks for the Plan page (draw an area, split it into zones), served over HTTP as
GitHub Pages would. Run: python test/plan_test.py   (env: VERBOSE=1, ONLY=desktop,phone)
"""
import asyncio, functools, http.server, io, json, math, os, re, subprocess, sys, threading, zipfile
from pathlib import Path
from playwright.async_api import async_playwright

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent / 'dist'
OUT = HERE.parent / 'test-output'
OUT.mkdir(exist_ok=True)
WORK = OUT / 'plan-files'
WORK.mkdir(exist_ok=True)

class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass
srv = http.server.ThreadingHTTPServer(('127.0.0.1', 8777), functools.partial(Quiet, directory=str(ROOT)))
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = 'http://127.0.0.1:8777/'

PROFILES = {
    'phone': dict(viewport={'width': 390, 'height': 844}, device_scale_factor=3, is_mobile=True, has_touch=True, color_scheme='dark'),
    'small-phone': dict(viewport={'width': 320, 'height': 640}, device_scale_factor=2, is_mobile=True, has_touch=True),
    'tablet': dict(viewport={'width': 820, 'height': 1180}, device_scale_factor=2, is_mobile=True, has_touch=True),
    'desktop': dict(viewport={'width': 1366, 'height': 900}),
}
GPS_SHIM = (HERE / 'navigate_test.py').read_text().split('GPS_SHIM = """')[1].split('"""')[0]

# A 3 km x 2 km rectangle centred on REF (corners average to REF, as the zone maths assumes).
REF = (41.2, -112.2)
KY = 6371008.8 * math.pi / 180
KX = KY * math.cos(math.radians(REF[0]))
def ll(x, y): return (REF[0] + y / KY, REF[1] + x / KX)
RECT = [ll(-1500, -1000), ll(1500, -1000), ll(1500, 1000), ll(-1500, 1000)]
RECT_TXT = '\n'.join(f'{a:.7f}, {b:.7f}' for a, b in RECT)
L_SHAPE = [ll(x - 1000, y - 1000) for x, y in [(0, 0), (3000, 0), (3000, 1000), (1000, 1000), (1000, 3000), (0, 3000)]]
(WORK / 'area.kml').write_text('<?xml version="1.0"?><kml xmlns="http://www.opengis.net/kml/2.2"><Document><Placemark><name>Willard Bay</name>'
    '<Polygon><outerBoundaryIs><LinearRing><coordinates>' + ' '.join(f'{b},{a},0' for a, b in L_SHAPE + [L_SHAPE[0]]) +
    '</coordinates></LinearRing></outerBoundaryIs></Polygon></Placemark></Document></kml>')
buf = io.BytesIO()
with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
    z.writestr('doc.kml', (WORK / 'area.kml').read_text())
(WORK / 'area.kmz').write_bytes(buf.getvalue())
(WORK / 'Hit3.gpx').write_text((HERE / 'fixtures' / 'foursided-c.gpx').read_text())

results = []
def check(profile, name, ok, detail=''):
    results.append((profile, name, bool(ok), detail))
    if os.environ.get('VERBOSE'):
        print(('PASS ' if ok else 'FAIL ') + profile + ': ' + name + ('' if ok else '  ' + str(detail)), flush=True)


async def run_profile(b, name, opts):
    ctx = await b.new_context(accept_downloads=True, **opts)
    await ctx.add_init_script(GPS_SHIM)
    if name == 'desktop':
        await ctx.grant_permissions(['clipboard-read', 'clipboard-write'])
    await ctx.route('https://basemap.nationalmap.gov/**', lambda r: r.abort())
    await ctx.route('https://fonts.googleapis.com/**', lambda r: r.abort())
    pg = await ctx.new_page()
    pg.set_default_timeout(15000)
    errs = []
    pg.on('pageerror', lambda e: errs.append(str(e)))
    vw = opts['viewport']
    text = lambda sel: pg.inner_text(sel)
    cdp = await ctx.new_cdp_session(pg) if opts.get('has_touch') else None

    async def tap(x, y):
        if cdp:
            await cdp.send('Input.dispatchTouchEvent', {'type': 'touchStart', 'touchPoints': [{'x': x, 'y': y, 'id': 0}]})
            await cdp.send('Input.dispatchTouchEvent', {'type': 'touchEnd', 'touchPoints': []})
        else:
            await pg.mouse.click(x, y)
        await pg.wait_for_timeout(40)
    async def center_of(sel):
        bb = await pg.locator(sel).first.bounding_box()
        return bb['x'] + bb['width'] / 2, bb['y'] + bb['height'] / 2
    async def npoints(): return await pg.locator('#plan-map .pl-v').count()

    await pg.goto(BASE + 'plan.html')
    await pg.wait_for_selector('#p-area:not([hidden])')
    check(name, 'opens on the area step with drawing instructions', 'first point' in await text('#area-msg') and await pg.is_disabled('#to-zones'))
    check(name, 'three tabs, Plan current', await pg.locator('.appnav a').count() == 3 and 'Plan' in await text('.appnav a[aria-current="page"]'))
    check(name, 'no sideways scroll, page does not scroll', await pg.evaluate('document.documentElement.scrollWidth') <= vw['width']
          and await pg.evaluate('document.scrollingElement.scrollHeight') <= vw['height'] + 1)
    tb = await pg.locator('.topbar').bounding_box()
    check(name, 'tabs fit on one row', tb['height'] < 64, tb['height'])

    # ---------- Drawing by tapping ----------
    mb = await pg.locator('#plan-map').bounding_box()
    P = lambda fx, fy: (mb['x'] + mb['width'] * fx, mb['y'] + mb['height'] * fy)
    for fx, fy in [(0.35, 0.3), (0.75, 0.3), (0.75, 0.7), (0.35, 0.7)]:
        await tap(*P(fx, fy))
    check(name, 'tapping places points', await npoints() == 4 and '4 points' in await text('#area-sum'), await text('#area-sum'))
    check(name, 'zones worked out as you draw', not await pg.is_disabled('#to-zones') and re.search(r'\d+ zones? of 1 km', await text('#to-zones-desc')) is not None, await text('#to-zones-desc'))
    v2 = await center_of('#plan-map .pl-v >> nth=1')
    await tap(*v2)
    check(name, 'tapping a point selects it', 'Point 2 selected' in await text('#area-msg') and not await pg.is_disabled('#a-del'))
    await tap(*P(0.8, 0.22))
    check(name, 'the next tap moves it', 'Moved point 2' in await text('#area-status') and await npoints() == 4)
    a, c = await center_of('#plan-map .pl-v >> nth=2'), await center_of('#plan-map .pl-v >> nth=3')
    await tap((a[0] + c[0]) / 2, (a[1] + c[1]) / 2)
    check(name, 'tapping on a side adds a point there', await npoints() == 5 and 'between points 3 and 4' in await text('#area-status'), await text('#area-status'))
    await pg.click('#a-undo')
    check(name, 'Undo removes it', await npoints() == 4)
    await tap(*(await center_of('#plan-map .pl-v >> nth=0'))); await pg.click('#a-del')
    check(name, 'Delete point', await npoints() == 3 and 'Deleted point 1' in await text('#area-status'))
    await pg.click('#a-clear')
    check(name, 'Clear, then Undo brings it back', await npoints() == 0)
    await pg.click('#a-undo')
    check(name, '...back', await npoints() == 3)

    # ---------- Paste ----------
    await pg.click('#paste-open')
    bow = '\n'.join(f'{a:.7f}, {b:.7f}' for a, b in [RECT[0], RECT[2], RECT[1], RECT[3]])
    await pg.fill('#paste-box', bow)
    check(name, 'a crossing outline is flagged', 'crosses itself' in await text('#area-sum') and await pg.is_disabled('#to-zones'))
    await pg.fill('#paste-box', RECT_TXT)
    check(name, 'pasting 4 points sets the area', 'Area set from 4 pasted points' in await text('#area-status')
          and re.search(r'6(\.00)? km²', await text('#area-sum')) is not None, await text('#area-sum'))
    check(name, '3 x 2 km at 1 km: 6 zones', '6 zones of 1 km' in await text('#to-zones-desc'), await text('#to-zones-desc'))
    await pg.click('#paste-open')

    # ---------- Zones ----------
    await pg.click('#to-zones'); await pg.wait_for_selector('#p-zones:not([hidden])')
    check(name, 'zones step: count, size, grid, coverage', await text('#z-count') == '6 zones' and '2 × 3 grid' in await text('#z-desc')
          and 'cover 100%' in await text('#z-desc'), await text('#z-count') + ' ' + await text('#z-desc'))
    chips = await pg.eval_on_selector_all('#z-chips button', 'bs => bs.map(b => b.textContent)')
    check(name, 'zone list A1..B3', chips == ['A1', 'A2', 'A3', 'B1', 'B2', 'B3'], chips)
    check(name, 'zones drawn on the map', await pg.locator('#plan-map .pl-zone').count() == 6 and await npoints() == 0)
    await pg.fill('#z-w', '0.5'); await pg.fill('#z-h', '0.5')
    check(name, 'zone size 0.5 km: 24 zones', await text('#z-count') == '24 zones', await text('#z-count'))
    await pg.select_option('#z-units', 'm')
    check(name, 'units switch keeps the size', await pg.input_value('#z-w') == '500' and await text('#z-count') == '24 zones')
    await pg.fill('#z-w', '1000'); await pg.fill('#z-h', '2000')
    check(name, 'width and length can differ', await text('#z-count') == '3 zones' and '1000 × 2000 m' in await text('#z-desc'), await text('#z-desc'))
    await pg.fill('#z-h', '1000'); await pg.select_option('#z-units', 'km')
    await pg.click('[data-dir="custom"]'); await pg.fill('#z-angle', '30')
    n30 = await text('#z-count')
    check(name, 'custom grid direction', await pg.is_visible('#z-angle') and n30 not in ('6 zones', '–') and '30° from north' in await text('#size-hint'), n30)
    await pg.click('[data-dir="long"]')
    check(name, 'along the longest side (east-west here) = north-up', await text('#z-count') == '6 zones' and not await pg.is_visible('#z-angle'))
    await pg.click('[data-dir="north"]')
    await pg.check('#z-fewest')
    check(name, 'fewest-zones option', await text('#z-count') == '6 zones')
    await pg.uncheck('#z-fewest')
    await pg.fill('#z-prefix', 'WB'); await pg.fill('#z-name', 'Willard Bay test')
    check(name, 'zone prefix shows in the list', (await pg.eval_on_selector('#z-chips button', 'b => b.textContent')) == 'WB-A1')

    # Tap zone B2 on the map
    await pg.click('#pl-fit') if not await pg.is_disabled('#pl-fit') else None
    await pg.wait_for_timeout(200)
    await tap(*(await center_of('#plan-map .pl-zone[data-z="B2"]')))
    check(name, 'tapping a zone shows its corners', await pg.is_visible('#zone-card') and await text('#zc-title') == 'Zone WB-B2'
          and await pg.locator('#zc-corners dt').count() == 4 and 'All of this zone' in await text('#zc-inside'))
    check(name, 'selected zone highlighted on the map and in the list', await pg.locator('#plan-map .pl-zone.sel').count() == 1
          and await pg.get_attribute('#z-chips button[data-z="B2"]', 'aria-pressed') == 'true')
    await pg.click('#z-chips button[data-z="A1"]')
    check(name, 'choosing from the list works too', await text('#zc-title') == 'Zone WB-A1')
    await pg.click('#z-chips button[data-z="B2"]')

    # Exports
    saved = {}
    for kind in ('kml', 'gpx', 'csv'):
        async with pg.expect_download() as dl:
            await pg.click(f'#x-{kind}')
        d = await dl.value
        path = WORK / f'{name}.{kind}'
        await d.save_as(str(path))
        saved[kind] = (d.suggested_filename, path)
    kml = saved['kml'][1].read_text()
    check(name, 'KML: area and 6 named zone polygons', saved['kml'][0] == 'Willard_Bay_test-zones.kml' and kml.count('<Polygon>') == 7 and '<name>WB-B3</name>' in kml)
    gp = subprocess.run(['gpsbabel', '-r', '-i', 'gpx', '-f', str(saved['gpx'][1]), '-o', 'unicsv', '-F', '-'], capture_output=True, text=True)
    check(name, 'GPX: GPSBabel reads 7 routes (area + zones)', gp.returncode == 0 and len(gp.stdout.strip().splitlines()) - 1 == 5 + 6 * 5)
    csv = saved['csv'][1].read_text().strip().splitlines()
    check(name, 'CSV: 24 corner rows', len(csv) == 25 and csv[1].startswith('WB-A1,NW,'))

    # Copy corners (desktop has clipboard access in the test browser)
    await pg.click('#zc-copy')
    await pg.wait_for_function("document.getElementById('zc-status').textContent.length > 0")
    copied = await pg.evaluate('navigator.clipboard.readText().catch(() => "")') if name == 'desktop' else ''
    check(name, 'Copy corners', 'copied' in (await text('#zc-status')).lower() or "Couldn't copy" in await text('#zc-status'), await text('#zc-status'))

    # Remembered after reload
    await pg.reload(); await pg.wait_for_selector('#p-zones:not([hidden])')
    check(name, 'plan remembered after reload (area, size, prefix, selected zone)', await text('#z-count') == '6 zones'
          and await text('#zc-title') == 'Zone WB-B2' and await pg.input_value('#z-name') == 'Willard Bay test')

    # Build grid for the zone
    await pg.click('#zc-build')
    await pg.wait_for_selector('#stats .stat')
    corners = [await pg.input_value(f'#c{i}') for i in range(4)]
    got = [tuple(map(float, c.split(','))) for c in corners]
    want = [ll(-500, -1000), ll(-500, 0), ll(500, 0), ll(500, -1000)]     # B2: SW, NW, NE, SE
    err = max(math.hypot((g[0] - w[0]) * KY, (g[1] - w[1]) * KX) for g, w in zip(got, want))
    check(name, 'Build grid opens with the zone corners (SW, NW, NE, SE)', err < 1.0 and 'Zone' not in pg.url and '#zone' not in pg.url, f'{err:.2f} m {corners}')
    check(name, '...named after the zone', await pg.input_value('#rname') == 'WB-B2' and await pg.input_value('#prefix') == 'WB-B2-'
          and 'zone WB-B2' in await text('#notes'))
    check(name, '...and the grid is built', await pg.locator('#chart .pass').count() > 0)
    if copied:
        await pg.click('#paste-open'); await pg.fill('#paste-box', copied)
        c2 = [tuple((lambda r: (r['lat'], r['lon']))(await pg.evaluate('v => GridUtil.parseCoord(v)', await pg.input_value(f'#c{i}')))) for i in range(4)]
        want2 = [ll(-500, 0), ll(500, 0), ll(500, -1000), ll(-500, -1000)]       # NW, NE, SE, SW
        e2 = max(math.hypot((g[0] - w[0]) * KY, (g[1] - w[1]) * KX) for g, w in zip(c2, want2))
        check(name, 'copied corners paste straight into Build grid', e2 < 2.5, f'{e2:.2f} m')

    # Use the Build grid area, open files
    await pg.goto(BASE + 'plan.html'); await pg.wait_for_selector('#p-zones:not([hidden])')
    await pg.click('#step-area')
    check(name, 'Build grid area offered', await pg.is_visible('#use-grid'))
    await pg.click('#use-grid')
    check(name, '"Use Build grid area" sets the zone corners as the area', await npoints() == 4 and 'from Build grid' in await text('#area-status')
          and re.search(r'1(\.00)? km²', await text('#area-sum')) is not None, await text('#area-sum'))
    await pg.set_input_files('#file-in', str(WORK / 'area.kmz'))
    await pg.wait_for_function("document.getElementById('area-status').textContent.includes('Area from')")
    check(name, 'KMZ with a polygon opens as the area', await npoints() == 6 and 'Willard Bay' in await text('#area-status')
          and re.search(r'5(\.00)? km²', await text('#area-sum')) is not None, await text('#area-status') + ' / ' + await text('#area-sum'))
    await pg.click('#to-zones')
    check(name, 'L-shaped area: 5 zones', await text('#z-count') == '5 zones', await text('#z-count'))
    await pg.click('#step-area')
    await pg.set_input_files('#file-in', str(WORK / 'Hit3.gpx'))
    await pg.wait_for_function("document.getElementById('area-status').textContent.includes('outline around')")
    check(name, 'a route GPX opens as the outline around it', await npoints() == 4, await text('#area-status'))

    # Go to / my location
    await pg.fill('#goto-in', 'N40 45.6 W111 53.4'); await pg.press('#goto-in', 'Enter')
    check(name, 'Go to a typed position', 'Centered on N 40° 45.600' in await text('#area-status'), await text('#area-status'))
    await pg.evaluate('window.__gps.fix(41.36, -112.07, 8)')
    await pg.click('#pl-me'); await pg.wait_for_timeout(100)
    check(name, 'My location centers on the phone', 'your location' in await text('#area-status') and await pg.locator('#plan-map .me').count() == 1)

    await pg.screenshot(path=str(OUT / f'plan-{name}.png'))
    await pg.click('#step-zones'); await pg.wait_for_timeout(200)
    await pg.screenshot(path=str(OUT / f'plan-zones-{name}.png'))
    check(name, 'no sideways scroll on the zones step', await pg.evaluate('document.documentElement.scrollWidth') <= vw['width'])

    # Other pages: three tabs fit
    for page in ('index.html', 'navigate.html'):
        await pg.goto(BASE + page); await pg.wait_for_timeout(300)
        nav = await pg.locator('.appnav').bounding_box()
        check(name, f'{page}: three tabs fit', await pg.locator('.appnav a').count() == 3 and nav['height'] < 56
              and await pg.evaluate('document.documentElement.scrollWidth') <= vw['width'], nav)

    check(name, 'no script errors', not errs, str(errs[:3]))
    await ctx.close()


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch()
        only = os.environ.get('ONLY')
        for name, opts in PROFILES.items():
            if only and name not in only.split(','):
                continue
            await run_profile(b, name, opts)
        await b.close()
    srv.shutdown()
    for prof in [p for p in PROFILES if any(r[0] == p for r in results)]:
        rs = [r for r in results if r[0] == prof]
        print(f'{prof}: {sum(r[2] for r in rs)}/{len(rs)} passed')
        for _, n, ok, d in rs:
            if not ok:
                print(f'  FAIL {n}  {d}')
    print('TOTAL', sum(r[2] for r in results), '/', len(results))
    if not all(r[2] for r in results):
        sys.exit(1)

asyncio.run(main())
