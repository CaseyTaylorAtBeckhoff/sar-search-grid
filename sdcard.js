/* Save a Humminbird .hwr straight into the MATRIX folder of an SD card, where HELIX and
 * 1100-series units look for nav data to import. Any file name works as long as it ends in
 * .hwr; neither the extension nor the folder name is case sensitive. Units appear to load
 * only one .hwr per card, so any others in MATRIX are set aside: renamed to end in .old.
 *
 * Uses the browser's folder picker (File System Access API): Chrome and Edge on computers,
 * Chrome on Android. Safari (all iPhone and iPad browsers) and Firefox don't offer it; the
 * page guides those users through saving the file themselves.
 *
 * saveToCard(bytes, fileName, ask) -> { path, madeFolder, replaced, setAside, stuck } | { cancelled: true }; throws on failure.
 *   ask(kind, info) -> Promise<boolean>: lets the page check with the user before
 *     'replace'  (info.file, info.when: name and last-modified time of the file already there) or
 *     'others'   (info.others: names of other .hwr files to set aside; info.file is also set
 *                 when a file of the same name will be replaced) or
 *     'notcard'  (the folder chosen looks like phone or computer storage, not a card).
 */
(function (root) {
  'use strict';

  const FOLDER = 'MATRIX';
  const supported = () => typeof window !== 'undefined' && typeof window.showDirectoryPicker === 'function';

  // FAT cards don't care about case, but the browser's lookup may: match names ourselves.
  async function find(dir, name, kind) {
    const want = name.toUpperCase();
    for await (const [n, h] of dir.entries()) if (h.kind === kind && n.toUpperCase() === want) return h;
    return null;
  }
  async function names(dir) {
    const out = [];
    for await (const [n] of dir.entries()) { out.push(n); if (out.length > 400) break; }
    return out;
  }
  // Other .hwr files in the folder. Names starting with a dot are hidden system files.
  async function otherHwr(dir, fileName) {
    const out = [], own = fileName.toUpperCase();
    for await (const [n, h] of dir.entries())
      if (h.kind === 'file' && /\.hwr$/i.test(n) && n[0] !== '.' && n.toUpperCase() !== own) out.push(n);
    return out;
  }
  const readAll = async fh => new Uint8Array(await (await fh.getFile()).arrayBuffer());
  const same = (a, b) => a.length === b.length && a.every((v, i) => v === b[i]);
  async function writeChecked(fh, bytes) {
    const w = await fh.createWritable();
    await w.write(bytes);
    await w.close();
    if (!same(await readAll(fh), bytes)) {
      const err = new Error('The file on the card does not match what was saved.');
      err.name = 'VerifyError';
      throw err;
    }
  }
  // Rename x.hwr to x.hwr.old: copy, check the copy, and only then remove the original.
  async function setAsideFile(dir, name) {
    const bytes = await readAll(await dir.getFileHandle(name));
    let to = name + '.old';
    for (let i = 2; await find(dir, to, 'file'); i++) to = `${name}.${i}.old`;
    await writeChecked(await dir.getFileHandle(to, { create: true }), bytes);
    await dir.removeEntry(name);
    return to;
  }
  const DEVICE_DIRS = /^(android|download|downloads|documents|desktop|pictures|dcim\.thumbnails|library|users|windows|program files)$/i;

  async function saveToCard(bytes, fileName, ask) {
    let top;
    try { top = await window.showDirectoryPicker({ id: 'sar-sd-card', mode: 'readwrite' }); }
    catch (e) { if (e && e.name === 'AbortError') return { cancelled: true }; throw e; }

    let matrix, made = false;
    if (top.name.toUpperCase() === FOLDER) matrix = top;          // they picked MATRIX itself
    else {
      matrix = await find(top, FOLDER, 'directory');
      if (!matrix) {
        const here = await names(top);
        const device = DEVICE_DIRS.test(top.name) || here.some(n => DEVICE_DIRS.test(n));
        if (device && !(await ask('notcard', { where: top.name }))) return { cancelled: true };
        matrix = await top.getDirectoryHandle(FOLDER, { create: true });
        made = true;
      }
    }

    const existing = await find(matrix, fileName, 'file');
    const others = await otherHwr(matrix, fileName);
    if (existing || others.length) {
      let when = null;
      if (existing) try { when = (await existing.getFile()).lastModified; } catch (e) { /* unreadable: still ask */ }
      const info = { where: top.name, file: existing ? existing.name : null, when, others };
      if (!(await ask(others.length ? 'others' : 'replace', info))) return { cancelled: true };
    }
    // Write the new file first and read it back; the other files aren't touched if that fails.
    const fh = existing || await matrix.getFileHandle(fileName, { create: true });
    await writeChecked(fh, bytes);
    const setAside = [], stuck = [];
    for (const n of others) {
      try { setAside.push(await setAsideFile(matrix, n)); } catch (e) { stuck.push(n); }
    }
    const card = top.name || 'SD card';
    return { path: (matrix === top ? card : `${card}/${matrix.name}`) + '/' + fh.name, madeFolder: made, replaced: !!existing, setAside, stuck };
  }

  root.SdCard = { supported, saveToCard, FOLDER };
})(typeof window !== 'undefined' ? window : globalThis);
