"""Saving Hit3.hwr into MATRIX on the SD card, on the Build grid page.

- android / desktop: the browser's folder picker is replaced by an in-memory SD card, so the
  test can check what lands where (MATRIX made, existing files replaced only when asked, ...).
- iphone: no folder picker (as in Safari); the share sheet is faked to capture the file.
- iphone-noshare / other: no picker and no share sheet: plain download with by-hand steps.
Run: python test/sdcard_test.py   (env: VERBOSE=1)
"""
import asyncio, functools, http.server, json, os, subprocess, sys, tempfile, threading
from pathlib import Path
from playwright.async_api import async_playwright

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent / 'dist'
OUT = HERE.parent / 'test-output'
OUT.mkdir(exist_ok=True)

class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass
srv = http.server.ThreadingHTTPServer(('127.0.0.1', 8781), functools.partial(Quiet, directory=str(ROOT)))
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = 'http://127.0.0.1:8781/index.html'
IPHONE_UA = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1'
ANDROID_UA = 'Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/132.0 Mobile Safari/537.36'

# An in-memory SD card standing in for the folder the user picks.
FAKE_CARD = """
(() => {
  class FileH {
    constructor(name, data) { this.kind = 'file'; this.name = name; this._data = data || new Uint8Array(0); this._mtime = Date.now() - 86400000; }
    async getFile() { return new File([this._data], this.name, { lastModified: this._mtime }); }
    async createWritable() {
      const self = this, chunks = [];
      return {
        async write(d) { chunks.push(d instanceof Uint8Array ? d : new Uint8Array(await new Blob([d]).arrayBuffer())); },
        async close() {
          const out = new Uint8Array(chunks.reduce((s, c) => s + c.length, 0)); let o = 0;
          for (const c of chunks) { out.set(c, o); o += c.length; }
          self._data = window.__card.corrupt ? out.slice(1) : out; self._mtime = Date.now();
        }
      };
    }
  }
  class DirH {
    constructor(name) { this.kind = 'directory'; this.name = name; this._kids = new Map(); }
    async *entries() { for (const e of this._kids) yield e; }
    async getDirectoryHandle(name, o) {
      let h = this._kids.get(name);
      if (!h) { if (!(o && o.create)) throw new DOMException('not found', 'NotFoundError'); h = new DirH(name); this._kids.set(name, h); }
      return h;
    }
    async removeEntry(name) {
      if (window.__card.noRemove) throw new DOMException('locked', 'NoModificationAllowedError');
      if (!this._kids.delete(name)) throw new DOMException('not found', 'NotFoundError');
    }
    async getFileHandle(name, o) {
      let h = this._kids.get(name);
      if (!h) { if (!(o && o.create)) throw new DOMException('not found', 'NotFoundError'); h = new FileH(name); this._kids.set(name, h); }
      return h;
    }
  }
  const tree = d => Object.fromEntries([...d._kids].map(([n, h]) => [n, h.kind === 'directory' ? tree(h) : h._data.length]));
  window.__card = {
    mode: 'pick', root: null, corrupt: false, DirH, FileH,
    // spec: {name, kids: {MATRIX: {...}, 'file.ext': bytesLength}}
    make(name, kids) {
      const build = (n, k) => { const d = new DirH(n); for (const [kn, kv] of Object.entries(k || {})) d._kids.set(kn, typeof kv === 'number' ? new FileH(kn, new Uint8Array(kv).fill(7)) : build(kn, kv)); return d; };
      this.root = build(name, kids); return this.root;
    },
    tree() { return tree(this.root); },
    bytes(path) { let h = this.root; for (const p of path.split('/')) h = h._kids.get(p); return Array.from(h._data); },
    mtime(path) { let h = this.root; for (const p of path.split('/')) h = h._kids.get(p); return h._mtime; }
  };
  window.showDirectoryPicker = async () => {
    if (__card.mode === 'cancel') throw new DOMException('cancelled', 'AbortError');
    if (__card.mode === 'deny') throw new DOMException('denied', 'NotAllowedError');
    return __card.root;
  };
})();
"""
NO_PICKER = "delete Window.prototype.showDirectoryPicker; delete window.showDirectoryPicker;"
FAKE_SHARE = """
(() => {
  window.__shared = [];
  window.__shareMode = 'ok';
  Object.defineProperty(navigator, 'canShare', { configurable: true, value: d => !!(d && d.files) });
  Object.defineProperty(navigator, 'share', { configurable: true, value: async d => {
    if (window.__shareMode === 'abort') throw new DOMException('cancelled', 'AbortError');
    for (const f of d.files) window.__shared.push({ name: f.name, size: f.size, type: f.type, bytes: Array.from(new Uint8Array(await f.arrayBuffer())) });
  } });
})();
"""
NO_SHARE = "Object.defineProperty(navigator, 'canShare', { configurable: true, value: undefined }); Object.defineProperty(navigator, 'share', { configurable: true, value: undefined });"

