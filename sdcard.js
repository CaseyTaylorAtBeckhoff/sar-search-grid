/* Save a Humminbird .hwr straight into the MATRIX folder of an SD card, where HELIX and
 * 1100-series units look for nav data to import. Any file name works as long as it ends in
 * .hwr; neither the extension nor the folder name is case sensitive.
 *
 * Uses the browser's folder picker (File System Access API): Chrome and Edge on computers,
 * Chrome on Android. Safari (all iPhone and iPad browsers) and Firefox don't offer it; the
 * page guides those users through saving the file themselves.
 *
 * saveToCard(bytes, fileName, ask) -> { path, madeFolder, replaced, others } | { cancelled: true }; throws on failure.
 *   ask(kind, info) -> Promise<boolean>: lets the page check with the user before
 *     'replace'  (info.file, info.when: name and last-modified time of the file already there) or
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
    if (existing) {
      let when = null;
      try { when = (await existing.getFile()).lastModified; } catch (e) { /* unreadable: still ask */ }
      if (!(await ask('replace', { where: top.name, file: existing.name, when }))) return { cancelled: true };
    }
    const fh = existing || await matrix.getFileHandle(fileName, { create: true });
    const w = await fh.createWritable();
    await w.write(bytes);
    await w.close();

    // Read it back so the page only says "saved" when the card really has it.
    const back = new Uint8Array(await (await fh.getFile()).arrayBuffer());
    if (back.length !== bytes.length || back.some((b, i) => b !== bytes[i])) {
      const err = new Error('The file on the card does not match what was saved.');
      err.name = 'VerifyError';
      throw err;
    }
    // Other grids already in the folder, so the page can mention them.
    const others = (await names(matrix)).filter(n => /\.hwr$/i.test(n) && n !== fh.name);
    const card = top.name || 'SD card';
    return { path: (matrix === top ? card : `${card}/${matrix.name}`) + '/' + fh.name, madeFolder: made, replaced: !!existing, others };
  }

  root.SdCard = { supported, saveToCard, FOLDER };
})(typeof window !== 'undefined' ? window : globalThis);