PROFILES = {
    'android': dict(opts=dict(viewport={'width': 412, 'height': 915}, device_scale_factor=2.6, is_mobile=True, has_touch=True, user_agent=ANDROID_UA),
                    scripts=[FAKE_CARD, NO_SHARE], way='card'),
    'desktop': dict(opts=dict(viewport={'width': 1366, 'height': 900}), scripts=[FAKE_CARD, NO_SHARE], way='card'),
    'iphone': dict(opts=dict(viewport={'width': 390, 'height': 844}, device_scale_factor=3, is_mobile=True, has_touch=True, user_agent=IPHONE_UA, color_scheme='dark'),
                   scripts=[NO_PICKER, FAKE_SHARE], way='ios'),
    'small-iphone': dict(opts=dict(viewport={'width': 320, 'height': 640}, device_scale_factor=2, is_mobile=True, has_touch=True, user_agent=IPHONE_UA),
                         scripts=[NO_PICKER, FAKE_SHARE], way='ios'),
    'iphone-noshare': dict(opts=dict(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True, user_agent=IPHONE_UA),
                           scripts=[NO_PICKER, NO_SHARE], way='iosDownload'),
    'other': dict(opts=dict(viewport={'width': 1280, 'height': 900}), scripts=[NO_PICKER, NO_SHARE], way='download'),
}

results = []
def check(profile, name, ok, detail=''):
    results.append((profile, name, bool(ok), detail))
    if os.environ.get('VERBOSE'):
        print(('PASS ' if ok else 'FAIL ') + profile + ': ' + name + ('' if ok else '  ' + str(detail)), flush=True)

def gpsbabel_points(data):
    with tempfile.NamedTemporaryFile(suffix='.hwr', delete=False) as f:
        f.write(bytes(data))
    out = subprocess.run(['gpsbabel', '-r', '-i', 'humminbird', '-f', f.name, '-o', 'unicsv', '-F', '-'], capture_output=True, text=True)
    os.unlink(f.name)
    return len(out.stdout.strip().splitlines()) - 1 if out.returncode == 0 else -1


async def run_profile(b, name, p):
    ctx = await b.new_context(accept_downloads=True, **p['opts'])
    for sc in p['scripts']:
        await ctx.add_init_script(sc)
    await ctx.route('https://basemap.nationalmap.gov/**', lambda r: r.abort())
    await ctx.route('https://fonts.googleapis.com/**', lambda r: r.abort())
    pg = await ctx.new_page()
    pg.set_default_timeout(15000)
    errs = []
    pg.on('pageerror', lambda e: errs.append(str(e)))
    await pg.goto(URL)
    await pg.wait_for_selector('#stats .stat')
    vw = p['opts']['viewport']
    txt = lambda sel: pg.inner_text(sel)
    vis = pg.is_visible
    way = p['way']

    # The guide is always on show, with the folder layout.
    tree = (await txt('#card-guide .tree')).replace('\n', ' ')
    check(name, 'folder guide shows SD card > MATRIX > Hit3.hwr', await vis('#card-guide') and 'SD card' in tree and 'MATRIX' in tree and 'Hit3.hwr' in tree
          and 'this file' in tree, tree)
    steps = await txt('#cg-steps')
    want = {'card': ['Save to SD card', 'card itself', 'Upload Nav Data'],
            'ios': ['Save to Files', 'Locations', 'new-folder', 'Replace', 'Upload Nav Data'],
            'iosDownload': ['Download', 'Save to Files', 'MATRIX'],
            'download': ['Downloads', 'MATRIX', 'Hit3.hwr']}[way]
    check(name, f'steps for this phone ({way})', all(w in steps for w in want), steps)
    check(name, 'warns to keep only one .hwr in MATRIX', 'Only one .hwr file in MATRIX' in await txt('#card-guide .cg-warn') and 'other .hwr' in (await txt('#cg-steps')).replace('another', 'other'))
    check(name, 'no sideways scroll with the guide', await pg.evaluate('document.documentElement.scrollWidth') <= vw['width'])

    if way == 'card':
        check(name, 'Save to SD card offered first; Save Hit3.hwr kept as the other way', await vis('#card-write')
              and await pg.get_attribute('#save-hwr', 'class') == 'secondary' and await vis('#cg-alt')
              and 'Downloads' in await pg.inner_html('#cg-alt-steps'))

        # 1. Empty card: makes MATRIX and writes Hit3.hwr
        await pg.evaluate("__card.make('NO NAME', {})")
        await pg.click('#card-write')
        await pg.wait_for_function("document.getElementById('card-status').textContent.startsWith('Saved')")
        t = await pg.evaluate('__card.tree()')
        st = await txt('#card-status')
        data = await pg.evaluate("__card.bytes('MATRIX/Hit3.hwr')")
        check(name, 'empty card: MATRIX made and Hit3.hwr written', t == {'MATRIX': {'Hit3.hwr': 1288}} and 'NO NAME/MATRIX/Hit3.hwr' in st
              and 'made the MATRIX folder' in st, f'{t} / {st}')
        check(name, 'the file on the card is a valid Humminbird route (GPSBabel reads 32 points)', gpsbabel_points(data) == 32)

        # 2. Saving again: asks before replacing; Cancel leaves it alone
        m0 = await pg.evaluate("__card.mtime('MATRIX/Hit3.hwr')")
        await pg.click('#card-write')
        await pg.wait_for_selector('#card-ask:not([hidden])')
        check(name, 'asks before replacing Hit3.hwr', 'already has Hit3.hwr' in await txt('#card-ask-q') and await txt('#card-ask-yes') == 'Replace it')
        await pg.click('#card-ask-no')
        await pg.wait_for_function("document.getElementById('card-status').textContent.startsWith('Not saved')")
        check(name, 'Cancel leaves the card unchanged', await pg.evaluate("__card.mtime('MATRIX/Hit3.hwr')") == m0 and not await vis('#card-ask'))
        await pg.click('#card-write'); await pg.wait_for_selector('#card-ask:not([hidden])'); await pg.click('#card-ask-yes')
        await pg.wait_for_function("document.getElementById('card-status').textContent.startsWith('Saved')")
        check(name, 'Replace overwrites it', 'replacing the old one' in await txt('#card-status') and await pg.evaluate("__card.mtime('MATRIX/Hit3.hwr')") != m0
              and '"Hit3"' in await txt('#card-status'))
        # A different route: the first one is set aside, only after asking
        old = await pg.evaluate("__card.bytes('MATRIX/Hit3.hwr')")
        saved = "document.getElementById('card-status').textContent.startsWith('Saved')"
        async def save(yes=True):
            await pg.click('#card-write'); await pg.wait_for_selector('#card-ask:not([hidden])')
            q = await txt('#card-ask-q')
            await pg.click('#card-ask-yes' if yes else '#card-ask-no')
            await pg.wait_for_function(saved if yes else "document.getElementById('card-status').textContent.startsWith('Not saved')")
            return q, await pg.evaluate('__card.tree()'), await txt('#card-status')
        await pg.fill('#rname', 'Second grid')
        check(name, 'file name follows the route name', 'Second_grid.hwr' in await txt('#card-guide .tree') and 'Second_grid.hwr' in await txt('#save-hwr'))
        q, t, st = await save(False)
        check(name, 'another .hwr in MATRIX: warns; Cancel changes nothing', 'another .hwr file: Hit3.hwr' in q and 'only one' in q and t == {'MATRIX': {'Hit3.hwr': 1288}}, f'{q} / {t}')
        q, t, st = await save()
        check(name, 'set aside: one .hwr left, old one kept as .old', t == {'MATRIX': {'Second_grid.hwr': 1288, 'Hit3.hwr.old': 1288}}
              and await pg.evaluate("__card.bytes('MATRIX/Hit3.hwr.old')") == old and 'Set aside: Hit3.hwr.old' in st, f'{t} / {st}')
        # Several others, an earlier .old, tracks, a hidden file and the same route, all at once
        await pg.evaluate("__card.make('SD', {MATRIX: {'DATA.HWR': 10, 'data.hwr.old': 20, 'a.Hwr': 30, '1.HT': 5, '._a.hwr': 4, 'second_grid.HWR': 9}})")
        q, t, st = await save()
        check(name, 'several others: one question, nothing overwritten, tracks left alone', '2 other .hwr files' in q and 'second_grid.HWR already there will be replaced' in q
              and t == {'MATRIX': {'DATA.HWR.2.old': 10, 'data.hwr.old': 20, 'a.Hwr.old': 30, '1.HT': 5, '._a.hwr': 4, 'second_grid.HWR': 1288}}, f'{q} / {t}')
        # The card won't let the old file go: says so plainly
        await pg.evaluate("__card.make('SD', {MATRIX: {'DATA.HWR': 10}}); __card.noRemove = true")
        q, t, st = await save()
        check(name, "can't set aside: error, not ok, and the old file is still there", "Couldn't set aside DATA.HWR" in st and 'err' in await pg.get_attribute('#card-status', 'class')
              and t['MATRIX']['DATA.HWR'] == 10, f'{t} / {st}')
        await pg.evaluate("__card.noRemove = false")
        # A failed write must leave the other files as they were
        await pg.evaluate("__card.make('SD', {MATRIX: {'DATA.HWR': 10}}); __card.corrupt = true")
        await pg.click('#card-write'); await pg.wait_for_selector('#card-ask:not([hidden])')
        await pg.locator('.save-groups').screenshot(path=str(OUT / f'sdcard-{name}-ask.png'))
        await pg.click('#card-ask-yes')
        await pg.wait_for_function("document.getElementById('card-status').textContent.includes('did not take')")
        t = await pg.evaluate('__card.tree()')
        check(name, 'a failed save leaves the other .hwr in place', t['MATRIX'].get('DATA.HWR') == 10 and 'DATA.HWR.old' not in t['MATRIX'], t)
        await pg.evaluate("__card.corrupt = false")
        await pg.fill('#rname', 'Hit3')

        # 3. A card that already has matrix/HIT3.HWR in lower case: uses those, no duplicates
        await pg.evaluate("__card.make('SDCARD', {matrix: {'HIT3.HWR': 500, 'other.txt': 3}, RECORD: {}})")
        await pg.click('#card-write'); await pg.wait_for_selector('#card-ask:not([hidden])'); await pg.click('#card-ask-yes')
        await pg.wait_for_function("document.getElementById('card-status').textContent.startsWith('Saved')")
        t = await pg.evaluate('__card.tree()')
        check(name, 'existing matrix/HIT3.HWR (other case) reused, nothing else touched', t == {'matrix': {'HIT3.HWR': 1288, 'other.txt': 3}, 'RECORD': {}}, t)

        # 4. They pick the MATRIX folder itself
        await pg.evaluate("__card.make('MATRIX', {})")
        await pg.click('#card-write')
        await pg.wait_for_function("document.getElementById('card-status').textContent.startsWith('Saved')")
        check(name, 'picking MATRIX itself saves Hit3.hwr in it (no MATRIX/MATRIX)', await pg.evaluate('__card.tree()') == {'Hit3.hwr': 1288}
              and 'MATRIX/Hit3.hwr' in await txt('#card-status'))

        # 5. Phone storage picked by mistake: warns, Cancel makes nothing
        await pg.evaluate("__card.make('Internal storage', {Android: {}, Download: {}, DCIM: {}})")
        await pg.click('#card-write'); await pg.wait_for_selector('#card-ask:not([hidden])')
        check(name, 'warns when the folder looks like phone storage', 'looks like phone or computer storage' in await txt('#card-ask-q'))
        await pg.click('#card-ask-no')
        await pg.wait_for_function("document.getElementById('card-status').textContent.startsWith('Not saved')")
        check(name, '...and Cancel makes no folder', 'MATRIX' not in await pg.evaluate('__card.tree()'))

        # 6. Picker cancelled, permission refused, card fails to take the file
        await pg.evaluate("__card.mode = 'cancel'")
        await pg.click('#card-write')
        await pg.wait_for_function("document.getElementById('card-status').textContent.startsWith('Not saved')")
        check(name, 'closing the picker: says nothing was saved', True)
        await pg.evaluate("__card.mode = 'deny'")
        await pg.click('#card-write')
        await pg.wait_for_function("document.getElementById('card-status').textContent.includes('allowed')")
        check(name, 'permission refused: explains and offers the other way', 'Save Hit3.hwr' in await txt('#card-status')
              and 'err' in await pg.get_attribute('#card-status', 'class'))
        await pg.evaluate("__card.mode = 'pick'; __card.make('NO NAME', {}); __card.corrupt = true")
        await pg.click('#card-write')
        await pg.wait_for_function("document.getElementById('card-status').textContent.includes('did not take')")
        check(name, 'a bad write is caught by reading the file back', 'locked or full' in await txt('#card-status'))
        await pg.evaluate("__card.corrupt = false")

        # 7. The other way: plain download named Hit3.hwr
        async with pg.expect_download() as dl:
            await pg.click('#save-hwr')
        d = await dl.value
        path = OUT / f'sd-{name}.hwr'
        await d.save_as(str(path))
        check(name, 'Save Hit3.hwr downloads Hit3.hwr', d.suggested_filename == 'Hit3.hwr' and gpsbabel_points(path.read_bytes()) == 32)

    else:
        check(name, 'no Save to SD card button where the browser cannot write to folders', not await vis('#card-write')
              and await pg.get_attribute('#save-hwr', 'class') == 'primary' and not await vis('#cg-alt'))
        if way == 'ios':
            check(name, 'button says where to save it', 'Save to Files' in await txt('#save-hwr'))
            await pg.click('#save-hwr')
            await pg.wait_for_function("document.getElementById('card-status').textContent.length > 0")
            shared = await pg.evaluate('window.__shared')
            check(name, 'opens the share sheet with Hit3.hwr (for Save to Files)', len(shared) == 1 and shared[0]['name'] == 'Hit3.hwr'
                  and shared[0]['size'] == 1288 and gpsbabel_points(shared[0]['bytes']) == 32, [s['name'] for s in shared])
            check(name, 'then points to the guide', 'MATRIX' in await txt('#card-status') and 'flash' in await pg.get_attribute('#card-guide', 'class'))
            await pg.evaluate("window.__shareMode = 'abort'")
            await pg.click('#save-hwr')
            await pg.wait_for_function("document.getElementById('card-status').textContent === 'Not saved.'")
            check(name, 'closing the share sheet: says not saved', True)
            await pg.evaluate("window.__shareMode = 'ok'; window.__shared = []")
            await pg.click('#save-gpx'); await pg.wait_for_timeout(200)
            check(name, '.gpx also goes through the share sheet', [s['name'] for s in await pg.evaluate('window.__shared')] == ['Hit3.gpx'])
        else:
            async with pg.expect_download() as dl:
                await pg.click('#save-hwr')
            d = await dl.value
            check(name, 'downloads Hit3.hwr and points to the guide', d.suggested_filename == 'Hit3.hwr' and 'MATRIX' in await txt('#card-status'))

    await pg.locator('#card-guide').scroll_into_view_if_needed()
    await pg.locator('.save-groups').screenshot(path=str(OUT / f'sdcard-{name}.png'))
    check(name, 'no script errors', not errs, str(errs[:3]))
    await ctx.close()


async def main():
    async with async_playwright() as pw:
        b = await pw.chromium.launch()
        only = os.environ.get('ONLY')
        for name, p in PROFILES.items():
            if only and name not in only.split(','):
                continue
            await run_profile(b, name, p)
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
