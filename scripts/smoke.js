// Headless smoke test for www/index.html — run: npm ci && npx playwright install chromium && node scripts/smoke.js
// SMOKE_SYSDIAGNOSE=/path/to/sysdiagnose_….tar.gz points the archive step at a real capture kept outside ~/Downloads.
// The parts are independent (each has its own browser context, so its own storage) and run side by side. `node scripts/smoke.js history` runs the parts whose name contains "history".
const { chromium } = require('playwright'); const path = require('path'), os = require('os'), fs = require('fs'), zlib = require('zlib');
// A page opened as a file keeps nothing until the user agrees (Store.wanted); these tests stand for a user who has.
const KEEP = () => { if (location.protocol === 'file:') try { if (!localStorage.getItem('unidentified.ext')) localStorage.setItem('unidentified.ext', '{"store":{"keepFile":true}}'); } catch (e) { } };
// SMOKE_WWW=<folder written by store-www.js>: the same tests on the page of the iPhone app. What needs the lookup is left out there, and said so
const WWW = path.resolve(process.env.SMOKE_WWW || path.join(__dirname, '../www')), LOOKUP = fs.readFileSync(path.join(WWW, 'index.html'), 'utf8').includes('/*LOOKUP_BEGIN*/'), skip = what => console.log('  skipped, this page has no location lookup: ' + what);
(async () => {
  const PAGE = await require('./serve-www')(), b = await chromium.launch(), only = process.argv[2] || '', errs = [], tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'unid-smoke-')); let checks = 0;
  const HDR = 'timestamp,tech,mcc,mnc,tac,cell,pci,earfcn,bandwidth,rsrp,lat,lon,neighbors,event\n';
  const part = async (name, body) => {
    if (!name.includes(only)) return; const t0 = Date.now(), fail = m => errs.push(`${name}: ${m}`);
    const ctx = await b.newContext({ permissions: ['notifications'] }); await ctx.addInitScript(KEEP); const p = await ctx.newPage(); ctx.setDefaultTimeout(8000);   // a stuck step fails fast; long waits set their own
    p.on('pageerror', e => fail(e.message));
    const expect = (cond, msg) => { checks++; if (!cond) fail('ASSERT ' + msg); };
    // a replace-import asks before it drops stored events; the test answers (and counts the questions)
    const dlg = { n: 0, accept: true, asked: '' }; p.on('dialog', d => { dlg.n++; dlg.asked = d.message(); (dlg.accept ? d.accept() : d.dismiss()).catch(() => { }); });
    await p.route('**/tile.openstreetmap.org/**', r => r.abort());
    // paste text into the import dialog; sandbox = tick "add to the demo instead" (only meaningful while the demo is on)
    const paste = async (text, { append = true, sandbox = false, kind = 'auto' } = {}) => {
      if (await p.evaluate(() => $('#overlay').classList.contains('open'))) await p.click('#impClose');
      await p.click('#btnImport'); await p.evaluate(() => { $('#impAdvanced').open = true; }); await p.fill('#paste', text);
      await p.evaluate(o => { $('#impAppend').checked = o.append; $('#impSandbox').checked = o.sandbox; $('#impKind').value = o.kind; }, { append, sandbox, kind });
      await p.click('#impPaste'); await p.waitForTimeout(400); await p.evaluate(() => { $('#impKind').value = 'auto'; });
    };
    const state = () => p.evaluate(() => ({ demo: S.demo, events: S.events.length, cells: S.cells.length, ref: S.ref.size, captures: S.captures.length, track: S.track.length, status: $('#status').textContent, msg: $('#impMsg').textContent, open: $('#overlay').classList.contains('open') }));
    // page booted, the stored history read, `refs` stored reference cells loaded (and analyzed). A wait that runs out is a failed check, not a crash.
    const ready = async (refs = 0, cells = false) => { try { await p.waitForFunction(o => typeof Store !== 'undefined' && !!Store.ready && Store._ok && S.ref.size === o.refs && (!o.cells || S.cells.length > 0), { refs, cells }, { timeout: 15000 }); } catch (e) { fail(`ASSERT page ready with ${refs} stored reference cells${cells ? ' and analyzed cells' : ''} (timed out)`); } await p.waitForTimeout(300); };
    try { await p.goto(PAGE); await ready(); await body({ ctx, p, expect, dlg, paste, state, ready }); } catch (e) { fail(String(e && e.message || e).split('\n').slice(0, 3).join(' ')); }
    await ctx.close(); console.log(`  ${name} (${((Date.now() - t0) / 1000).toFixed(1)} s)`);
  };
  // the user's own data in two overlapping exports, and the dataset that has to survive a restart: two CSV pastes, a CommCenter line with a neighbour, a device event, an SDR line, a track
  const own1 = HDR + ['2026-11-10T08:00:00Z,LTE,310,260,7001,40001,101,900,20,-95,40.73,-73.89,3,cell', '2026-11-10T08:05:00Z,LTE,310,260,7001,40002,102,900,20,-99,40.74,-73.89,3,cell', '2026-11-10T08:10:00Z,NR,310,260,7001,50001,201,650016,80,-101,40.75,-73.89,2,cell'].join('\n');
  const own2 = HDR + ['2026-11-11T09:00:00Z,LTE,310,260,7001,40001,101,900,20,-93,40.73,-73.89,3,cell', '2026-11-11T09:05:00Z,LTE,310,260,7001,40003,103,900,20,-97,40.76,-73.89,3,cell', '2026-11-11T09:06:00Z,LTE,310,260,,40003,103,900,20,-98,,,3,cell', '2026-11-11T09:07:00Z,LTE,310,260,7001,40003,103,900,20,-96,40.76,-73.89,3,reject'].join('\n');
  const N = 10, K = 6;                                        // events and capture records it ends up with
  const REF = 'mcc,mnc,lac,cell,lat,lon,range,samples\n310,260,7001,40001,40.73,-73.89,1000,12\n310,260,7001,40002,40.74,-73.89,1000,9\n310,260,7001,49999,40.70,-73.80,1000,4';
  const snapshot = p => p.evaluate(() => ({
    events: S.events.map(e => JSON.stringify(Object.keys(e).filter(k => k !== '_ctx').sort().map(k => [k, e[k]]))),
    cells: S.cells.map(c => [c.key, c.score, c.verdict.id, c.count, c.tech, c.findings.map(f => [f.id, f.applicable, f.s, f.detail])]),
    captures: S.captures.map(c => JSON.stringify(c)), track: S.track.map(t => JSON.stringify(t)), name: S.datasetName, ref: S.ref.size, status: $('#status').textContent
  }));
  const buildOwn = async ({ p, paste, dlg }) => {
    await paste(REF, { kind: 'ref' }); await p.evaluate(() => RefDB.save([...S.ref.entries()], { id: 'smoke', count: S.ref.size, ts: new Date().toISOString() }));
    await paste(own1, { append: false }); dlg.n = 0; await paste(own2);
    await paste('2026-11-11T09:08:00.000Z /System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter [com.apple.CommCenter] Sent notification to 9 (of 65) clients: cellMonitorUpdate:<SubscriptionContext id=one> info:<CellInfo info=( { band = 2; bandwidth = 100; cellID = 40004; earfcn = 900; mcc = 310; mnc = 260; pid = 104; rat = LTE; rsrp = 4; tac = 7001; type = serving; }, { earfcn = 900; pci = 105; rat = LTE; rsrp = 3; type = neighbor; } )>');
    await paste(HDR + '2026-11-11T09:06:30Z,,,,,,,,,,,,,reboot');
    await paste('Found CELL 1840.0 MHz, EARFCN=1300, PHYID=123, 50 PRB, 2 ports, PSS power=-22.3 dBm');
    await paste('<?xml version="1.0"?><gpx version="1.1"><trk><trkseg><trkpt lat="40.7610" lon="-73.8910"><time>2026-11-11T09:06:10Z</time></trkpt></trkseg></trk></gpx>');
    return snapshot(p);
  };
  await Promise.all([
    part('detection rules', async ({ p, expect }) => {
    // small made-up datasets, one question each. T is 17:00 UTC on an ordinary day; id = 262-01-4711-1001 unless said otherwise
    await p.evaluate(() => {
      window.renderAll = () => { }; const T = Date.UTC(2026, 9, 5, 17), MIN = 6e4, H = 36e5, D = 864e5, K = '262-01-4711-1001';
      const mk = (dt, o) => Object.assign({ t: T + dt, tech: '4G', mcc: '262', mnc: '01', lac: '4711', cid: '1001', pci: 10, arfcn: 1300, bw: 20, rssi: -95, lat: null, lon: null, neighbors: null, nbList: null, type: 'cell', cipher: null, reject: null, src: 'live' }, o);
      const row = (n, o = {}, at = 0, step = 2 * MIN) => Array.from({ length: n }, (_, i) => mk(at + i * step, typeof o === 'function' ? o(i) : o));
      const dev = (dt, sub, value, detail = '') => ({ t: T + dt, type: 'device', sub, value, detail, mcc: '', mnc: '', lac: '', cid: '' });
      const run = (ev, ref = []) => { S.events = ev; S.ref = new RefMap(ref); S.track = []; Trust.map = new Map(); analyze(); };
      const F = (id, key = K) => S.cellByKey.get(key).findings.find(f => f.id === id), at = { lat: 49.9, lon: 8.6 };
      Object.assign(window, { T, MIN, H, D, K, mk, row, dev, run, F, at });
    });
    const all = async (what, fn) => { const r = await p.evaluate(fn); for (const k in r) expect(r[k] === true, `${what}: ${k}${r[k] === true ? '' : ' → ' + JSON.stringify(r[k])}`); };
    await all('rejects and ciphers', () => {
      const rej = t => { run([mk(0, { type: 'reject', reject: t })]); return F('rejects').detail; }, ci = (c, n = 1) => { run([mk(0, { type: 'cipher', cipher: c }), ...row(3, { cid: '2' })]); return F('cipher').s; }, o = {};
      o['cause number is taken from the marked place'] = /#17 network failure \(routine\)/.test(rej('attempt 3 of 5, cause 17')) && /#11 PLMN/.test(rej('cause = 0x0b')) && /#3 illegal MS/.test(rej('#3 illegal MS')) && /#15 /.test(rej('15')) && /#3 /.test(rej('ILLEGAL_UE'));
      o['a number elsewhere in the text is no cause'] = !/#/.test(rej('reject after 2 retries')) && !/#/.test(rej('PS registration reject: forbidden PLMN (ARI FORB_PLMN, limited service)')) && /cause not recorded/.test(rej('1'));
      o['a refused data session is routine'] = /routine/.test(rej('ESM cause 8'));
      o['a refusal by the phone keeps its number'] = /#20 authentication failed \(MAC\)/.test(rej('PS registration reject by the phone: #20 MAC failure (limited service)')) && rejectCause('PS registration reject by the phone: #20 MAC failure (limited service)').wgt === .6;
      o['a busy cell (RRC reject) is routine, and its number is no registration cause'] = /^1 reject\(s\): radio connection refused for the moment \(routine\)$/.test(rej('RRC connection reject (rrc cause 0x3)')) && !/#/.test(rej('RRC connection reject')) && /#3 illegal MS/.test(rej('registration reject after RRC release, cause 3'));
      o['no 5G standalone in the subscription (27), no network slice (62): routine'] = ['27', '#62'].every(t => /\(routine\)/.test(rej(t))) && F('rejects').s === 0.125;
      o['spellings of "no encryption"'] = ['A5/0', 'A5_0', 'GEA0', 'UEA0', 'EEA0', '128-EEA0', 'NEA0', 'NULL'].map(c => ci(c)).join() === '1,1,1,1,1,1,1,1';
      o['weak and sound ciphers'] = ['A5/1', 'A5/2', 'GEA1', 'GEA2', 'A5/3', 'GEA3', 'EEA2', '128-NEA1'].map(c => ci(c)).join() === '0.5,0.5,0.5,0.5,0,0,0,0';
      run(row(20, i => ({ cid: String(1001 + i % 4), cipher: 'NULL' }))); o['a cipher column that always says NULL is empty, not unencrypted'] = F('cipher').applicable === false;
      return o;
    });
    await all('missing values', () => {
      const o = {}; run([mk(0, { rssi: NaN }), mk(MIN, { rssi: -90 }), mk(2 * MIN, { cid: '2', rssi: -90 })]); o['one unreadable signal value leaves a finite score'] = S.cells.every(c => Number.isFinite(c.score) && c.findings.every(f => Number.isFinite(f.s)));
      o['signal 0, -1 or 99 dBm means not measured'] = [0, -1, 99].every(v => { run([...row(9), mk(MIN, { cid: '2', rssi: v })]); return F('signal_outlier', '262-01-4711-2').applicable === false; });
      run(row(2, { bw: 0 })); o['bandwidth 0 means not recorded'] = F('bandwidth').applicable === false; run(row(2, { bw: 25 })); o['25 LTE resource blocks are 5 MHz'] = F('bandwidth').s === 0.5;
      run([...row(12, i => ({ tech: '5G', cid: String(9000 + i), lac: '900001', bw: 100 })), mk(H)]); o['LTE channel width is not compared with 5G carriers'] = F('bandwidth').s === 0;
      run(row(10, i => ({ rssi: -90, neighbors: 1, nbList: [{ cid: '', pci: 3, rssi: i % 2 ? null : -120 }] }))); o['neighbours without a signal value are left out'] = /\+30 dB/.test(F('signal_outlier').detail);
      run([...row(9, { rssi: -108 }), mk(5 * MIN, { tech: '2G', lac: '77', cid: '501', rssi: -72 })]); o['GSM power is not compared with LTE RSRP'] = F('signal_outlier', '262-01-77-501').applicable === false;
      run(row(1, at), [[K, { lat: 0, lon: 0, pci: 0, arfcn: NaN, source: 'x' }]]); o['reference entry without position and PCI'] = F('ref_distance').applicable === false && F('ref_mismatch').applicable === false;
      run([mk(0, { mnc: '004' })], [['262-04-4711-1001', { lat: 1, lon: 1, source: 'x' }]]); o['network code 004 is found as 04'] = F('ref_unknown', '262-004-4711-1001').s === 0;
      const other = [['310-260-1-1', { lat: 1, lon: 1, source: 'x' }]], own = [['262-02-1-1', { lat: 1, lon: 1, source: 'x' }]], u = () => F('ref_unknown'), sure = () => datasetConfidence().reasons.join(); run(row(3), other);
      o['a list of another country says nothing about a cell'] = u().applicable === false && /no cells with this country code/.test(u().detail) && /no cells with the country codes/.test(sure()); switchView('cells'); renderCells(); const mark = () => !!$('#v-cells .chip[title]'); const none = !mark();
      run(row(3), own); renderCells(); o['…but one of the same country does, for its other networks too'] = u().applicable && u().s === 1 && mark() && none && !/reference/.test(sure());
      S.ref.addPack({ source: 'p', n: 1, plmn: ['311-480'], a: new Float64Array([1]), b: new Float64Array([1]), lat: new Int32Array(1), lon: new Int32Array(1), radio: new Uint8Array(1) }); const long = S.ref.covers('311') && S.ref.covers(262) && !S.ref.covers('31') && !S.ref.covers(''); S.ref.delete('262-02-1-1'); const gone = !S.ref.covers('262'); S.ref.clear(); o['long lists count, removed towers do not'] = long && gone && !S.ref.covers('311');
      run(row(2, { arfcn: 66536 }), [[K, { lat: 1, lon: 1, pci: 10, arfcn: 2050, source: 'x' }]]); const same = F('ref_mismatch').s === 0; run(row(2, { arfcn: 66546 }), [[K, { lat: 1, lon: 1, pci: 10, arfcn: 2050, source: 'x' }]]); o['one frequency under the numbers of two bands is no mismatch'] = same && F('ref_mismatch').s === 1;
      run([...row(6, i => ({ ...at, cid: String(2000 + i) })), mk(H, { ...at, lac: '' }), mk(H + MIN, { ...at, tech: '5G', lac: '3000001', cid: '99000001' })]); o['no area code, or a 5G area among 4G ones, is no mismatch'] = F('area_mismatch', '262-01--1001').applicable === false && F('area_mismatch', '262-01-3000001-99000001').applicable === false;
      run([...row(6, i => ({ ...at, cid: String(2000 + i) })), mk(H, { ...at, tech: '3G', cid: '8', lac: '4711' }), mk(H + MIN, { ...at, tech: '2G', cid: '9', lac: '99' })]); o['…but 2G is compared where the operator shares numbers'] = F('area_mismatch', '262-01-99-9').s === 0.8;
      return o;
    });
    await all('sources and places', () => {
      const o = {}; run([mk(0, { tech: '2G', cid: '501' }), mk(5 * D), mk(5 * D + MIN, { tech: '2G', cid: '501', src: 'sdr' })]); o['a 2G cell in an SDR scan is no downgrade'] = F('downgrade', '262-01-4711-501').s === 0;
      run([mk(0, at), mk(MIN, { ...at, mcc: '000', mnc: '00', lac: 'sdr', cid: 'pci12-1300', src: 'sdr' })], [['262-01-1-1', { lat: 1, lon: 1, source: 'x' }]]); o['a scan line without identity does not score'] = S.cellByKey.get('000-00-sdr-pci12-1300').score === 0;
      run(row(6, i => ({ lat: -16.8, lon: i % 2 ? 179.999 : -179.999 })), [[K, { lat: -16.8, lon: 179.99, pci: 10, source: 'x' }]]); { const c = S.cellByKey.get(K); o['positions on both sides of the 180th meridian'] = c.spread < 1 && F('ref_distance').s === 0 && Math.abs(localizeCell({ events: row(9, i => ({ lat: -16.8, lon: i < 4 ? 179.99 + i * .003 : -180 + (i - 4) * .003, rssi: -80 - Math.abs(i - 4) * 4 })) }).lon) > 179.9; }
      run([...row(100, at, 0, MIN), ...row(5, { lat: 50.4, lon: 8.6 }, 5 * H, MIN)], [[K, { ...at, pci: 10, source: 'x' }]]); o['5 of 105 readings 55 km away are not averaged out'] = F('ref_distance').s === 1 && /5 of 105/.test(F('ref_distance').detail);
      const four = [].concat(...[0, 1, 2, 3].map(d => row(5, at, d * D))); run(four); const base = F('baseline').s; run([...four, mk(3 * D + H, { ...at, type: 'cipher', cipher: 'EEA0' })]); o['a familiar cell that switches encryption off is not excused'] = base === 1 && F('baseline').s === 0 && S.cellByKey.get(K).score === 20;
      const channels = (...ch) => { run([].concat(...[0, 1, 2, 3].map(d => row(6, i => ({ ...at, arfcn: ch[i % ch.length] }), d * D)))); const f = F('baseline'); return f.s + (/channel changed/.test(f.detail) ? ' changed' : ''); };
      o['a familiar cell stays one when its channel comes in 16 bits or under the number of another band'] = [[1250], [66786, 1250], [2100, 66586], [2100, 2200], [66786, 1250, 1350]].map(x => channels(...x)).join() === '1,1,1,0 changed,0 changed';
      const off = new Date(2026, 9, 5).getTime() - T; run([mk(off + 23.98 * H, at), mk(off + 24.02 * H, at)]); const two = S.cells[0].days; run([mk(off + 15 * H, at), mk(off + 18 * H, at)]); o['days follow the local calendar'] = two === 2 && S.cells[0].days === 1;
      run([].concat(...[0, 1, 2].map(d => row(60, i => ({ ...at, rssi: i % 2 ? -95 : null }), d * D, 10 * MIN)))); { const c = [...LocModel.bins.values()][0].cells.get(K); o['readings without signal do not bend the learned signal level'] = Math.abs(c.mean + 95) < 1e-9; }
      const rare = (later, before = 0) => { run([...row(240, at, off + 19 * H, MIN), ...row(before, { ...at, cid: '777' }, off + 23.1 * H, 10e3), ...row(5, { ...at, cid: '777' }, off + 19 * H + later, 10e3)]); return S.cells.find(c => c.cid === '777').findings.find(f => f.id === 'location_model'); };
      o['an evening and the minutes after midnight are not two days'] = rare(5.1 * H).applicable === false && rare(23.9 * H).applicable === false && rare(24.1 * H).s === 1;
      { const f = rare(24.1 * H, 5), c = [...LocModel.bins.values()][0].cells.get('262-01-4711-777'); o['a long recording on one cell does not make the other cell of the place a stranger'] = f.s === 0 && c.n === 10 && c.w === 2; }
      run([...row(900, at, 0, 20 * MIN), ...row(9, { ...at, cid: '666', rssi: -40 }, 301 * 20 * MIN, MIN / 2)]); o['a bad time window is not dropped from the timeline'] = LocModel.windows.length <= 400 && Math.max(...LocModel.windows.map(w => w.score)) > 0.5;
      const co = d => { run([...row(20), d].sort((a, b) => a.t - b.t)); return F('device_correlation').s; };
      o['battery level, charging and an unchanged access point are no anomaly'] = co(dev(MIN, 'battery', '85')) === 0 && co(dev(MIN, 'battery', '+12')) === 0 && co(dev(MIN, 'wifi', 'home', 'aa')) === 0 && co(dev(MIN, 'battery', '-12')) === 0.6 && co(dev(MIN, 'wifi', 'home', 'BSSID a→b')) === 0.5;
      run([...row(20), dev(3 * MIN, 'battery', '80'), dev(9 * MIN, 'battery', '60')].sort((a, b) => a.t - b.t)); o['a drop between two battery levels is found'] = F('device_correlation').s === 0.6;
      return o;
    });
    await all('odd_identity', () => {
      const o = {}, f = (x, n = 4) => { run([...row(60), ...row(n, x, 20 * MIN + 1000, MIN)].sort((a, b) => a.t - b.t)); const c = S.cells.find(c => c.key !== K); return F('odd_identity', c.key); };
      o['test network code'] = f({ mcc: '001', cid: '7' }).s === 1; o['private network code counts less'] = f({ mcc: '999', mnc: '70', cid: '7' }).s === 0.6 && S.cells.every(c => c.score < THRESH.watch);
      o['country code that does not exist'] = f({ mcc: '299', cid: '7' }).s === 1 && f({ mcc: '299', cid: '7' }, 1).s === 0.4; o['factory settings on a public network code'] = f({ lac: '7', cid: '105217' }).s === 0.7 && /srsRAN/.test(f({ lac: '7', cid: '105217' }).detail);
      o['factory settings of OpenAirInterface (eNB 0xe00 is the whole cell ID there)'] = f({ lac: '1', cid: '3584' }).s === 0.7;
      run(row(60, i => i % 9 === 1 ? { mcc: '544', mnc: '11', cid: '5' } : { mcc: '311', mnc: '780', cid: '6' })); o['American Samoa, one network with a US code and one without, is silent'] = S.cells.every(c => c.score === 0);
      o['a country from another part of the world, in between'] = f({ mcc: '310', mnc: '260', cid: '7' }).s === 0.8;
      run([...row(5), ...row(30, { mcc: '001', cid: '7' }, H)]); o['your own laboratory network'] = F('odd_identity', '001-01-4711-7').s === 0.3;
      run([].concat(...[0, 1, 2].map(d => [...row(60, {}, d * D), ...row(5, { mcc: '999', mnc: '70', cid: '7' }, d * D + 3 * H)]))); o['a company network you visit every day'] = F('odd_identity', '999-70-4711-7').s === 0.3;
      run(row(60, i => [{}, { mcc: '208', cid: '5' }, { mcc: '228', cid: '6' }][i % 3])); o['the border triangle at Basel is silent'] = S.cells.every(c => c.score === 0);
      run(row(60, i => i % 9 === 1 ? { mcc: '604', cid: '5' } : { mcc: '214', cid: '6' })); o['the Strait of Gibraltar is silent'] = S.cells.every(c => c.score === 0);
      run([...row(60), ...row(8, { mcc: '310', mnc: '260', cid: '9' }, 10 * H)]); o['a flight is silent'] = S.cells.every(c => c.score === 0);
      const n = importText('timestamp,tech,mcc,mnc,tac,cell\n2026-10-05T10:00:00Z,LTE,001,01,7,5\n2026-10-05T10:00:00Z,LTE,123,01,7,5', 'auto', 'x.csv').events; o['network code 001 survives the import, a code below 200 does not'] = n === 1;
      return o;
    });
    await all('id_conflict', () => {
      const o = {}, copy = (x, n = 5) => { run([...row(30), ...row(n, x, 61 * MIN, MIN), ...row(30, {}, 70 * MIN)]); return F('id_conflict'); };
      o['copy with another PCI and channel, then the real cell again'] = copy({ pci: 240, arfcn: 1444 }).s === 1 && /PCI 240 instead of 10 and channel 1444 instead of 1300/.test(F('id_conflict').detail); o['two readings are enough, one is not'] = copy({ pci: 240 }, 2).s === 1 && copy({ pci: 240 }, 1).s === 0;
      o['copy with another area code: the copy is flagged, the original is not'] = copy({ lac: '9901' }).s === 0 && F('id_conflict', '262-01-9901-1001').s === 1;
      run([...row(30), ...row(30, { pci: 240 }, 2 * D)]); o['a cell that was re-planned once counts little'] = F('id_conflict').s === 0.4 && S.cellByKey.get(K).score < THRESH.watch;
      run([...row(30), ...row(3, { pci: 77, arfcn: 3050 }, 60 * MIN, 3000), ...row(5, { cid: '2002', pci: 77, arfcn: 3050 }, 61 * MIN, MIN), ...row(20, {}, 80 * MIN)]); o['old cell ID with the new PCI during a handover'] = F('id_conflict').s === 0;
      run([...row(30), ...row(3, { pci: 77, arfcn: 3050 }, 60 * MIN, 3000), ...row(5, { cid: '2002', pci: 77, arfcn: 3050 }, 64 * MIN, MIN), ...row(20, {}, 80 * MIN)]); o['…also when the new cell gets its own line minutes later'] = F('id_conflict').s === 0;
      const two = (a, b) => { run(row(60, i => ({ arfcn: i % 6 < 3 ? a : b }))); return F('id_conflict').s; }; o['one frequency under the numbers of two bands (4 and 66, 12 and 17, 5 and 26, 2 and 25) is one cell'] = [[2100, 66586], [5130, 5800], [2480, 8870], [740, 8180]].map(x => two(...x)).join() === '0,0,0,0' && two(2100, 66596) === 1 && two(5130, 5750) === 1;
      run([...row(20, { mcc: '901', mnc: '12' }), ...row(20, { mcc: '901', mnc: '12', pci: 99 }, 10 * H), ...row(20, { mcc: '901', mnc: '12' }, 20 * H)]); o['two ships with the same cell ID'] = F('id_conflict', '901-12-4711-1001').applicable === false;
      run(row(60, i => ({ arfcn: i % 6 < 3 ? 66786 : 1250 }))); o['channel number cut to 16 bits by the phone'] = F('id_conflict').s === 0;
      run([].concat(...[0, 1, 2, 3].map(d => row(40, i => ({ pci: i % 10 < 5 ? 10 : 20 }), d * D)))); o['two sets of values side by side for days'] = F('id_conflict').s === 0.4;
      run(row(60, i => ({ tech: '2G', cid: '501', lac: i % 4 > 1 ? '70' : '71', pci: i % 4 > 1 ? 5 : 6 }))); o['2G cell IDs may repeat in another area'] = S.cells.every(c => c.findings.find(f => f.id === 'id_conflict').s === 0);
      const near = (la, i) => ({ lat: la + i * .0005, lon: 8.6 + (la > 49.95 ? .1 : 0) }), db = d => Math.round(-65 - 27 * Math.log10(Math.max(.05, Math.hypot(d, .1)))); run([...row(40, i => ({ ...near(49.9, i), rssi: db((i - 20) * .0555) }), 0, MIN), ...row(30, i => ({ ...near(49.96, i), pci: 99, rssi: db((i - 10) * .0555) }), 5 * H, MIN), ...row(4, near(49.9, 0), 9 * H)]);
      { const c = S.cellByKey.get(K), e = localizeCell(c); o['the estimated position is that of the copy'] = haversine(e.lat, e.lon, 49.965, 8.7) < 0.3; }
      loadDemo(); o['nothing in the demo trips the rules that need no database'] = S.cells.every(c => c.findings.filter(f => ['odd_identity', 'id_conflict', 'retired_2g'].includes(f.id)).every(f => f.s === 0)); exitDemo(); return o;
    });
    await all('retired_2g', () => {
      const o = {}, f = (x, n = 3) => { run([...row(20, { mcc: x.mcc || '262', mnc: x.mnc || '01' }), ...row(n, { tech: '2G', cid: '501', lac: '77', ...x }, H, MIN)]); return S.cells.find(c => c.tech === '2G').findings.find(f => f.id === 'retired_2g'); };
      const g = f({ mcc: '310', mnc: '410' }); o['2G of an operator that switched it off'] = g.s === 1 && /AT&T in the USA was switched off in January 2017, so a 2G cell is not expected here$/.test(g.detail); o['one reading counts half'] = f({ mcc: '505', mnc: '02' }, 1).s === 0.5; o['Japan never had GSM'] = f({ mcc: '440' }).s === 1;
      o['2G in Germany and on another US network code is silent'] = f({}).s === 0 && f({ mcc: '310', mnc: '020' }).s === 0; o['railway radio is silent'] = f({ mcc: '228', mnc: '06' }).s === 0 && f({ mcc: '228', mnc: '01' }).s === 1; o['a cell ID above 65535 is no 2G cell'] = f({ mcc: '310', mnc: '410', cid: '70000' }).applicable === false;
      const au = f({ mcc: '505', ...at }).s, perth = f({ mcc: '505', lat: -31.9, lon: 115.9 }).s, ci = f({ mcc: '505', lat: -10.4, lon: 105.7 }).s; o['Telstra: silent without a position and on Christmas Island, not on the mainland'] = f({ mcc: '505' }).s === 0 && ci === 0 && au === 0 && perth === 1;
      o['networks that may still run 2G are silent: railways, Norfolk Island, the Emirates'] = [['505', '10'], ['505', '13'], ['505', '16'], ['505', '21'], ['454', '40'], ['424', '05'], ['424', '02']].every(([mcc, mnc]) => f({ mcc, mnc }).s === 0); o['Hong Kong operators'] = ['00', '04', '06', '12'].every(mnc => f({ mcc: '454', mnc }).s === 1);
      run(row(5, { tech: '2G', cid: '501', mcc: '228', t: Date.UTC(2023, 9, 20) })); o['readings from before the shutdown are silent'] = F('retired_2g', '228-01-4711-501').s === 0; return o;
    });
    // the shared index must give what a look at every event and every cell gives (the way the rules were first written)
    await all('index', () => {
      let x = 7; const r = () => (x = (x * 48271) % 2147483647) / 2147483647, pick = a => a[Math.floor(r() * a.length)];
      const cells = Array.from({ length: 250 }, (_, i) => ({ mnc: pick(['01', '02']), lac: String(100 + Math.floor(r() * 5)), cid: String(5000 + i), tech: pick(['2G', '4G', '4G', '4G']), lat: 49.9 + r() * .08, lon: 8.6 + r() * .12 })), ev = []; let t = 0;
      for (let i = 0; i < 4000; i++) { t += Math.floor(r() * 4) * 9000 + (r() < .003 ? D : 0); if (r() < .01) { ev.push(dev(t, pick(['reboot', 'bluetooth', 'battery']), '-9')); continue; } const c = pick(cells); ev.push(mk(t, { ...c, lat: c.lat + r() * .001, rssi: -60 - Math.floor(r() * 50) })); }
      run(ev); const bad = { area: 0, stable: 0, down: 0, corr: 0 }, ph = ev.filter(e => e.type !== 'device'), dv = ev.filter(e => e.type === 'device'), shared = c => S.cells.some(a => a.mnc === c.mnc && a.tech === '2G' && S.cells.some(b => b.mnc === c.mnc && b.tech === '4G' && b.lac === a.lac)); let n = 0;
      for (const c of S.cells) {
        const f = id => c.findings.find(f => f.id === id), nr = S.cells.filter(o => o !== c && o.mnc === c.mnc && (o.tech === c.tech || shared(c)) && haversine(o.lat, o.lon, c.lat, c.lon) < 2), a = f('area_mismatch'); n++;
        if (nr.length < 2 ? a.applicable : !a.detail.startsWith(`${nr.filter(o => o.lac === c.lac).length}/${nr.length} `)) bad.area++;
        const m = /; (\d+) established/.exec(f('ephemeral').detail); if (m && +m[1] !== S.cells.filter(o => o !== c && o.days >= 2 && haversine(o.lat, o.lon, c.lat, c.lon) < 1.5).length) bad.stable++;
        if (c.tech === '2G' && /fell back/.test(f('downgrade').detail) !== c.events.some(e => ph.some(o => o.t < e.t && e.t - o.t < 6e5 && o.tech === '4G' && o.mnc === c.mnc))) bad.down++;
        const hit = dv.filter(d => c.events.some(e => Math.abs(e.t - d.t) <= 6e5)); if (f('device_correlation').s !== Math.max(0, ...hit.map(d => ({ reboot: 1, battery: .6, bluetooth: .3 })[d.sub]))) bad.corr++;
      }
      return { 'distance, downgrade and correlation rules equal the exhaustive search': n > 200 && Object.values(bad).every(v => v === 0) || bad };
    });
    const ms = await p.evaluate(() => { const o = {}; for (const [k, n, f] of [['50,000 readings, 40 cells, 1 per second', 50000, i => ({ cid: String(i % 40 + 1), rssi: -60 - i % 37 })], ['50,000 readings, 5,000 cells', 50000, i => ({ cid: String(i * 7 % 5000 + 1), lat: 49.7 + (i * 7 % 5000) % 71 * .005, lon: 8.4 + (i * 7 % 5000) % 73 * .007 })]]) { S.events = row(n, f, 0, 1000); const t = performance.now(); analyze(); o[k] = Math.round(performance.now() - t); } return o; });
    console.log('  analyze():', Object.entries(ms).map(([k, v]) => `${k}: ${v} ms`).join(' · ')); expect(Object.values(ms).every(v => v < 3000), 'analyze() does not scan everything once per cell (these datasets used to take 7 s and more) ' + JSON.stringify(ms));
    }),
    part('storage upgrade', async ({ p, expect, ready }) => {
    // An installation from before the history store has the version-1 database (reference cells only): it is upgraded in place.
    // Deleting the database while the app holds it open also shows that the connection gives way to a version change.
    const up = await p.evaluate(async () => {
      await Store.ready; await RefDB.open();
      const del = await new Promise(res => { const r = indexedDB.deleteDatabase('unidentified'); r.onsuccess = () => res('deleted'); r.onerror = () => res('error'); r.onblocked = () => res('blocked'); });
      const closed = RefDB.db === null; if (del !== 'deleted') return { del, closed };
      // an old version of the app in another tab: version 1, two stores, and it does not let go when asked
      const old = await new Promise((res, rej) => { const r = indexedDB.open('unidentified', 1); r.onupgradeneeded = () => { r.result.createObjectStore('ref'); r.result.createObjectStore('meta'); }; r.onerror = () => rej(r.error);
        r.onsuccess = () => { const d = r.result, tx = d.transaction(['ref', 'meta'], 'readwrite'); tx.objectStore('ref').put({ lat: 1, lon: 2, pci: null, arfcn: null, source: 'v1' }, '262-01-1-1'); tx.objectStore('meta').put({ id: 'v1', count: 1, ts: '2026-11-01T00:00:00Z' }, 'v1'); tx.oncomplete = () => res(d); tx.onerror = () => rej(tx.error); }; });
      const blocked = await RefDB.open().then(() => 'opened', e => String(e && e.message)), saved = await Store.save();
      old.close();                                               // the other tab is closed: the pending upgrade goes through
      for (let i = 0; i < 40 && !RefDB.db; i++) await new Promise(r => setTimeout(r, 50));
      return { del, closed, blocked, saved, late: !!RefDB.db && RefDB.db.version === 2 };
    });
    expect(up.del === 'deleted' && up.closed, 'the open database connection gives way to a version change (delete is not blocked)');
    expect(/another tab/.test(up.blocked || '') && up.saved === false && up.late, 'storage held by an older tab: open() rejects, nothing is written, and the connection arrives once the tab is gone');
    await p.reload(); await ready(1);
    expect(await p.evaluate(async () => { await Store.ready; const db = await RefDB.open(); return db.version === 2 && ['ref', 'meta', 'data'].every(n => db.objectStoreNames.contains(n)) && S.ref.get('262-01-1-1').source === 'v1' && (await RefDB.metas()).length === 1 && Store._ok && Store.error === null; }), 'a version-1 database is upgraded in place: stored reference cells survive, the history store is added');
    await p.evaluate(() => RefDB.clear()); await p.reload(); await ready();
    expect(await p.evaluate(async () => (await Store.ready) === 0 && !S.demo && S.events.length === 0 && S.ref.size === 0 && $('#status').textContent === 'no data yet'), 'starts empty, outside the demo, with the history store read');
    }),
    part('demo and tabs', async ({ p, expect, state }) => {
    await p.click('#btnDemo'); await p.waitForTimeout(500);
    const top = await p.evaluate(() => S.cells.slice(0, 3).map(c => ({ cid: c.cid, score: +c.score.toFixed(0), verdict: c.verdict.id, families: c.families, est: c.est && c.est.conf })));
    console.table(top);
    expect(top[0].cid === '60777' && top[0].verdict === 'rogue', 'rogue A detected');
    expect(top[1].cid === '12300051' && top[1].verdict === 'rogue', 'rogue B detected');
    expect(await p.evaluate(() => S.cells.find(c => c.cid === '12399901').score < 15), 'benign new tower stays trusted');
    expect(top[0].score >= 70 && top[0].families.length >= 3 && top[1].score >= 70, 'scoring invariants: rogue A >= 70 with >= 3 families, rogue B >= 70');
    const demo0 = await state();
    expect(demo0.demo && /^DEMO · /.test(demo0.status) && demo0.captures === 0 && await p.evaluate(() => $('#btnDemo').textContent === 'Exit demo'), 'demo is marked as a demo (status line, header button)');
    expect(await p.evaluate(async () => (await Store.save()) === false && !Store.on()), 'the demo is never saved');
    // tabs render (capture is the new one)
    for (const v of ['live', 'capture', 'cells', 'map', 'timeline', 'events', 'rules', 'refdb', 'evidence', 'report', 'settings', 'about']) {
      await p.click(`nav button[data-v=${v}]`); await p.waitForTimeout(150);
      expect(await p.evaluate(v => document.querySelector('section.view.active').id === 'v-' + v && document.querySelector('nav button.active').dataset.v === v && $('#v-' + v).textContent.trim().length > 20, v), `tab ${v} opens and has content`);
    }
    expect(await p.evaluate(() => { const nav = [...document.querySelectorAll('nav button')].map(x => x.dataset.v); return nav.indexOf('capture') === nav.indexOf('live') + 1 && !!$('#v-capture .card'); }), 'capture tab sits after Live and renders a card');
    }),
    part('live simulation', async ({ p, expect }) => {
    await p.click('#btnDemo'); await p.waitForTimeout(500);
    // live simulation fires an alert
    await p.click('nav button[data-v=live]'); await p.click('#liveStart');
    let fired = false; for (let i = 0; i < 30; i++) { await p.waitForTimeout(1000); if (await p.evaluate(() => $('#banner').classList.contains('show'))) { fired = true; break; } }
    expect(fired, 'live alert fired'); await p.evaluate(() => Live.stop());
    expect(await p.evaluate(() => S.demo && S.events.some(e => e.src === 'live') && !Store._dirty), 'the simulation runs inside the demo and marks nothing for saving');
    }),
    part('import safety', async ({ p, expect, paste, state }) => {
    await p.click('#btnDemo'); await p.waitForTimeout(500);
    // paste import + corroboration cap (appended to the demo: "add to the demo instead" ticked)
    await p.click('#btnImport'); await p.evaluate(() => { $('#impAdvanced').open = true; }); await p.fill('#paste', 'timestamp,tech,mcc,mnc,tac,cell,pci,earfcn,bandwidth,rsrp,lat,lon,neighbors,event\n2026-11-02T09:02:00Z,LTE,262,01,9999,55555,201,1300,20,-87,49.90,8.70,5,cell');
    expect(await p.evaluate(() => $('#impAppend').checked && !$('#impSandbox').checked && $('#impSandbox').parentElement.style.display !== 'none'), 'import dialog: "add to what is loaded" is the default; the demo option is offered, unticked');
    await p.evaluate(() => { $('#impAppend').checked = true; $('#impSandbox').checked = true; $('#banner').classList.remove('show'); window.__alerted = null; const f = Alerts.fire; Alerts.fire = function (c, more) { window.__alerted = { v: c.verdict.id, more }; return f.call(this, c, more); }; }); await p.click('#impPaste'); await p.waitForTimeout(400);
    expect(await p.evaluate(() => $('#banner').classList.contains('show') && window.__alerted && window.__alerted.v === 'rogue' && window.__alerted.more >= 2), 'import alerts on the worst flagged cell (Watch level and up counted)');
    expect(await p.evaluate(() => { EXT.alerts.level = 'suspicious'; const n = S.cells.filter(c => c.score >= Alerts.min()).length; EXT.alerts.level = 'watch'; return n < S.cells.filter(c => c.score >= Alerts.min()).length; }), 'alert level setting: Watch alerts on more cells than Suspicious');
    expect(await p.evaluate(() => S.cellByKey.get('262-01-9999-55555').verdict.id !== 'rogue'), 'single-family cell cannot be rogue');
    expect(await p.evaluate(() => reportMD().includes('## Evidence chain')), 'report has evidence chain');
    expect(await p.evaluate(() => S.demo && S.captures.length === 1 && S.captures[0].events === 1 && S.captures[0].kind === 'file' && S.captures[0].from === Date.parse('2026-11-02T09:02:00Z')), 'the import left a capture record (in the demo sandbox)');
    // the same row again: nothing is counted twice, no second alert, no second record
    const beforeDup = await state(); await p.evaluate(() => { window.__alerted = null; });
    await paste(HDR + '2026-11-02T09:02:00Z,LTE,262,01,9999,55555,201,1300,20,-87,49.90,8.70,5,cell', { sandbox: true });
    const afterDup = await state();
    expect(afterDup.events === beforeDup.events && afterDup.cells === beforeDup.cells && afterDup.captures === beforeDup.captures && /Nothing new/.test(afterDup.msg) && !afterDup.open, 'pasting the same row twice does not add it twice');
    expect(await p.evaluate(() => window.__alerted === null && S.cellByKey.get('262-01-9999-55555').count === 1), 'an import that adds nothing does not alert again');
    // untrusted identifiers must never reach the DOM as markup or inline handlers
    await p.click('#btnImport'); await p.evaluate(() => { $('#impAdvanced').open = true; }); await p.fill('#paste', 'timestamp,tech,mcc,mnc,tac,cell,pci,earfcn,bandwidth,rsrp,lat,lon,neighbors,event\n2026-11-02T09:03:00Z,LTE,262,01,9999,"777<img src=x onerror=""window.__pwned=1"">\'",201,1300,20,-87,49.90,8.70,5,cell');
    await p.evaluate(() => { $('#impAppend').checked = true; $('#impSandbox').checked = true; }); await p.click('#impPaste'); await p.waitForTimeout(400);
    for (const v of ['overview', 'cells', 'events']) { await p.click(`nav button[data-v=${v}]`); await p.waitForTimeout(150); }
    expect(await p.evaluate(() => !window.__pwned && S.cells.every(c => /^[0-9A-Za-z]*$/.test(c.cid + c.lac + c.mcc + c.mnc)) && !document.querySelector('[onclick*="openCell"]')), 'imported identifiers are sanitized and not in inline handlers');
    expect(await p.evaluate(() => !!S.cells.find(c => c.cid.startsWith('777img'))), 'sanitized row is still imported');
    // a hostile radio-technology string must not reach the DOM either (normTech is a whitelist)
    await p.click('#btnImport'); await p.evaluate(() => { $('#impAdvanced').open = true; }); await p.fill('#paste', 'timestamp,tech,mcc,mnc,tac,cell,pci,earfcn,bandwidth,rsrp,lat,lon,neighbors,event\n2026-11-02T09:04:00Z,"<img src=x onerror=""window.__pwned2=1"">",262,01,9999,55556,201,1300,20,-87,49.90,8.70,5,cell');
    await p.evaluate(() => { $('#impAppend').checked = true; $('#impSandbox').checked = true; }); await p.click('#impPaste'); await p.waitForTimeout(400);
    for (const v of ['cells', 'events']) { await p.click(`nav button[data-v=${v}]`); await p.waitForTimeout(150); }
    expect(await p.evaluate(() => !window.__pwned2 && S.events.filter(e => e.type !== 'device').every(e => ['2G', '3G', '4G', '5G', '?'].includes(e.tech)) && !document.body.innerHTML.includes('__pwned2')), 'technology strings are whitelisted before rendering');
    // a cipher string is escaped in the cell drawer too (it is shown in the raw-events table)
    await paste(HDR.replace('event', 'event,cipher') + '2026-11-02T09:05:00Z,LTE,262,01,9999,55557,201,1300,20,-87,49.90,8.70,5,cell,<s id=pwn3>x', { sandbox: true });
    expect(await p.evaluate(() => { openCell('262-01-9999-55557'); const ok = !document.querySelector('#drawerBody s') && $('#drawerBody').textContent.includes('<S ID=PWN3>X'); closeDrawer(); return ok; }), 'cipher text is shown as text, not markup');
    }),
    part('phone logs and joins', async ({ p, expect, paste }) => {
    await p.click('#btnDemo'); await p.waitForTimeout(500);
    // iOS sysdiagnose (CommCenter unified log decoded to text): serving cell + neighbours, not mis-sniffed as CSV
    await p.click('#btnImport'); await p.evaluate(() => { $('#impAdvanced').open = true; }); await p.fill('#paste', [
      '2026-10-05T12:37:59.100Z /System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter [com.apple.CommCenter] Sent notification to 9 (of 65) clients: cellMonitorUpdate:<SubscriptionContext id=one> info:<CellInfo info=( { band = 78; bandwidth = 100; cellID = 9123456789; mcc = 262; mnc = 1; nrarfcn = 650016; pid = 211; rat = NR; tac = 3100001; type = serving; }, { nrarfcn = 175000; pci = 122; rat = NR; rsrp = 70; type = neighbor; } )>',
      '2026-10-05T12:37:59.110Z /System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter [com.apple.CommCenter] Sending reply for request (cid=30, rid=1001): getSignalStrengthMeasurementsAsync: result=<CTSignalStrengthMeasurements 0x1000000000, rsrp=-102, snr=20>, error=(null)',
      '2026-10-05T12:37:59.120Z /System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter [com.apple.CommCenter] Index: 0, MCC: 262, MNC: 3, Band info: 1, Area code: 78, Cell ID: 3100001, EARFCN: <private>, PID: 650016'].join('\n'));
    await p.evaluate(() => { $('#impAppend').checked = true; $('#impSandbox').checked = true; }); await p.click('#impPaste'); await p.waitForTimeout(400);
    expect(await p.evaluate(() => { const c = S.cellByKey.get('262-01-3100001-9123456789'); const e = c && c.events[0]; return !!e && e.tech === '5G' && e.pci === 211 && e.arfcn === 650016 && e.bw === 100 && e.rssi === -102 && e.nbList.length === 1 && e.nbList[0].pci === 122 && e.nbList[0].rssi === -87; }), 'CommCenter cellMonitorUpdate parsed (the neighbour\'s 70 is an index: 70 - 157 dBm)');
    // the scale of the rsrp in these blocks, and the two kinds of line that name no cell of their own
    expect(await p.evaluate(() => {
      const block = o => '{ ' + Object.entries(o).map(([k, v]) => `${k} = ${v};`).join(' ') + ' }', mon = (rat, serving, ...nb) => { const out = []; AppleLog.cellMonitor(`cellMonitorUpdate:<SubscriptionContext id=one> info:<CellInfo info=( ${[block({ cellID: 21001, mcc: 262, mnc: '01', pid: 11, rat, tac: 7001, uarfcn: 1300, type: 'serving', ...serving }), ...nb.map(n => block({ type: 'neighbor', ...n }))].join(', ')} )>`, 1e12, { out, plmn: new Map() }); return out[0]; };
      const v = (rat, ...x) => mon('LTE', {}, ...x.map((rsrp, i) => ({ pci: 100 + i, rat, rsrp }))).nbList.map(n => n.rssi).join();
      const same = mon('LTE', { rsrp: 0 }, { pci: 11, uarfcn: 1300, rat: 'LTE', rsrp: 0 }), other = mon('LTE', { rsrp: 0 }, { pci: 11, uarfcn: 1550, rat: 'LTE', rsrp: 0 });
      const out = [], ctx = { out, plmn: new Map([['one', { mcc: '262', mnc: '01' }]]) }, chg = (cell, rat) => AppleLog.cellChanged(`cellChanged:<SubscriptionContext id=one> cell:{ kCTRegistrationGsmCellId = ${cell}; kCTRegistrationGsmLac = 471100; kCTRegistrationRadioAccessTechnology = kCTRegistrationRadioAccessTechnology${rat}; }`, 1e12, ctx);
      return v('NR', 1, 60, 126, 0, 127, -95) === '-156,-97,-31,,,-95' && v('LTE', 1, 5, 9, 0, 10, 40) === '-125,-85,-45,,,' && v('UMTS', 5) === '' && mon('LTE', { rsrp: 4 }).rssi === -95
        && same.neighbors === null && other.neighbors === 1
        && chg(9876543210 % 4294967296, 'LTE') === 0 && chg(9876543210, 'NR') === 1 && chg(12345678, 'LTE') === 1 && out.length === 2;
    }), 'CommCenter text: neighbour signals per technology, a repeated serving cell is no neighbour, no LTE cell with a cut 5G id');
    expect(await p.evaluate(() => { const t0 = performance.now(); for (const x of ['a'.repeat(60000), 'x='.repeat(30000)]) AppleLog.cellMonitor(`cellMonitorUpdate {type = serving;${x}}`, 1e12, { out: [], plmn: new Map() }); return performance.now() - t0 < 1000; }), 'a made-up CommCenter line of 60 KB costs no seconds');
    expect(await p.evaluate(() => !S.cellByKey.get('262-03-78-3100001')), 'redacted (argument-shifted) Index line ignored');
    // two SIMs: cellChanged carries no MCC/MNC and must take the PLMN of its own subscription, not of whichever SIM logged last
    {
      const cc = (s, body) => `2026-11-05T10:00:0${s}.000Z /System/Library/Frameworks/CoreTelephony.framework/Support/CommCenter [com.apple.CommCenter] Sent notification to 9 (of 65) clients: ${body}`;
      const changed = (id, cell, lac) => `cellChanged:<SubscriptionContext id=${id}> cell:{ kCTRegistrationGsmCellId = ${cell}; kCTRegistrationGsmLac = ${lac}; kCTRegistrationInHomeCountry = 1; kCTRegistrationIsFemtoCell = 0; kCTRegistrationRadioAccessTechnology = kCTRegistrationRadioAccessTechnologyLTE; }`;
      await paste([
        cc(0, 'cellMonitorUpdate:<SubscriptionContext id=one> info:<CellInfo info=( { band = 2; bandwidth = 100; cellID = 21001; earfcn = 900; mcc = 310; mnc = 260; pid = 11; rat = LTE; tac = 7001; type = serving; } )>'),
        cc(1, 'cellMonitorUpdate:<SubscriptionContext id=two> info:<CellInfo info=( { band = 4; bandwidth = 50; cellID = 22001; earfcn = 2000; mcc = 311; mnc = 480; pid = 12; rat = LTE; tac = 8001; type = serving; } )>'),
        cc(2, changed('one', 21002, 7001)), cc(3, changed('two', 22002, 8001)), cc(4, changed('three', 23002, 9001))].join('\n'), { sandbox: true });
      expect(await p.evaluate(() => ['310-260-7001-21001', '311-480-8001-22001', '310-260-7001-21002', '311-480-8001-22002'].every(k => S.cellByKey.has(k))), 'two SIMs: each cellChanged gets the PLMN of its own subscription');
      expect(await p.evaluate(() => !S.cells.some(c => c.cid === '21002' && c.mcc !== '310') && !S.cells.some(c => c.cid === '23002')), 'two SIMs: no cell under the other SIM\'s operator; a subscription without a known PLMN is skipped');
    }
    // an LTE reading without an area code belongs to the one known cell with that id; with two known areas it stays apart
    await paste(HDR + ['2026-11-02T11:00:00Z,LTE,262,01,5001,777001,301,1300,20,-90,49.91,8.71,4,cell', '2026-11-02T11:01:00Z,LTE,262,01,,777001,301,1300,20,-91,49.91,8.71,4,cell',
      '2026-11-02T11:02:00Z,LTE,262,01,6001,777002,302,1300,20,-92,49.92,8.72,4,cell', '2026-11-02T11:03:00Z,LTE,262,01,6002,777002,302,1300,20,-93,49.92,8.72,4,cell', '2026-11-02T11:04:00Z,LTE,262,01,,777002,302,1300,20,-94,49.92,8.72,4,cell',
      '2026-11-02T11:05:00Z,GSM,262,01,5001,7003,31,987,,-80,49.93,8.73,2,cell', '2026-11-02T11:06:00Z,GSM,262,01,,7003,31,987,,-81,49.93,8.73,2,cell'].join('\n'), { sandbox: true });
    expect(await p.evaluate(() => { const c = S.cellByKey.get('262-01-5001-777001'); return !!c && c.count === 2 && c.events.some(e => e.lacSrc === 'inferred') && !S.cellByKey.has('262-01--777001'); }), 'LTE reading without area code is merged into the one known cell with that id');
    expect(await p.evaluate(() => { const c = S.cellByKey.get('262-01--777002'); return !!c && c.count === 1 && S.cellByKey.get('262-01-6001-777002').count === 1 && S.cellByKey.get('262-01-6002-777002').count === 1; }), 'with two known areas the reading without area code stays a cell of its own');
    expect(await p.evaluate(() => { const c = S.cellByKey.get('262-01--7003'); return !!c && c.count === 1 && S.cellByKey.get('262-01-5001-7003').count === 1; }), 'area codes are never inferred for 2G');
    expect(await p.evaluate(() => { const f = S.cellByKey.get('262-01--777002').findings.find(f => f.id === 'ref_unknown'); const g = S.cellByKey.get('262-01-6001-777002').findings.find(f => f.id === 'ref_unknown'); return S.ref.size > 0 && f.applicable === false && /area code unknown/.test(f.detail) && g.applicable === true && g.s > 0; }), 'a cell without area code is not flagged by ref_unknown (a cell with one still is)');
    // GPX track joins by timestamp to the (position-less) CommCenter observation above
    await p.click('#btnImport'); await p.evaluate(() => { $('#impAdvanced').open = true; }); await p.fill('#paste', '<?xml version="1.0"?><gpx version="1.1"><trk><trkseg><trkpt lat="40.7300" lon="-73.8900"><time>2026-10-05T12:38:20Z</time></trkpt><trkpt lat="40.8000" lon="-73.9000"><time>2026-10-05T13:40:00Z</time></trkpt></trkseg></trk></gpx>');
    await p.evaluate(() => { $('#impAppend').checked = true; $('#impSandbox').checked = true; }); await p.click('#impPaste'); await p.waitForTimeout(400);
    expect(await p.evaluate(() => { const e = S.cellByKey.get('262-01-3100001-9123456789').events[0]; return S.track.length === 2 && e.lat === 40.73 && e.lon === -73.89 && e.locSrc === 'track'; }), 'GPX track joined to cell observation by time');
    // signal_outlier without neighbour lists: the windowed search must give exactly what comparing against every event gives
    expect(await p.evaluate(() => {
      const ev = S.events.filter(e => e.type !== 'device').map(e => ({ ...e, nbList: null })), r = ruleById('signal_outlier'), groups = new Map(), rat = e => e.tech === '5G' ? '4G' : e.tech;      // power is comparable within 2G, within 3G, and among LTE and 5G
      for (const e of ev) { const k = keyOf(e); if (!groups.has(k)) groups.set(k, []); groups.get(k).push(e); }
      let checked = 0;
      for (const [key, events] of groups) {
        const comp = []; for (const e of events) { if (e.rssi == null) continue; for (const o of ev) if (o.rssi != null && keyOf(o) !== key && rat(o) === rat(e) && Math.abs(o.t - e.t) < 300000) comp.push(e.rssi - o.rssi); }
        const f = evalRule(r, { key, events }, [], ev);
        if (!comp.length) { if (f.applicable) return false; continue; }
        const m = median(comp), s = clamp((m - r.p.db) / (r.p.maxdb - r.p.db), 0, 1);
        if (f.s !== s || f.detail !== `median ${m > 0 ? '+' : ''}${m.toFixed(0)} dB vs cells seen within 5 min`) return false; checked++;
      }
      return checked > 20;
    }), 'signal_outlier fallback (binary search) equals the exhaustive comparison');
    expect(await p.evaluate(() => { const a = Alerts.nid('262-01-9901-60777'), c = Alerts.nid('262-01-4711-12300051'); return a !== c && a === Alerts.nid('262-01-9901-60777') && [a, c].every(x => Number.isInteger(x) && x >= 1000 && x < 2 ** 31); }), 'notification ids come from the cell key (stable, distinct, positive 31-bit)');
    }),
    part('baseband decoders', async ({ p, expect }) => {
    // Made-up packets, written from the definitions by a script that shares no code with the decoders, against events written by hand
    const { cases } = JSON.parse(fs.readFileSync(path.join(__dirname, 'decoder-vectors.json'), 'utf8'));
    const wrong = await p.evaluate(cases => cases.flatMap(c => {
      const run = live => { const d = new ARI.Decoder(), out = []; for (const [t, sim, b, , dir] of c.packets) { const raw = typeof b === 'string' ? ARI.b64(b) : null, k = !raw ? JSON.parse(JSON.stringify(b)) : raw[0] === 1 ? { ...qmiRead(raw), sim } : ariRead(raw); d.packet(t, 'x', dir || 'ind', k); if (live) out.push(...d.drain()); }
        return { d, ev: live ? out.concat(d.drain({ flush: true })) : d.finish() }; };
      const flat = ev => JSON.stringify(ev.map(e => [e.t, e.tech, e.mcc, e.mnc, e.lac, e.cid, e.pci, e.arfcn, e.bw, e.rssi, e.neighbors, e.type, e.cipher, e.reject].map(v => v ?? '')));
      const { d, ev } = run(false), bad = []; if (flat(ev) !== JSON.stringify(c.events)) bad.push(c.name);
      for (const [k, v] of Object.entries(c.stats)) if ((k === 'truncated' ? d.truncated : d.stats[k]) !== v) bad.push(`${c.name} [${k}]`);
      if (run(true).ev.length !== ev.length) bad.push(c.name + ' (live)');
      return bad;
    }), cases);
    expect(cases.length >= 35 && wrong.length === 0, 'ARI and QMI packets decode to the events written by hand: ' + wrong.join(', '));
    // the readers never throw: what is no packet is an error record, what nobody described is 'other', what the log has cut keeps its beginning
    expect(await p.evaluate(({ ari, qmi, odd }) => {
      const bytes = s => ARI.b64(s), junk = ['', 'AQ==', 'bm8gcGFja2V0IGF0IGFsbA==', btoa('\xff'.repeat(5000))], a = ariRead(bytes(ari)), q = qmiRead(bytes(qmi)), o = qmiRead(bytes(odd));
      const refused = (read, s) => { const r = read(bytes(s)); return r.kind === 'error' && r.error.length > 0 && r.error.length <= 40; };
      return a.proto === 'ari' && a.kind === 'cells' && !a.truncated && q.proto === 'qmi' && q.kind === 'cells' && q.sim === null && q.cells[0].tech === '5G' && q.cells[0].cell === 9876543210 && o.kind === 'other' && o.label === '3/0x7001 ind' && [...junk, qmi, btoa('\0'.repeat(100))].every(s => refused(ariRead, s)) && [...junk, ari].every(s => refused(qmiRead, s))
        && qmiRead(bytes(qmi).slice(0, -3)).truncated && ariRead(bytes(ari).slice(0, -3)).truncated; }, { ari: cases.find(c => c.name.startsWith('ARI neighbour lists')).packets[0][2], qmi: cases.find(c => c.name === 'QMI cell identities').packets[2][2], odd: cases.find(c => c.name.startsWith('QMI: damaged packets')).packets[2][2] }), 'packet readers: records for packets, an error record for anything else, no exception');
    // the reader of the log archive: which entries it keeps, and the way from there to events (the reader's output is simulated)
    const cell = cases.find(c => c.name === 'QMI cell identities').packets[2][2], sig = cases.find(c => c.name === 'QMI signal').packets[2][2], ctl = cases.find(c => c.name.startsWith('QMI: damaged packets')).packets[4][2];
    const ul = await p.evaluate(async ({ cell, sig, ctl }) => {
      const E = (ct, c, m, ...d) => ({ ct, c, m, d, b: 'x', s: 'com.apple.telephony.bb', p: 'CommCenter' }), T = Date.UTC(2026, 10, 6, 11), keep = S.events;
      const lines = [E(T, 'qmux1', '3 NAS Resp 67 1', cell), E(T + 1000, 'qmux1', '3 NAS Ind 81 1', sig), E(T + 2000, 'qmux', '0 CTL Resp 34', ctl), E(T + 3000, 'qmux2', '3 <private> <private> 81 2 <private>'), E(T + 4000, 'qmux1', 'client 5 connected')];
      const u = Object.assign(Object.create(UL), { ready: true, entries: [], tsBuf: [], files: 0, private: 0, qmi: 0, over: 0, mod: { ul_parse() { }, ul_free() { }, ul_reset() { } }, _write: () => 0, _out: () => lines.map(l => JSON.stringify(l)).join('\n'), timesync: () => [], resolve: (t, b, ct) => ct });
      S.events = []; try { const n = await u.parse(new Uint8Array(1), 'x.tracev3'), r = u.finish(), ev = S.events;
        const text = Capture.explain({ info: { ul: { files: 1, ...r } } }).join(' ');
        // a recording of the live bridge holds the finished log line instead
        S.events = []; const rec = LogDecode.recording('{"unidentified":"live-recording","v":2}\n' + JSON.stringify({ t: T, c: 'qmux1', m: `QMI: Svc=0x03(NAS) Resp MsgId=0x0043 Sim=1 Bin=[${cell}]` }) + '\n' + JSON.stringify({ t: T + 1, c: '', m: `QMI: Svc=0x03(NAS) Resp MsgId=0x0043 Sim=1 Bin=['${[...ARI.b64(cell)].map(x => x.toString(16).padStart(2, '0')).join(' ').toUpperCase()}']` }));
        return { n, r, text, rec, ev: ev.map(e => [e.tech, e.mcc, e.mnc, e.lac, e.cid, e.pci, e.rssi, e.pk].join()), same: S.events.length === 2 && S.events.every(e => e.cid === '9876543210' && e.tech === '5G') };
      } finally { S.events = keep; }
    }, { cell, sig, ctl });
    expect(ul.n === 2 && ul.r.qmi === 3 && ul.r.packets === 2 && ul.r.private === 1 && ul.r.events === 2 && ul.ev.join('|') === '5G,262,01,471100,9876543210,501,,1|5G,262,01,471100,9876543210,501,-84,1', 'log archive of a Qualcomm iPhone: the packets under qmux are found, the readable ones become events: ' + JSON.stringify(ul));
    expect(/Qualcomm modem: 3 QMI packets found, 2 of a kind/.test(ul.text) && /untested on a real capture/.test(ul.text), 'the import summary says that QMI decoding is untested: ' + ul.text);
    // the reader gives only the arguments of a log line: the method name in "getSignalStrengthMeasurementsAsync: result=%@" is not among them
    const txt = await p.evaluate(async () => {
      const E = (ct, m) => ({ ct, c: 'xpc.handler', m, d: [], b: 'x', s: 'com.apple.CommCenter', p: '' }), T = Date.UTC(2026, 10, 6, 11), keep = S.events;
      const lines = [E(T, '9 65 cellMonitorUpdate:<SubscriptionContext id=one> info:<CellInfo info=(\n        {\n        band = 78;\n        cellID = 9876543210;\n        mcc = 262;\n        mnc = 01;\n        nrarfcn = 636000;\n        pid = 501;\n        rat = NR;\n        rsrp = 0;\n        tac = 471100;\n        type = serving;\n    }\n)>'), E(T + 500, '30 214206 <CTSignalStrengthMeasurements 0x1000000000, rsrp=-102, snr=20>'), E(T + 600, '30 214206 something else, rsrp=-60')];
      const u = Object.assign(Object.create(UL), { ready: true, entries: [], tsBuf: [], files: 0, private: 0, qmi: 0, over: 0, mod: { ul_parse() { }, ul_free() { }, ul_reset() { } }, _write: () => 0, _out: () => lines.map(l => JSON.stringify(l)).join('\n'), timesync: () => [], resolve: (t, b, ct) => ct });
      S.events = []; try { const n = await u.parse(new Uint8Array(1), 'x.tracev3'); u.finish(); return n + ' ' + S.events.map(e => [e.tech, e.cid, e.rssi].join()).join('|'); } finally { S.events = keep; }
    });
    expect(txt === '2 5G,9876543210,-102', 'log archive without the profile: the signal replies are found by their object, not by the method name: ' + txt);
    expect(ul.rec === 2 && ul.same, 'a live recording with QMI log lines (base64 and hex) gives the same cell');
    // both decoders, the page's and scripts/ari2cells.py, on the same packets: whole, cut at every length, changed at random
    const parity = await new Promise(res => require('child_process').execFile(process.execPath, [path.join(__dirname, 'decoder-parity.js')], (e, out, err) => res(String(out) + err)));
    expect(/PARITY OK/.test(parity), 'the page and ari2cells.py decode alike: ' + parity.slice(0, 600));
    }),
    part('alerts without a cell', async ({ p, expect, paste }) => {
    // the network is known, the cell is not. Packets of the decoder vectors: silent SMS (of SIM 1 with nothing known, of SIM 0), a cell of 310-260, a refusal
    const { cases } = JSON.parse(fs.readFileSync(path.join(__dirname, 'decoder-vectors.json'), 'utf8')), of = name => cases.find(c => c.name === name).packets, T = Date.UTC(2026, 10, 9, 17);
    const last = of('ARI: the network named last'), lost = last[0][2], silent = last[2][2], cells = last[3][2], refused = of('ARI: how long a reject is remembered')[1][2];
    const rec = (...x) => '{"unidentified":"live-recording","v":2}\n' + x.map(([s, d]) => JSON.stringify({ t: T + s * 1000, c: 'ARI', m: 'ind', d: [d] })).join('\n'), U = '310-260--0';
    const all = async (what, fn, ...a) => { const r = await p.evaluate(fn, ...a); for (const k in r) expect(r[k] === true, `${what}: ${k}${r[k] === true ? '' : ' → ' + JSON.stringify(r[k])}`); };
    const zero = /\b(?:cell|celda|Zelle)\W{0,3}0\b|(?:^|[\s>])0 · /im;
    // an entry of this kind on a trust list that an earlier version stored
    await p.evaluate(U => localStorage.setItem('unidentified.trusted', JSON.stringify({ [U]: { ts: '2026-11-01T00:00:00Z', note: '' }, '262-01-7001-12345': { ts: '2026-11-01T00:00:00Z', note: '' } })), U); await p.reload(); await p.waitForFunction(() => typeof Store !== 'undefined' && !!Store.ready && Store._ok);
    await paste(rec([0, cells], [400, silent], [401, lost]));
    await all('import', ({ U, z }) => { const o = {}, c = S.cellByKey.get(U), said = $('#toast').textContent + $('#impMsg').textContent, zero = new RegExp(z, 'im');
      o['the silent SMS is listed with the network named last'] = !!c && c.silent === 1 && c.score === 15;
      o['one that not even the network is known of is counted, in the message too'] = /1 warning sign in the log .* could not be assigned to a cell/.test($('#toast').textContent) && /1 warning sign in the log/.test($('#impMsg').textContent) || said;
      o['and not called a left-out entry as well'] = !/left out/.test(said);
      o['the alert says what is known'] = /^Watch: cell not known \(310\/260\) — Score 15/.test($('#bannerText').textContent) || $('#bannerText').textContent;
      o['an old trust list does not count for it'] = Trust.map.size === 1 && !Trust.get(U) && !Trust.map.has(U); Trust.set(U, ''); o['nor can it be put on the list'] = Trust.map.size === 1;
      const na = id => c.findings.find(f => f.id === id); o['rules that need a cell do not apply'] = ['ephemeral', 'location_model', 'baseline', 'user_trusted', 'odd_identity', 'id_conflict', 'ref_unknown'].every(id => !na(id).applicable) || c.findings.filter(f => f.applicable).map(f => f.id);
      return o; }, { U, z: zero.source });
    for (const [lang, name, one] of [['en', 'cell not known', 'an unknown cell'], ['es', 'celda desconocida', 'una celda desconocida'], ['de', 'Zelle unbekannt', 'eine unbekannte Zelle']]) {
      await all('views, ' + lang, async ({ U, lang, name, one, z }) => { const o = {}, zero = new RegExp(z, 'im'), seen = {}; setLang(lang);
        const box = s => $(s).innerText; for (const v of ['overview', 'cells', 'timeline', 'events', 'report']) { switchView(v); await new Promise(r => setTimeout(r, 60)); seen[v] = box('#v-' + v) + (v === 'timeline' ? [...document.querySelectorAll('#tl title')].map(x => x.textContent).join('\n') : ''); }
        $('#repForm').value = 'full'; $('#repForm').onchange(); await new Promise(r => setTimeout(r, 60)); seen.full = $('#repText').value + box('#repSum'); openCell(U); seen.drawer = box('#drawerBody');
        for (const v in seen) o[v] = seen[v].toLowerCase().includes((v === 'report' ? one : name).toLowerCase()) && !zero.test(seen[v]) || seen[v].slice(0, 700);
        o['no trust button, and why there is no cell'] = !$('#drawer [data-trust]') && !!$('#drawerBody .callout') && !/310-260--0/.test(seen.drawer); closeDrawer(); o['it is not counted as a cell'] = countCells(S.cells) === 1 && /\b1 (?:cell|celda|Zelle) /.test(seen.report) && !/\b2 (?:cell|celda|Zelle)/.test(seen.report); return o; }, { U, lang, name, one, z: zero.source });
    }
    await all('report data', () => { const o = {}, j = JSON.parse(reportJSON()).cells.find(c => c.key.endsWith('--0')), row = reportCSV().split('\n').find(r => r.includes('310,260,,')); setLang('en');
      o['no cell ID in JSON and CSV'] = j.cid === null && !!row && row.startsWith('watch,15,310,260,,,') || [j.cid, row]; return o; });
    // live: every new sign, not every reading, not twice the same, and neutral
    await all('live', async ({ U }) => { const o = {}, got = [], fired = [], f0 = Alerts.fire; Alerts.fire = function (c, more) { fired.push([c.key, more]); return f0.call(this, c, more); };
      window.Capacitor = { Plugins: { LocalAlert: { notify: async o => { got.push(o); }, vibrate: async () => { } } } };
      const T1 = Date.UTC(2026, 10, 9, 19), mk = (min, x) => ({ t: T1 + min * 6e4, tech: '?', mcc: '310', mnc: '260', lac: '', cid: '0', pci: null, arfcn: null, bw: null, rssi: null, lat: null, lon: null, neighbors: null, nbList: null, type: 'silent_sms', cipher: null, reject: null, src: 'live', ...x });
      const round = async (...ev) => { fired.length = got.length = 0; for (const e of ev) Live.push(e, 'x'); clearTimeout(Live._h); Live._h = null; S.events.sort((a, b) => a.t - b.t); dedupeEvents(); analyze(); Live.afterAnalyze(); await new Promise(r => setTimeout(r, 20)); return fired.map(x => x.join('+')).join(); };
      o['the first'] = await round(mk(0)) === U + '+0'; o['the next one alerts again'] = await round(mk(5)) === U + '+0';
      o['neutral: neither cell nor network'] = got.length === 1 && got[0].title === 'Unidentified' && got[0].body === 'Urgent: open the app to see what changed.' && got[0].public === true || got;
      o['the same one read twice does not'] = await round(mk(5)) === ''; o['a routine refusal does not'] = await round(mk(6, { type: 'reject', reject: 'PS reject: #22 congestion' })) === '';
      o['a real refusal does'] = await round(mk(7, { type: 'reject', reject: 'PS reject: #3 illegal UE' })) === U + '+0'; o['many at once are one alert'] = await round(mk(8), mk(9), mk(10)) === U + '+0' && got.length === 1;
      const named = x => mk(x, { cid: '5551001', lac: '4711', tech: '4G' }); o['a cell with a name alerts once'] = await round(named(11)) === '310-260-4711-5551001+0' && await round(named(12)) === '';
      const zero = min => mk(min, { mcc: '262', mnc: '01', lac: '17', tech: '2G', type: 'cell', cipher: 'A5/0', rssi: -60 }); o['a station that sends the ID 0 alerts once for its readings, like any other'] = await round(zero(12.4)) === '262-01-17-0+0' && await round(zero(12.7)) === '';
      EXT.alerts.level = 'suspicious'; o['the level holds'] = await round(mk(13)) === ''; EXT.alerts.level = 'watch';
      EXT.alerts.details = true; await round(mk(14)); o['with details the network'] = got[0].title === 'Watch: cell not known (310/260)' || got; EXT.alerts.details = false; Alerts.fire = f0; delete window.Capacitor; $('#banner').classList.remove('show');
      IOSLive.reset(); IOSLive.running = true; switchView('live'); renderLive(); o['the live view says nothing while nothing is lost'] = !$('#lostSigns') && /every new sign alerts again/.test($('#v-live').textContent);
      return o; }, { U });
    await all('live view', ({ lost, T }) => { const o = {}; for (const i of [0, 1, 2]) IOSLive.feed({ t: T + i * 1000, c: 'ARI', m: 'ind', d: [lost], i }); IOSLive.paint();
      for (const [l, x] of [['en', /^3 warning signs in the log/], ['es', /^3 señales de alerta/], ['de', /^3 Warnzeichen/]]) { setLang(l); renderLive(); o[l + ': signs without cell and network'] = x.test(($('#lostSigns') || {}).textContent); }
      setLang('en'); IOSLive.reset(); IOSLive.running = EXT.live.running = false; renderLive(); return o; }, { lost, T });
    // timeline and map
    await all('timeline and map', async ({ U }) => { const o = {}, T = Date.UTC(2026, 10, 12, 8), e = (min, cid, lat, x) => ({ t: T + min * 6e4, tech: '4G', mcc: '310', mnc: '260', lac: cid === '0' ? '' : '4711', cid, pci: null, arfcn: null, bw: null, rssi: null, lat, lon: lat && 8.6, neighbors: null, nbList: null, type: 'cell', cipher: null, reject: null, src: 'log', ...x });
      const sms = { type: 'silent_sms' }; S.track = []; S.events = [e(0, '5551001', 49.9), e(60, '0', 49.92, sms), e(120, '5551001', 49.9), e(300, '0', 50.1, sms), e(480, '0', null, sms), e(600, '5551001', 49.9)]; analyze(); const c = S.cellByKey.get(U), n = S.cellByKey.get('310-260-4711-5551001');
      switchView('timeline'); const w = k => [...document.querySelectorAll(`#tl .seg[data-key="${k}"]`)].map(r => +r.getAttribute('width'));
      o['a moment, not a period'] = w(U).join() === '1.5,1.5,1.5' || w(U); o['the cell in use goes on'] = w(n.key).length === 1 && w(n.key)[0] > 900 && n.selections === 1 || [w(n.key), n.selections];
      const rows = [...document.querySelectorAll('#v-timeline .cellrow .small:first-child')].map(x => x.textContent); o['flagged moments have one time'] = rows.length === 3 && rows.every(x => !x.includes('–')) || rows;
      o['no average place'] = c.lat === null && c.lon === null && c.spread === 0 && c.est === null && c.score === 15; switchView('map'); drawMap(true); const hits = M._hit.filter(h => h.c === c);
      o['each on the map at its own place'] = hits.length === 2 && hits.every(h => { const s = toScreen(h.e.lat, h.e.lon); return Math.abs(s.x - h.x) < .01 && Math.abs(s.y - h.y) < .01; }) && hits[0].e.lat !== hits[1].e.lat || hits.length;
      showOnMap(U); o['"Show on map" goes to the last one with a place'] = M.lat === 50.1;
      const h = (await new Promise(r => setTimeout(() => { drawMap(); r(M._hit.find(h => h.c === c && h.e.lat === 50.1)); }, 30))), b = mapEl.getBoundingClientRect(); mapEl.dispatchEvent(new PointerEvent('pointermove', { clientX: b.left + h.x, clientY: b.top + h.y, pointerId: 9 }));
      o['its label'] = /^Watch 15\ncell not known \(310\/260\) · 4G\nsilent SMS · /.test($('#tip').textContent) || $('#tip').textContent; hideTip();
      // a table with many readings that have no cell ID: neither chart nor map may need a mark for each
      S.events = Array.from({ length: 20000 }, (_, i) => e(i, '2147483647', 49.9 + i / 1e5, { cipher: 'A5/0' })); analyze(); switchView('timeline'); const k = '310-260-4711-2147483647';
      o['many readings without an ID: few bars, still listed as flagged'] = w(k).length > 500 && w(k).length <= 1000 && document.querySelectorAll('#v-timeline .cellrow').length === 30 || w(k).length;
      switchView('map'); drawMap(true); o['and one mark, the last'] = M._hit.length === 1 && M._hit[0].e === S.events[19999] || M._hit.length; showOnMap(k); showOnMap(k); o['also after "Show on map"'] = anyPlace() && M.lat === S.events[19999].lat;
      return o; }, { U });
    // in a place whose cells are known for days: nobody knows whether the unnamed one is new there
    await all('scores', () => { const o = {}, T = Date.UTC(2026, 9, 5, 17), e = (min, cid, x) => ({ t: T + min * 6e4, tech: '4G', mcc: '262', mnc: '01', lac: cid === '0' ? '' : '4711', cid, pci: null, arfcn: null, bw: null, rssi: -95, lat: 49.9, lon: 8.6, neighbors: 3, nbList: null, type: 'cell', cipher: null, reject: null, src: 'log', ...x });
      const no = { type: 'reject', reject: 'PS reject: #3 illegal UE', rssi: null, neighbors: null }, known = Array.from({ length: 96 }, (_, i) => e(-1440 * (1 + i % 4) + 20 * (i >> 2) + i % 3, String(1001 + i % 3)));
      S.track = []; S.events = [...known, e(0, '0', no), e(2, '0', no), e(4, '0', no), e(5, '0', { ...no, type: 'silent_sms', reject: null })].sort((a, b) => a.t - b.t); analyze(); const c = S.cellByKey.get('262-01--0');
      o['only its messages count'] = LocModel.ready && c.score === 27 || [LocModel.ready, c.score, c.findings.filter(f => f.applicable && f.s > 0).map(f => f.id)];
      o['neither "ephemeral" nor the location model'] = ['ephemeral', 'location_model'].every(id => !c.findings.find(f => f.id === id).applicable); return o; });
    // what goes to a server
    await all('community report', () => { const o = {}, T = Date.now() - 5 * 864e5, bad = (h, cid) => ({ t: T + h * 36e5, tech: '2G', mcc: '262', mnc: '01', lac: cid === '0' ? '' : '9901', cid, pci: null, arfcn: null, bw: null, rssi: -50, lat: 49.9, lon: 8.6, neighbors: 0, nbList: null, type: 'cell', cipher: null, reject: null, src: 'log' });
      S.events = ['60777', '0'].flatMap(cid => [bad(0, cid), { ...bad(1, cid), type: 'silent_sms' }, { ...bad(2, cid), type: 'identity' }, { ...bad(3, cid), type: 'cipher', cipher: 'A5/0' }, { ...bad(4, cid), type: 'reject', reject: '#3 illegal MS' }]); analyze(); EXT.community.endpoint = 'https://reports.example'; const c = S.cellByKey.get('262-01--0'), sent = Community.payload().cells;
      o['the entry is flagged, but only the cell is sent'] = c.score >= THRESH.suspicious && sent.length === 1 && sent[0].cid === '60777' || [c.score, sent]; c.lat = 49.9; c.lon = 8.6; o['also if it had a place'] = Community.payload().cells.length === 1; EXT.community.endpoint = ''; return o; });
    // one capture as a log and as the table of ari2cells.py: the table's texts are cut
    await all('the same capture twice', refused => { const o = {}, T = Date.UTC(2026, 10, 20, 9), log = () => { S.events.push({ t: T, tech: '4G', mcc: '262', mnc: '01', lac: '4711', cid: '5551001', pci: 1, arfcn: 1300, bw: 20, rssi: null, lat: null, lon: null, neighbors: null, nbList: null, type: 'reject', cipher: null, reject: long, src: 'log', pk: 1 }); return finishImport(1, 0, 0, { name: 'a.ndjson' }); };
      const long = 'PS registration reject by the phone: #20 MAC failure (limited service)', csv = () => { const n = S.events.length, r = importText(`timestamp,tech,mcc,mnc,tac,cell,pci,earfcn,bandwidth,rsrp,neighbors,event,cipher,reject\n2026-11-20T09:00:00.000Z,4G,262,01,4711,5551001,1,1300,20,,,reject,,${long}`, 'auto'); return finishImport(r.events, 0, 0, { name: 'a.csv', before: n }); };
      const zero = () => { S.events = []; }, one = () => S.events.length === 1 && S.events[0].reject === long || S.events.map(e => e.reject);
      zero(); log(); let v = csv(); o['log, then table'] = one() === true && /^Nothing new/.test(v.title) || [one(), v.title]; zero(); csv(); const cut = S.events[0].reject; v = log(); o['table, then log: the whole text wins'] = one() === true && cut.length === 64 && /^Nothing new/.test(v.title) || [one(), cut, v.title];
      zero(); csv(); S.events = S.events.map(e => Store.event(JSON.parse(JSON.stringify(e)))); log(); o['with a table that an earlier version stored'] = one(); zero(); log(); S.events = S.events.map(e => Store.event(JSON.parse(JSON.stringify(e)))); csv(); o['with a log that an earlier version stored'] = one();
      zero(); log(); S.events.push({ ...S.events[0], reject: 'PS registration reject by the phone: #21 SQN failure (limited service)' }); o['two causes stay two'] = dedupeEvents() === 0; return o; }, refused);
    }),
    part('records and demo sandbox', async ({ p, expect, state }) => {
    await p.click('#btnDemo'); await p.waitForTimeout(500);
    const demo0 = await state();
    // capture records and import verdicts (in the demo sandbox, so nothing of this is kept)
    expect(await p.evaluate(() => ['sysdiagnose_2026.01.02_16-00-00-0500_iPhone-OS_iPhone_24B100.tar.gz', 'iphone-logs_2026.12.25_10-15-00.tar', 'live-20261225-101500.ndjson.gz', 'cells.csv'].map(n => Capture.kindOf(n)).join() === 'sysdiagnose,logs,live,file' && Capture.record({ name: 'x.csv', net: 0, dup: 3, ref: 0, track: 0 }) === null), 'capture kind comes from the file name; an import that adds nothing leaves no record');
    expect(await p.evaluate(() => {
      const base = { name: 'x', added: 0, net: 0, dup: 0, merged: 0, bad: 0, ref: 0, track: 0, joined: 0, info: null, from: null, to: null, errors: [] }, v = o => Capture.verdict({ ...base, ...o });
      const a = v({ info: { ul: { files: 3, entries: 10, packets: 5, events: 0 }, ari: 0, binLogs: 9 } }), b = v({ info: { ul: null, ari: 12, binLogs: 9 } }), c = v({ info: { ul: null, ari: 0, binLogs: 9 } }), d = v({}), e = v({ added: 3, bad: 3 }), f = v({ added: 5, dup: 4, merged: 1 }), g = v({ added: 7, net: 4, dup: 2, merged: 1, ref: 2, track: 3, joined: 1 }), h = v({ errors: ['broken.tar.gz: not a tar archive'] });
      return !a.ok && a.guide && /not active/.test(a.lines[0]) && !b.ok && b.guide && /cannot decode/.test(b.title) && !c.ok && c.guide && /No baseband packet logs/.test(c.title) && !d.ok && !d.guide && /Nothing recognized/.test(d.title) && !e.ok && /timestamp/.test(e.title)
        && f.ok && /Nothing new — all 5 events were already stored/.test(f.title) && g.ok && g.title === 'Added 4 events (2 already stored), 2 reference cells, 3 track points (1 observation placed)' && g.lines.some(l => /1 repeat within the same second was merged/.test(l)) && !h.ok && h.lines[0] === 'broken.tar.gz: not a tar archive'
        && [a, b, c, d, e, f, g, h].every(x => typeof x.title === 'string' && Array.isArray(x.lines) && typeof x.guide === 'boolean' && !/reading|parsing|MB read/.test(x.title + x.lines.join(' ')));
    }), 'import verdicts: success, all-duplicates and each "found nothing" explanation');
    expect(await p.evaluate(() => {
      const n0 = S.events.length, k0 = S.captures.length, t = Date.parse('2026-11-03T12:00:00Z'), ev = (dt, cid) => ({ t: t + dt, tech: '4G', mcc: '262', mnc: '01', lac: '4711', cid, pci: 9, arfcn: 1300, bw: 20, rssi: -90, lat: null, lon: null, neighbors: null, nbList: null, type: 'cell', cipher: null, reject: null, src: 'log' });
      S.events.push(ev(0, '88001'), ev(400, '88001'), ev(5000, '88002'));               // what a decoder would append: the first two are the same second, same cell, same signal
      const v = finishImport(3, 0, 0, { name: 'live-20261103-120000.ndjson.gz' }), r = S.captures[S.captures.length - 1];
      for (let i = 0; i < 205; i++) Capture.record({ name: 'n' + i, net: 1, dup: 0, ref: 0, track: 0, from: null, to: null });
      return v.ok && S.events.length === n0 + 2 && S.captures.length === 200 && k0 < 200 && r.kind === 'live' && r.events === 2 && r.merged === 1 && r.dup === 0 && r.from === t && r.to === t + 5000 && S.events.every((e, i, a) => !i || a[i - 1].t <= e.t);
    }), 'finishImport() without a "before" index treats the last added events as new; repeats inside an import are merged; at most 200 records are kept');
    expect(await p.evaluate(async () => {
      const got = []; window.Capacitor = { Plugins: { LocalAlert: { notify: async o => { got.push(o); }, vibrate: async () => { } } } };
      const a = S.cells[0], c = { ...S.cells[1], score: a.score };                    // two different cells with the same score
      await Alerts.fire(a); await Alerts.fire(c); delete window.Capacitor; $('#banner').classList.remove('show');
      return got.length === 2 && got[0].id === Alerts.nid(a.key) && got[1].id === Alerts.nid(c.key) && got[0].id !== got[1].id && got[0].tag === 'unidentified.' + a.key;
    }), 'alerts for two cells with the same score do not replace each other');
    expect(await p.evaluate(() => { IMPORT_BUSY = true; const before = S.events.length; loadDemo(); $('#btnDemo').click(); const kept = S.demo && S.events.length === before; IMPORT_BUSY = false; return kept; }), 'the demo is not reloaded or left while an import is running');
    expect(await p.evaluate(() => $('#v-about').textContent.includes(RULES.length + ' explainable rules') && RULES.length === 20), 'About names the real number of rules');
    // ---- the demo is a sandbox: nothing done in it reaches the user's data or storage ----
    expect(await p.evaluate(async () => {
      await Evidence.record('demo-file.csv', new Uint8Array([1, 2, 3]), 1); Trust.set('262-01-9901-60777', 'tested in the demo');
      return Evidence.chain.length === 1 && Trust.map.size === 1 && !localStorage.getItem('unidentified.evidence') && !localStorage.getItem('unidentified.trusted') && (await Store.save()) === false;
    }), 'demo: evidence chain, allowlist and history are kept in memory only');
    await p.click('#btnDemo'); await p.waitForTimeout(300);
    const left = await state();
    expect(!left.demo && left.events === 0 && left.cells === 0 && left.ref === 0 && left.captures === 0 && left.track === 0 && left.status === 'no data yet', 'exitDemo() restores the (empty) own dataset');
    expect(await p.evaluate(() => S._stash === null && Evidence.chain.length === 0 && Trust.map.size === 0 && !$('#banner').classList.contains('show') && !$('#drawer').classList.contains('open') && EXT.live.last === null && $('#btnDemo').textContent === 'Demo'), 'exitDemo() also restores evidence chain and allowlist, and clears demo alerts');
    await p.evaluate(() => loadDemo()); await p.waitForTimeout(300);
    const demo1 = await state();
    expect(demo1.demo && demo1.events === demo0.events && demo1.cells === demo0.cells && demo1.ref === demo0.ref && demo1.captures === 0 && demo1.track === 0 && await p.evaluate(() => S.cells[0].cid === '60777' && S.cells[1].cid === '12300051'), 'loadDemo() works again and starts from a fresh demo');
    }),
    part('archive and own data', async ({ p, expect, dlg, paste, state, ready }) => {
    await p.click('#btnDemo'); await p.waitForTimeout(500);
    // iPhone sysdiagnose archive (Baseband profile active): no text cell data, but the tracev3 bodies carry ARI.09_net_cell markers.
    // Uses a real archive of your own when present; otherwise a synthetic tar.gz with the same shape exercises the same streamArchive path.
    // Newest sysdiagnose_*.tar.gz in ~/Downloads, if any (captures are gitignored and never committed).
    const dl = path.join(os.homedir(), 'Downloads');
    const real = process.env.SMOKE_SYSDIAGNOSE ? [process.env.SMOKE_SYSDIAGNOSE] : fs.existsSync(dl) ? fs.readdirSync(dl).filter(f => /^sysdiagnose_.*\.tar\.gz$/.test(f)).map(f => path.join(dl, f)).sort((a, b) => fs.statSync(b).mtimeMs - fs.statSync(a).mtimeMs) : [];
    let sd = real[0], sdReal = !!sd;
    if (!sdReal) {
      const tarEntry = (name, body) => { const h = Buffer.alloc(512); h.write(name, 0); h.write('0000644\0', 100); h.write('0000000\0', 108); h.write('0000000\0', 116); h.write(body.length.toString(8).padStart(11, '0') + '\0', 124); h.write('00000000000\0', 136); h.write('        ', 148); h.write('0', 156); h.write('ustar\0', 257); h.write('00', 263); let sum = 0; for (const b of h) sum += b; h.write(sum.toString(8).padStart(6, '0') + '\0 ', 148); return Buffer.concat([h, body, Buffer.alloc((512 - body.length % 512) % 512)]); };
      const trace = Buffer.concat(Array.from({ length: 1200 }, (_, i) => Buffer.concat([Buffer.from([0x10, 0, 0, 0, 0, 0, 0xa0, 0x60]), Buffer.from('com.apple.CommCenter\0ARI.09_net_cell\0'), Buffer.alloc(40, i & 255)])));
      const tar = Buffer.concat([tarEntry('sysdiagnose_test/system_logs.logarchive/Persist/0000000000000001.tracev3', trace), tarEntry('sysdiagnose_test/logs/Baseband/trace.acp', Buffer.alloc(4096, 0xee)), tarEntry('sysdiagnose_test/battery.csv', Buffer.from('time,level,state\n1,100,charging\n2,99,unplugged\n')), Buffer.alloc(1024)]);
      sd = path.join(tmp, 'sysdiagnose_smoke.tar.gz'); fs.writeFileSync(sd, zlib.gzipSync(tar));
    }
    // imported from inside the demo without "add to the demo instead": the import leaves the demo and goes to the user's own (empty) data
    dlg.n = 0;
    await p.click('#btnImport'); await p.evaluate(() => { $('#impAppend').checked = false; }); await p.setInputFiles('#file', sd);
    for (let i = 0; i < 300; i++) { await p.waitForTimeout(500); if (await p.evaluate(() => S._lastArchiveInfo && S._lastArchiveInfo.ari != null && /imported|ARI|binary|Nothing/.test($('#impMsg').textContent + document.body.textContent) && !/reading|parsing|MB read/.test($('#impMsg').textContent))) break; }
    const sdInfo = await p.evaluate(() => ({ events: S.events.length, ari: S._lastArchiveInfo && S._lastArchiveInfo.ari, binLogs: S._lastArchiveInfo && S._lastArchiveInfo.binLogs, ul: S._lastArchiveInfo && S._lastArchiveInfo.ul, cells: S.cells.length }));
    console.log('sysdiagnose', sdReal ? '(real archive)' : '(synthetic archive)', sdInfo);
    expect(await p.evaluate(() => !S.demo && S._stash === null && !/^DEMO/.test($('#status').textContent)) && dlg.n === 0, 'an import from the demo goes into the user\'s own data and leaves the demo (nothing to replace: no question asked)');
    if (sdReal) {
      // the built-in WebAssembly unified-log reader decodes the archive on-device: cells from ARI packets + CommCenter text
      expect(sdInfo.ul && sdInfo.ul.files > 5 && sdInfo.ul.packets > 1000, 'unified-log reader parsed the tracev3 files and found ARI packets (>1000)');
      expect(sdInfo.events > 100 && sdInfo.cells >= 3, 'real sysdiagnose decoded on-device into >100 events / >=3 cells');
      expect(await p.evaluate(() => S.events.every(e => /^\d{3}$/.test(e.mcc) && e.cid && e.t > Date.UTC(2020, 0, 1))), 'decoded events have sane identities and timestamps');
      expect(await p.evaluate(() => S.events.every(e => Number.isInteger(e.t)) && S.captures.length === 1 && S.captures[0].kind === 'sysdiagnose' && S.captures[0].events === S.events.length && S.captures[0].to > S.captures[0].from), 'decoded event times are whole milliseconds; the capture record covers the import');
    } else {
      expect(sdInfo.events === 0, 'synthetic sysdiagnose yields no cell events (battery CSV is not a cell, fake tracev3 is rejected)');
      expect(sdInfo.cells === 0 && await p.evaluate(() => $('#overlay').classList.contains('open') && $('#sdGuide').open && /No cell data in this sysdiagnose/.test($('#impMsg').textContent) && S.captures.length === 0), 'an import that finds nothing leaves no cells on screen, keeps the dialog open and explains why');
    }
    // marker count varies per capture; the synthetic archive has 1,200
    expect(sdInfo.ari > 50, 'sysdiagnose ARI.09_net_cell markers counted (>50)');
    if (sdReal) {
      // native share sheet path: the page receives a path and streams it with fetch(); emulate with a local HTTP server (CORS open)
      const http = require('http');
      const srv = http.createServer((req, res) => { const st = fs.statSync(sd); res.writeHead(200, { 'Content-Type': 'application/gzip', 'Content-Length': st.size, 'Access-Control-Allow-Origin': '*', 'Access-Control-Expose-Headers': 'Content-Length' }); fs.createReadStream(sd).pipe(res); });
      await new Promise(r => srv.listen(0, '127.0.0.1', r)); const port = srv.address().port;
      const streamed = await p.evaluate(async url => { const resp = await fetch(url); $('#impAppend').checked = false; await importFiles([{ name: 'shared.tar.gz', size: +(resp.headers.get('content-length') || 0), stream: () => resp.body, arrayBuffer: () => resp.arrayBuffer() }]); return { events: S.events.length, cells: S.cells.length, ul: S._lastArchiveInfo && S._lastArchiveInfo.ul }; }, `http://127.0.0.1:${port}/shared.tar.gz`);
      console.log('streamed (share-sheet path)', streamed);
      expect(streamed.events === sdInfo.events && streamed.cells === sdInfo.cells, 'fetch-stream import (native share sheet) matches the file import');
      // the same capture once more, added instead of replacing: every event is recognized as already stored
      const again = await p.evaluate(async url => { const resp = await fetch(url); $('#impAppend').checked = true; const v = await importFiles([{ name: 'shared.tar.gz', size: +(resp.headers.get('content-length') || 0), stream: () => resp.body, arrayBuffer: () => resp.arrayBuffer() }]); return { events: S.events.length, cells: S.cells.length, ok: v && v.ok, title: v && v.title, captures: S.captures.length }; }, `http://127.0.0.1:${port}/shared.tar.gz`);
      srv.close(); console.log('same capture imported again', again);
      expect(again.events === sdInfo.events && again.cells === sdInfo.cells && again.ok && /Nothing new/.test(again.title) && again.captures === 1, 're-importing the same sysdiagnose adds nothing');
    }
    // ---- the user's own data: replace, duplicates, reference DB, history that survives a restart ----
    dlg.accept = true; dlg.n = 0;
    await paste(own1, { append: false });                       // whatever the archive step left (nothing, or a real capture) is replaced
    expect((await state()).events === 3 && dlg.n === (sdReal ? 1 : 0), 'replace-import: asks only when there are stored events to replace');
    // reference cells: the two LTE cells above are known, the NR cell is not
    await paste(REF, { kind: 'ref' });
    const withRef = await state();
    expect(withRef.ref === 3 && withRef.events === 3 && withRef.captures === 2 && await p.evaluate(() => S.cellByKey.get('310-260-7001-40001').ref && !S.cellByKey.get('310-260-7001-50001').ref), 'reference cells imported next to the events');
    // cancelled replace: nothing changes
    dlg.accept = false; dlg.n = 0; await paste(own2, { append: false });
    const cancelled = await state();
    expect(dlg.n === 1 && cancelled.events === 3 && cancelled.ref === 3 && cancelled.captures === 2 && /cancelled/.test(cancelled.msg), 'replace-import: cancelling the question leaves everything as it was');
    expect(dlg.asked === 'Replace the 3 events stored on this device with this import?' && await p.evaluate(() => $('#impSandbox').parentElement.style.display === 'none'), 'replace-import: the question names what would be replaced; outside the demo there is no "add to the demo" option');
    // confirmed replace: the events go, the reference DB stays
    dlg.accept = true; dlg.n = 0; await paste(own2, { append: false });
    const replaced = await state();
    expect(dlg.n === 1 && replaced.events === 4 && replaced.captures === 1 && !replaced.open, 'replace-import: confirmed, the new events replace the old ones');
    expect(replaced.ref === 3, 'the reference DB is unchanged by a replace-import');
    expect(await p.evaluate(() => { const c = S.cellByKey.get('310-260-7001-40003'); return c && c.count === 3 && c.rejects === 1 && !S.cellByKey.has('310-260--40003') && !S.cellByKey.has('310-260-7001-40002'); }), 'replace-import: old cells are gone, the reading without area code joined its cell');
    // a replace-import that yields nothing: no cells left on screen, reference DB still there, dialog explains
    dlg.n = 0; await paste('this,is,not\ncell,data,at all', { append: false });
    const nothing = await state();
    expect(dlg.n === 1 && nothing.events === 0 && nothing.cells === 0 && nothing.captures === 0, 'a replace-import that yields nothing leaves S.cells.length === 0');
    expect(nothing.ref === 3 && nothing.open && /Nothing recognized/.test(nothing.msg) && nothing.status === 'no data yet', 'a replace-import that yields nothing keeps the reference DB and says what happened');
    // repeats inside one import are merged; an overlapping import only adds what is new, and says so
    await paste(HDR + ['2026-11-09T07:00:00Z,LTE,310,260,7001,40001,101,900,20,-95,40.73,-73.89,3,cell', '2026-11-09T07:00:00Z,LTE,310,260,7001,40001,101,900,20,-95,40.73,-73.89,3,cell', '2026-11-09T07:01:00Z,LTE,310,260,7001,40001,101,900,20,-96,40.73,-73.89,3,cell'].join('\n'));
    expect(await p.evaluate(() => S.events.length === 2 && S.captures.length === 1 && S.captures[0].events === 2 && S.captures[0].merged === 1 && S.captures[0].dup === 0 && $('#toast').textContent === 'Added 2 events'), 'two identical rows in one import count once');
    await paste(HDR + ['2026-11-09T07:01:00Z,LTE,310,260,7001,40001,101,900,20,-96,40.73,-73.89,3,cell', '2026-11-09T07:02:00Z,LTE,310,260,7001,40001,101,900,20,-97,40.73,-73.89,3,cell'].join('\n'));
    expect(await p.evaluate(() => S.events.length === 3 && S.captures.length === 2 && S.captures[1].events === 1 && S.captures[1].dup === 1 && S.captures[1].from === Date.parse('2026-11-09T07:01:00Z') && $('#toast').textContent === 'Added 1 event (1 already stored)'), 'an overlapping import adds only what is new; its record still covers the whole import');
    // a change made just before the page goes away is still written (no explicit save here: the page flushes on its way out)
    await p.evaluate(() => RefDB.save([...S.ref.entries()], { id: 'smoke', count: S.ref.size, ts: new Date().toISOString() }));   // reference cells from the Import dialog live in memory; store them as the Reference DB tab would
    await paste(HDR + '2026-11-09T07:03:00Z,LTE,310,260,7001,40001,101,900,20,-98,40.73,-73.89,3,cell');
    expect(await p.evaluate(() => S.events.length === 4 && Store._dirty), 'a fresh import is waiting to be saved');
    await p.reload(); await ready(3, true);
    expect(await p.evaluate(async () => (await Store.ready) === 4 && S.captures.length === 3 && S.ref.size === 3), 'an import made right before a reload is not lost');
    }),
    part('evidence chain', async ({ p, expect, ready }) => {
    const crypto = require('crypto'), sha = b => crypto.createHash('sha256').update(b).digest('hex'), row = i => `2026-11-10T08:0${i}:00Z,LTE,262,01,7001,4000${i},101,900,20,-95,49.8,8.6,3,cell\n`;
    expect(await p.evaluate(async () => { const all = Uint8Array.from({ length: 70001 }, (_, i) => i * 31 + 7 + (i >> 8)), bad = [];
      for (const n of [0, 1, 55, 56, 57, 63, 64, 65, 119, 120, 128, 1000, 70001]) for (const step of [1, 7, 64, 65, 70001]) { if (step === 1 && n > 1000) continue; const h = sha256Stream(), b = all.subarray(0, n); for (let i = 0; i < n; i += step) h.add(b.subarray(i, i + step)); const r = h.end(); if (r.size !== n || r.sha !== await Evidence.sha(b)) bad.push(n + '/' + step); }
      return bad.join(); }) === '', 'SHA-256 piece by piece gives what the browser\'s own gives');
    const head = Buffer.alloc(512), body = Buffer.from(HDR + row(1)); head.write('x/cells.csv', 0); head.write(body.length.toString(8).padStart(11, '0') + '\0', 124); head.write('0', 156);
    const tar = Buffer.concat([head, body, Buffer.alloc(512 - body.length % 512 + 1024), crypto.randomBytes(3e5)]), files = { 'a.tar': tar, 'b.tar.gz': zlib.gzipSync(tar), 'c.csv': Buffer.from(HDR + row(2)) };      // the archive ends long before the file does
    const load = f => p.evaluate(async f => { for (const [n, b] of Object.entries(f)) await importFiles([new File([Uint8Array.from(atob(b), c => c.charCodeAt(0))], n)]); return Evidence.chain.map(r => [r.name, r.size, r.sha256]); }, Object.fromEntries(Object.entries(f).map(([n, b]) => [n, b.toString('base64')])));
    const got = await load(files); expect(JSON.stringify(got) === JSON.stringify(Object.entries(files).map(([n, b]) => [n, b.length, sha(b)])), 'every import leaves the hash of the whole file, streamed or not: ' + JSON.stringify(got.map(g => g[2].slice(0, 8))));
    // what the tab says: [summary, marks of the rows]
    const tab = (edit, keep) => p.evaluate(async ([edit, keep]) => { if (keep) Evidence.chain = JSON.parse(keep); if (edit) new Function('c', edit)(Evidence.chain); switchView('evidence'); await renderEvidence(); return $('#v-evidence .kv').textContent + '|' + [...document.querySelectorAll('#v-evidence tbody td:last-child')].map(x => x.textContent).join(''); }, [edit, keep]);
    const keep = await p.evaluate(() => JSON.stringify(Evidence.chain)), fine = await tab('', keep), last = JSON.parse(keep)[2].hash;
    expect(/they fit together ✓/.test(fine) && fine.endsWith('|✓✓✓') && fine.includes(last), 'untouched records fit together, and the newest chain hash is there in full to be given to somebody: ' + fine);
    for (const e of ['c[0].size=1', 'c[1].events=99', 'c[1].seq=7', 'c[1].name="x"', 'c[2].ts="2020-01-01T00:00:00.000Z"', 'c[1].sha256=c[0].sha256', 'c.shift()', 'delete c[1].v']) { const t = await tab(e, keep); expect(/a record was changed ✗/.test(t) && !/✓\D*$/.test(t.split('|')[0]), `a changed record is noticed: ${e} → ${t}`); }
    // records of older versions: valid by their own formula, without a tick where nothing was hashed
    const v1 = []; for (const [i, [name, h]] of [['a.csv', sha('a')], ['b.tar.gz', 'streamed-not-hashed (use sha256sum)'], ['c.tar', 'too-large-to-hash-in-browser (use sha256sum)']].entries()) { const prev = i ? v1[i - 1].hash : 'genesis', ts = '2026-11-0' + (i + 1) + 'T08:00:00.000Z'; v1.push({ seq: i + 1, ts, name, size: 5, events: 1, sha256: h, prev, hash: sha([prev, h, ts, name, 5].join('|')) }); }
    await p.evaluate(c => localStorage.setItem('unidentified.evidence', c), JSON.stringify(v1)); await p.reload(); await ready(0, true); const old = await tab(); await load({ 'd.csv': Buffer.from(HDR + row(4)) }); const mixed = await tab();
    expect(/2 without a fingerprint/.test(old) && !/✓/.test(old.split('|')[0]) && old.endsWith('|✓——') && mixed.endsWith('|✓——✓') && await p.evaluate(() => Evidence.chain[3].v === 2 && document.querySelectorAll('#v-evidence tbody tr')[1].textContent.includes('no fingerprint')), 'records of older versions stay valid; one without a hash has no tick: ' + old + ' / ' + mixed);
    expect(/a record was changed/.test(await tab('c[0].size=6', JSON.stringify(v1))), 'a changed record of an older version is noticed too');
    const none = 'sha256-unavailable'; expect((await tab('', JSON.stringify([{ seq: 1, ts: 'x', name: 'a.csv', size: 5, events: 1, sha256: none, prev: 'genesis', hash: none }]))).endsWith('|—'), 'a record made on plain http by an older version is not called changed');
    // plain http has no crypto.subtle
    const http = await p.evaluate(async h => { Evidence.reset(); Object.defineProperty(crypto, 'subtle', { value: undefined, configurable: true }); await importFiles([new File([h], 'e.csv')]); const v = await Evidence.verify(); delete crypto.subtle; return [Evidence.chain[0].sha256, v[0].ok, (await Evidence.verify())[0].ok].join(); }, HDR + row(5));
    expect(http === sha(HDR + row(5)) + ',true,true', 'without crypto.subtle the same fingerprint comes out: ' + http);
    const fp = await p.evaluate(async () => { const f = async () => { const x = await Evidence.fingerprintEvents(); return x; }, a = await f(), missed = []; for (const [k, v] of Object.entries({ t: 1, rssi: -40, bw: 1.4, neighbors: 0, cipher: 'EEA0', reject: '#3', type: 'reject', value: 'x' })) { const o = S.events[0][k]; S.events[0][k] = v; if (await f() === a) missed.push(k); if (o === undefined) delete S.events[0][k]; else S.events[0][k] = o; } await Store.save(); return { a, missed: missed.join(), again: await f() === a, named: reportMD().includes(`version 2): ${a}`) && JSON.parse(reportJSON()).evidence.fingerprintVersion === 2 }; });
    expect(fp.missed === '' && fp.again && fp.named, 'the dataset fingerprint covers encryption, rejects, neighbours and bandwidth, and its version is named: ' + JSON.stringify(fp)); await p.reload(); await ready(0, true); expect(await p.evaluate(() => Evidence.fingerprintEvents()) === fp.a, 'it is the same after a restart');
    }),
    part('what a file may change', async ({ p, expect, dlg, ready }) => {
    const add = (files, kind = 'auto') => p.evaluate(async ([files, kind]) => { $('#impKind').value = kind; $('#impAppend').checked = true; const v = await importFiles(Object.entries(files).map(([n, t]) => new File([t], n))); $('#impKind').value = 'auto'; return v && [v.ok, v.title, ...v.lines].join(' | '); }, [files, kind]), refs = () => p.evaluate(() => S.ref.size), row = (i, x) => `2026-11-10T08:0${i}:00Z,LTE,262,01,7001,4000${i},101,900,20,-95,49.8,8.6,3,${x || 'cell'}\n`;
    const LIST = 'mcc,mnc,lac,cell,lat,lon,range,samples\n262,01,7001,40001,49.8,8.6,1000,12\n262,01,7001,40002,49.8,8.6,1000,9\n', OCID = 'radio,mcc,net,area,cell,unit,lon,lat,range,samples,changeable,created,updated,averageSignal\nLTE,262,1,7001,40003,0,8.6,49.8,1000,5,1,1500000000,1700000000,0\n';
    dlg.n = 0; dlg.accept = false; let v = await add({ 'my_scan.csv': LIST }); expect(dlg.n === 1 && /contains a list of 2 known towers/.test(dlg.asked) && await refs() === 0 && /list of known towers was not used/.test(v), 'a list of towers nobody asked for is used only after a question: ' + dlg.asked + ' / ' + v);
    dlg.n = 0; v = await add({ 'a.csv': LIST, 'b.csv': OCID, 'c.csv': HDR + row(1) }); expect(dlg.n === 1 && /list of 3 known towers/.test(dlg.asked) && await refs() === 0 && /Added 1 event/.test(v) && /was not used/.test(v), 'one question for all lists of an import; the rest of it is added: ' + dlg.asked + ' / ' + v);
    dlg.n = 0; dlg.accept = true; v = await add({ 'b.csv': OCID }); expect(dlg.n === 1 && /with 1 known tower\./.test(dlg.asked) && await refs() === 1 && /1 reference cell/.test(v), 'after a yes the list is used: ' + v);
    dlg.n = 0; await add({ 'my_scan.csv': LIST }, 'ref'); expect(dlg.n === 0 && await refs() === 3, 'no question when the file type "Reference cell database" was chosen');
    await p.evaluate(async () => { S.ref.clear(); await RefDB.clear(); switchView('refdb'); await renderRefDB(); }); dlg.accept = false; for (const [n, t] of [['x.csv', LIST], ['y.csv', OCID]]) { await p.setInputFiles('#refFile', { name: n, mimeType: 'text/csv', buffer: Buffer.from(t) }); await p.waitForFunction(() => /stored/.test($('#refMsg').textContent)); } expect(dlg.n === 0 && await refs() === 3, 'nor in the Reference DB tab'); dlg.accept = true;
    // what an imported text says is text in the full report, not a link, a picture or a tag
    const md = await p.evaluate(async h => { S.events = []; await importFiles([new File([h], '![a](http://e.example/a.png)<img src=x>`_*.csv')]); return { full: reportMD(), short: reportMD({ redact: true }), hash: Evidence.chain[Evidence.chain.length - 1] }; }, HDR.replace('event', 'event,cipher,reject') + [1, 2, 3].map(i => `2026-11-10T08:0${i}:00Z,GSM,262,01,9901,60777,,,,-45,,,0,reject,A5/0,"cause unknown <img src=//e.example/r.png> [x](//e.example)"\n`).join(''));
    const live = md.full.match(/(^|[^\\])(<img|!\[|\]\()/gm); expect(md.full.split('e.example').length > 3 && !live && !md.short.includes('e.example'), 'imported text is escaped in the full report and absent from the short one: ' + JSON.stringify(live)); expect(md.full.includes(`sha256=${md.hash.sha256} chain=${md.hash.hash}`) && md.full.includes('[rejects]') && md.full.includes('area 9901'), 'hashes and ids can still be copied from it');
    // one line of a foreign log may name cell, cause and subscriber
    const log = await p.evaluate(() => { const f = l => { S.events = []; importText('2026-11-10T10:00:00Z CommCenter LTE registration reject mcc=262 mnc=01 ' + l, 'auto', 'modem.log'); return S.events.map(e => [e.cid, e.reject, rejectCause(e.reject).code].join()).join(); };
      return ['cell=70000210 cause 5 imsi 001010123456789 number 0001234567890', 'cell=7 cause: illegal MS imsi 001010123456789', 'cell 999999999999 cause 5', 'cell=68719476735 cause code 22', 'cell=7 cause=PLMN_NOT_ALLOWED', 'cell=7 cause EMM_CAUSE_15 imei 000000000000000', 'cell=7 cause 0x0F'].map(f).join('|'); });
    expect(log === '70000210,5,5|7,illegal MS imsi,3||68719476735,code 22,22|7,PLMN_NOT_ALLOWED,11|7,EMM_CAUSE_15 imei,15|7,0x0F,', 'a text log gives the cause, not what stands behind it: ' + log);
    // stored values are data as well: markup in them is shown, never run, and an impossible time does not stop anything
    expect(await p.evaluate(async h => { const x = '<img src=x onerror="window.__pwn=1">'; Evidence.chain = [{ v: 2, seq: x, ts: x, name: x, size: x, events: x, sha256: x, prev: x, hash: x }]; await renderEvidence(); S.events = []; await importFiles([new File([h], 'a.csv')]); const k = S.cells[0].key; S.ref.set(k, { lat: 1, lon: 2, pci: x, arfcn: x, source: x }); openCell(k); await new Promise(r => setTimeout(r, 200)); closeDrawer();
      await new Promise(async res => { const db = await RefDB.open(), tx = db.transaction('ref', 'readwrite'); tx.objectStore('ref').put({ lat: '49.8', lon: 8.6, pci: x, arfcn: '900', source: 'x' }, k); tx.oncomplete = res; }); S.ref.clear(); await RefDB.loadAll(); const r = S.ref.get(k); Evidence.reset();
      Live.onReading({ t: 9e15, tech: 'LTE', mcc: '262', mnc: '01', lac: 5, cid: 77, pci: x, arfcn: x, bw: x, rssi: '-90', neighbors: [] }); const e = S.events[S.events.length - 1]; EXT.time = 'utc'; analyze(); reportMD(); S.events.pop(); const t = fmtT(9e15) + fmtUTC(NaN); EXT.time = 'local';
      return !window.__pwn && r.lat === 49.8 && r.arfcn === 900 && Number.isNaN(r.pci) && e.pci === null && e.arfcn === null && e.bw === null && e.rssi === -90 && e.t <= Date.now() && t === ''; }, HDR + row(1)), 'stored records, reference cells and live readings: numbers are numbers, markup is inert, an impossible time is left out');
    // a crafted capture: with times shown in UTC an impossible date used to end saving and alerts
    const T = 'sysdiagnose_9999.01.01_10-00-00+0000_iPhone-OS_iPhone_24B100', entry = (n, t) => { const h = Buffer.alloc(512), b = Buffer.from(t); h.write(n.slice(T.length + 1), 0); h.write(T, 345); h.write(b.length.toString(8).padStart(11, '0') + '\0', 124); h.write('0', 156); return Buffer.concat([h, b, Buffer.alloc((512 - b.length % 512) % 512)]); };
    const stub = v => Buffer.concat([entry(`${T}/logs/MCState/Shared/profile-${'a'.repeat(64)}.stub`, `<?xml version="1.0"?><plist version="1.0"><dict><key>PayloadIdentifier</key><string>com.apple.basebandlogging</string>${v}</dict></plist>`), entry(`${T}/cells.csv`, HDR + row(2)), Buffer.alloc(1024)]).toString('base64');
    const dates = await p.evaluate(async ([a, b, h]) => { EXT.time = 'utc'; const f = async s => { EXT.capture.profile = null; S.events = []; await importFiles([new File([Uint8Array.from(atob(s), c => c.charCodeAt(0))], 'x.tar')]); const p = EXT.capture.profile; return [p.state, p.installed, p.expires, p.seen <= Date.now(), S.captures[S.captures.length - 1].taken <= Date.now()].join(); }; const o = [await f(a), await f(b)];
      await importFiles([new File([h], 'good.csv')]); o.push(S.events.length); Capture.setProfile({ state: 'absent', src: 'device', seen: Date.now() }); o.push(Capture.profile().state); EXT.time = 'local'; o.push(await Store.save()); return o.join('|'); }, [stub('<key>InstallDate</key><real>8640000000000000</real>'), stub('<key>InstallDate</key><date>9998-12-30T10:00:00Z</date><key>RemovalDate</key><date>9999-01-06T10:00:00Z</date>'), HDR + row(3)]);
    expect(dates === 'active,,,true,true|active,,,true,true|2|absent|true', 'dates that cannot be true are left out, newer knowledge wins, saving goes on: ' + dates);
    await p.evaluate(() => { extSave(); const s = JSON.parse(localStorage.getItem('unidentified.ext')); s.capture.profile = { state: 'active', installed: Date.parse('9998-12-30'), expires: Date.parse('9999-01-06'), src: 'capture', seen: Date.parse('9999-01-01') }; localStorage.setItem('unidentified.ext', JSON.stringify(s)); }); await p.reload(); await ready(3, true);
    expect(await p.evaluate(() => Capture.profile().state === 'unknown'), 'a stored profile from the future is dropped at start');
    if (!LOOKUP) { skip('the request to Apple, and reading its answers'); return; }
    // Capacitor would add the phone's own language and region to the request to Apple
    const hdr = await p.evaluate(async () => { let h; window.Capacitor = { isNativePlatform: () => true, Plugins: { CapacitorHttp: { request: async o => { h = o.headers; return { status: 200, data: btoa('\0\x01') }; } } } }; try { await ALS.query({ mcc: '262', mnc: '01', lac: '1', cid: '5', tech: '4G' }); } finally { delete window.Capacitor; } return h; });
    expect(hdr['Accept-Language'] === 'en-US,en;q=0.9', 'the lookup at Apple does not send the language of the phone: ' + JSON.stringify(hdr));
    // the request, and an answer (3G and unknown cell, 4G, 5G, a Wi-Fi network, a cell without a radius), written with Google's protobuf library from GrapheneOS's apple_wps.proto; all identities are made up
    const als = await p.evaluate(async () => { const hex = b => Array.from(b, x => x.toString(16).padStart(2, '0')).join(''), un = h => Uint8Array.from(h.match(/../g), x => parseInt(x, 16)), b64 = h => btoa(String.fromCharCode(...un(h))), o = {}; let sent;
      const A = '000100000001000000dd0a25088602100118f1a20420da362a120880bedcd9121080cbec9e0318840760c41358dc52602112110a0b323a303a303a303a303a3112021803b20129088602100118b96020d9362a17088091fad4121080e2f5e5fcffffffff0118f40360dc0b30940a3865b2012e088602100118ba6020d9362a21088098f7f8bcffffffff01108098f7f8bcffffffff0118ffffffffffffffffff01ba0119088602100118ab0420dc362a0c088098a1e3121080a5b1a803c20127088602100118818080801020db362a13088095c1a1edffffffff011080f8cea303182830f2a71a';
      window.Capacitor = { isNativePlatform: () => true, Plugins: { CapacitorHttp: { request: async q => { sent = q; return { status: 200, data: b64(A) }; } } } };
      try { o.got = (await ALS.query({ mcc: '262', mnc: '01', lac: '7001', cid: '12345', tech: '4G' })).map(c => Object.values(c).join(' ')).join(' | '); } finally { delete window.Capacitor; }
      o.sent = hex(Uint8Array.from(atob(sent.data), c => c.charCodeAt(0))); o.how = [sent.url, sent.method, sent.dataType, sent.responseType].join(' ');
      o.lists = ['2G', '3G', '4G', '5G'].map(tech => hex(ALS.build({ mcc: '262', mnc: '01', lac: '', cid: '4294967297', tech })).slice(108, 112)).join(); o.big = hex(ALS.build({ mcc: '262', mnc: '01', lac: '', cid: '4294967297', tech: '5G' })).includes('18818080801020');
      o.bad = [A.slice(0, -2), A.slice(0, 60), A.slice(0, 20) + '0b', A.slice(0, 20) + '0aff'].map(h => { try { return ALS.parse(un(h)).length; } catch (e) { return e.message; } }).join(); return o; });
    expect(als.sent === '00010008656e2d55535f55530013636f6d2e6170706c652e6c6f636174696f6e64000b31352e342e323445323438000000010000002aca010b088602100118b96020d9368a02190a106d61634f5331352e342f323445323438120561726d3634' && als.how === 'https://gs-loc.apple.com/clls/wloc POST file arraybuffer', 'the question to Apple holds one cell and nothing about the phone: ' + als.sent + ' ' + als.how);
    expect(als.got === 'gsm 262 01 7002 70001 50.2 8.7 900 2500 33 10588 | lte 262 01 7001 12345 50.1 -8.6 500 1500 101 1300 | nr 262 01 7003 4294967297 -50.3 8.8 40   431090', 'its answer is read; a cell it does not know, or without a radius, is not a tower: ' + als.got);
    expect(als.lists === '0a0d,0a0d,ca01,ea01' && als.big && als.bad === 'truncated,truncated,wire type 3,truncated', 'every network type goes into its own list, and a damaged answer is refused: ' + JSON.stringify([als.lists, als.big, als.bad]));
    }),
    part('lists of towers', async ({ p, expect, dlg, ready }) => {
    // a long list is kept as numbers (a pack): what it answers must be what the short way, one object for each tower, answers
    const HEAD = 'radio,mcc,net,area,cell,unit,lon,lat,range,samples,changeable,created,updated,averageSignal', rnd = (s => () => (s = s * 48271 % 2147483647) / 2147483647)(7), rows = [];
    for (let i = 0; i < 4000; i++) rows.push([['GSM', 'UMTS', 'LTE', 'NR', 'CDMA', 'WIMAX'][i % 6], [262, 310, 311][i % 3], [1, 410, 2, 260][i % 4], Math.floor(rnd() * 16777215), Math.floor(rnd() * (i % 6 === 3 ? 68719476735 : 268435455)), '', (rnd() * 360 - 180).toFixed(6), (rnd() * 180 - 90).toFixed(6), 1000, 5, 1, 1, 1, 0].join(','));
    rows.push('LTE,262,1,100,5,,8.1,50.1,1,1,1,1,1,0', 'LTE,262,1,100,5,,8.2,50.2,1,1,1,1,1,0');      // the later one counts
    const BAD = ['LTE,262,1,100,6,,,,1,1,1,1,1,0', 'LTE,262,1,16777216,7,,8,50,1,1,1,1,1,0', 'LTE,262,1,100,8,,8,91,1,1,1,1,1,0', 'LTE,26,1,100,9,,8,50,1,1,1,1,1,0', 'LTE,262,x,100,10,,8,50,1,1,1,1,1,0', 'short,1', 'x'.repeat(5000)], text = HEAD + '\r\n' + rows.slice(0, 2000).concat(BAD, rows.slice(2000)).join('\r\n');
    const r = await p.evaluate(async ([gz, text, good, sum]) => {
      const bytes = Uint8Array.from(atob(gz), c => c.charCodeAt(0)), cut = (b, n) => new ReadableStream({ start(c) { for (let i = 0; i < b.length; i += n) c.enqueue(b.slice(i, i + n)); c.close(); } }), o = {}, short = new Map(RefDB.parseOpenCellID(good, 'L'));
      RefDB.SHORT = 1000; await RefDB.clear(); S.ref = new RefMap(); o.n = await RefDB.importStream(cut(bytes, 97), 'L'); const pack = S.ref.packs[0];
      const same = m => { const bad = []; for (const [k, v] of short) { const g = m.get(k); if (!g || !m.has(k) || Math.abs(g.lat - v.lat) > 1e-9 || Math.abs(g.lon - v.lon) > 1e-9 || g.radio !== (RADIOS.includes(v.radio) ? v.radio : '') || g.source !== 'L' || refHasPos(g) !== refHasPos(v)) bad.push(k); } return bad.length; };
      o.wrong = same(S.ref); o.size = S.ref.size; o.map = [...S.ref].length; o.none = ['262-01-100-6', '262-01-100-8', '262-01-16777216-7', '262-01-100-', '262-1-100-5', '999-01-1-1', ''].filter(k => S.ref.has(k)); o.last = S.ref.get('262-01-100-5').lat; o.sorted = pack.a.every((x, i) => !i || pack.a[i - 1] < x || (pack.a[i - 1] === x && pack.b[i - 1] <= pack.b[i]));
      o.ref = !!refOf('262', '001', '100', '5'); const box = [{ lat: 10, lon: -20 }, { lat: 40, lon: 60 }], inBox = [...short].filter(([, v]) => v.lat >= 10 && v.lat <= 40 && v.lon >= -20 && v.lon <= 60).map(x => x[0]).sort().join(); o.within = [...S.ref.within(...box)].map(x => x[0]).sort().join() === inBox && inBox.length > 100;
      S.ref.set('262-01-100-5', { lat: 1, lon: 1, source: 'import' }); o.own = S.ref.get('262-01-100-5').lat; S.ref.delete('262-01-100-5');
      for (const n of [1, 5]) { const m = new RefMap(), b = new TextEncoder().encode(text), d = new TextDecoder(); let i = 0; m.addPack(await RefDB.pack(async () => i >= b.length ? null : d.decode(b.slice(i, i += n * 1000 + 1), { stream: true }), 'L')); o['pieces' + n] = same(m); }
      await RefDB.importStream(cut(bytes, 5000), 'L'); o.again = S.ref.packs.length === 1 && S.ref.size === o.size; o.kept = (await RefDB.metas()).map(m => m.id + ' ' + m.count).join(); S.ref = new RefMap(); o.stored = await RefDB.loadAll(); o.back = same(S.ref); return o;
    }, [zlib.gzipSync(text).toString('base64'), text, [HEAD, ...rows].join('\n')]);
    expect(r.wrong === 0 && r.pieces1 === 0 && r.pieces5 === 0 && r.n === 4002 && r.size === 4002 && r.map === 0 && r.sorted, 'a long list answers like a short one, however it arrives: ' + JSON.stringify(r)); expect(!r.none.length && r.last === 50.2 && r.own === 1 && r.ref && r.within, 'rows without a place or with impossible numbers are left out; the map finds what is in view');
    expect(r.again && r.kept === 'L 4002' && r.stored === 4002 && r.back === 0, 'loaded again it replaces itself, and it is there after a restart');
    // the page in a browser: OpenCelliD lets no web page read its files, so it does not ask
    expect(await p.evaluate(async () => { const real = window.fetch; let asked = 0; window.fetch = () => { asked++; return Promise.reject(new Error('x')); }; switchView('refdb'); await renderRefDB(); const e = await RefDB.download('262', 'pk.x').catch(e => e.message); window.fetch = real; return $('#refDl').disabled && /does not let web pages/.test($('#refWeb').textContent) && /does not let web pages/.test(e) && !asked; }), 'a browser says how to get the file instead of trying');
    // in the app: its native side fetches the file
    await p.addInitScript(() => { const X = window.__t = { calls: [], files: {}, next: null }; window.Capacitor = { convertFileSrc: f => URL.createObjectURL(new Blob([X.files[f]])), Plugins: { CellCapture: { addListener: async () => ({ remove() { } }), start: async () => ({}), stop: async () => { }, status: async () => ({ running: false, why: '' }), notify: async () => ({}), vibrate: async () => { }, forget: async () => { },
      downloadTowers: async o => { X.calls.push(['downloadTowers', o]); if (X.next instanceof Error) throw X.next; X.files['/box/1/x.csv.gz'] = X.next; return { path: '/box/1/x.csv.gz', name: 'x.csv.gz', size: X.next.length }; }, releaseFile: async o => { X.calls.push(['releaseFile', o]); } } } }; });
    await p.reload(); await ready(4002); const press = (gz, lang = 'en') => p.evaluate(async ([gz, lang]) => { __t.calls = []; __t.next = gz.error ? new Error(gz.error) : Uint8Array.from(atob(gz), c => c.charCodeAt(0)); setLang(lang); switchView('refdb'); await renderRefDB(); $('#refMcc').value = '310'; $('#refToken').value = 'pk.secret'; $('#refMsg').textContent = ''; $('#refDl').click(); const busy = $('#refDl').disabled; for (let i = 0; i < 300 && ($('#refDl').disabled || !$('#refMsg').textContent || /…$/.test($('#refMsg').textContent)); i++) await new Promise(r => setTimeout(r, 20)); const msg = $('#refMsg').textContent; setLang('en'); return { msg, busy, calls: JSON.stringify(__t.calls), ref: S.ref.size, free: !$('#refDl').disabled, web: !!$('#refWeb') }; }, [gz, lang]);
    const gz = t => zlib.gzipSync(t).toString('base64'), plain = t => Buffer.from(t).toString('base64'), BOTH = '[["downloadTowers",{"mcc":"310","token":"pk.secret"}],["releaseFile",{"path":"/box/1/x.csv.gz"}]]', had = await p.evaluate(() => S.ref.size);
    await p.evaluate(() => { RefDB.SHORT = 1e5; }); let a = await press(gz(HEAD + '\nLTE,310,260,1,2,,-73.9,40.7,1,1,1,1,1,0\n')); expect(had === 4002 && a.busy && a.free && !a.web && a.calls === BOTH && a.ref === had + 1 && /1 cell stored/.test(a.msg), 'the app fetches the list, reads it and gives the file back: ' + JSON.stringify(a));
    for (const [t, lang, want] of [['INVALID_TOKEN', 'en', /does not accept this token/], ['INVALID_TOKEN', 'de', /nimmt diesen Token nicht an/], ['RATE_LIMITED', 'es', /dos veces al día/], ['Some <b>new</b> reason', 'en', /did not send a file: Some  b new  b  reason/]]) { a = await press(plain(JSON.stringify({ status: 'error', message: t })), lang); expect(want.test(a.msg) && !/network|red |Netz/.test(a.msg) && a.calls === BOTH && a.ref === had + 1, `an answer that is no file is explained (${t}, ${lang}): ` + a.msg); }
    for (const n of [1, 9000]) { a = await press(plain('<!DOCTYPE html>\n' + '<p>Down for maintenance, back soon</p>\n'.repeat(n))); expect(/this is not a list of towers/.test(a.msg) && a.calls === BOTH && a.ref === had + 1, 'a web page is no list, short or long: ' + a.msg); }
    await p.evaluate(() => { RefDB.SHORT = 4e6; });
    a = await press({ error: 'no connection to opencellid.org' }, 'de'); expect(/^Das hat nicht geklappt: keine Verbindung zu opencellid\.org\. Ist das Netz gesperrt/.test(a.msg) && a.free && !/secret/.test(a.msg), 'no connection: ' + a.msg);
    dlg.accept = true; expect(await p.evaluate(async () => { switchView('refdb'); await renderRefDB(); $('#refClear').click(); for (let i = 0; i < 100 && S.ref.size; i++) await new Promise(r => setTimeout(r, 20)); return S.ref.size === 0 && await RefDB.loadAll() === 0; }), 'clearing takes the long lists with it');
    }),
    part('history', async ({ p, expect, dlg, paste, state, ready }) => {
    const mine = await buildOwn({ p, paste, dlg });
    expect(dlg.n === 0 && mine.events.length === N && mine.captures.length === K && mine.track.length === 1 && mine.status.startsWith(`my data · ${K} captures · ${N} events · `), `own dataset built from several imports (${N} events, ${K} capture records, 1 track point)`);
    expect(await p.evaluate(() => S.events.some(e => e.type === 'device') && S.events.some(e => e.src === 'sdr' && e.cid.includes('-')) && S.events.some(e => e.lacSrc === 'inferred' && e.locSrc === 'track') && S.events.some(e => e.nbList && e.nbList.length === 1 && e.nbList[0].pci === 105 && e.nbList[0].rssi === -105) && S.cells.some(c => c.score > 0)), 'own dataset has a device event, an SDR cell, an inferred area code, a track-joined position, a neighbour list and a scored cell');
    expect(await p.evaluate(() => Store._dirty && Store.on()), 'imports mark the history for saving');
    // Store.touch(): debounced; throttle=true leaves a pending save alone
    expect(await p.evaluate(async () => {
      Store.touch(5000); const h1 = Store._h; Store.touch(20000, true); const left = Store._h === h1; Store.touch(60); const moved = Store._h !== h1 && Store._dirty;
      await new Promise(r => setTimeout(r, 400)); return left && moved && !Store._dirty && Store._h === null && Store.saved > 0;
    }), 'Store.touch() debounces; with throttle a pending save is left alone');
    // new settings are kept with the others
    await p.evaluate(() => { EXT.time = 'utc'; EXT.store.keep = true; EXT.capture.remind = false; EXT.capture.pending = { at: 1798200000000 }; EXT.alerts.sound = false; extSave(); });
    // the reference cells came through the Import dialog (memory only): store them the way the Reference DB tab does, so they are back after a reload too
    expect(await p.evaluate(async () => { await RefDB.save([...S.ref.entries()], { id: 'smoke', count: S.ref.size, ts: new Date().toISOString() }); return (await Store.save()) === true && !Store._dirty && Store.saved > 0; }), 'Store.save() writes the history');
    await p.reload(); await ready(3, true);
    const back = await snapshot(p);
    expect(await p.evaluate(() => {
      const ok = EXT.time === 'utc' && EXT.store.keep === true && EXT.capture.remind === false && EXT.capture.pending.at === 1798200000000 && EXT.capture.profile === null && EXT.alerts.sound === false && EXT.alerts.notify === true && fmtT(Date.UTC(2026, 10, 3, 14, 2)) === '2026-11-03 14:02Z';
      EXT.time = 'local'; const local = !fmtT(Date.UTC(2026, 10, 3, 14, 2)).endsWith('Z');
      localStorage.setItem('unidentified.ext', JSON.stringify({ theme: 'dark', time: 'bogus', store: 'x', capture: null })); extLoad();   // junk and missing values keep the defaults
      const defaults = EXT.time === 'local' && EXT.store.keep === true && EXT.capture.remind === false && EXT.alerts.level === 'watch';
      EXT.capture.remind = true; EXT.capture.pending = null; EXT.alerts.sound = true; extSave(); return ok && local && defaults;
    }), 'settings time / store / capture / alerts.sound survive a reload; junk values keep the defaults');
    expect(await p.evaluate(async n => (await Store.ready) === n && !S.demo && $('#toast').textContent.startsWith(`Restored ${n} events`), N), `after a reload the stored history is restored (${N} events) and the user is told`);
    expect(JSON.stringify(back.events) === JSON.stringify(mine.events), 'restored events are identical to the saved ones');
    expect(JSON.stringify(back.captures) === JSON.stringify(mine.captures) && JSON.stringify(back.track) === JSON.stringify(mine.track) && back.name === mine.name, 'capture records, track and dataset name are restored');
    expect(JSON.stringify(back.cells) === JSON.stringify(mine.cells) && back.status === mine.status, 'verdicts are recomputed to the same result after a reload');
    // re-importing what is already stored adds nothing after a restart either (also for the reading whose area code was inferred)
    await paste(own2);
    expect((await state()).events === N && /Nothing new/.test(await p.evaluate(() => $('#toast').textContent)), 'after a reload, re-importing stored rows still adds nothing');
    // the capture tab lists the imports
    await p.click('nav button[data-v=capture]'); await p.waitForTimeout(150);
    expect(await p.evaluate(k => document.querySelectorAll('#v-capture tbody tr').length === k && S.captures.length === k, K), 'capture tab lists the capture records');
    }),
    part('history and demo', async ({ p, expect, dlg, paste, ready }) => {
    const mine = await buildOwn({ p, paste, dlg }); await p.evaluate(() => Store.save());
    // the demo next to real data: own data waits, comes back untouched, and a reload during the demo finds the real data
    await p.evaluate(() => loadDemo()); await p.waitForTimeout(300);
    expect(await p.evaluate(n => S.demo && S.cells[0].cid === '60777' && S._stash.events.length === n && S._stash.ref.size === 3 && S.captures.length === 0 && S.track.length === 0, N), 'demo opened next to real data: the real data waits aside');
    await p.evaluate(() => exitDemo()); await p.waitForTimeout(200);
    const backFromDemo = await snapshot(p);
    expect(JSON.stringify(backFromDemo.events) === JSON.stringify(mine.events) && JSON.stringify(backFromDemo.cells) === JSON.stringify(mine.cells) && backFromDemo.ref === 3 && backFromDemo.captures.length === K && backFromDemo.track.length === 1, 'leaving the demo brings the real data back exactly as it was');
    // "Start simulation" with real data loaded: the replay runs in the demo, never as fake live readings in the user's own dataset
    await p.click('nav button[data-v=live]'); await p.click('#liveStart'); await p.waitForTimeout(1800);
    expect(await p.evaluate(n => S.demo && S._stash.events.length === n && EXT.live.running && S.events.some(e => e.src === 'live') && document.querySelector('section.view.active').id === 'v-live', N), 'the live simulation moves into the demo instead of replaying into real data');
    await p.evaluate(() => exitDemo()); await p.waitForTimeout(200);
    expect(await p.evaluate(n => !S.demo && S.events.length === n && !S.events.some(e => e.src === 'live') && !EXT.live.running && EXT.live.sim === null, N) && JSON.stringify((await snapshot(p)).events) === JSON.stringify(mine.events), 'leaving the demo stops the simulation and the real data has no simulated readings');
    await p.evaluate(() => loadDemo()); await p.waitForTimeout(200);
    await p.reload(); await ready(3, true);
    expect(await p.evaluate(async n => (await Store.ready) === n && !S.demo && S.events.length === n && !S.cells.some(c => c.cid === '60777') && !/DEMO/.test($('#status').textContent), N) && JSON.stringify((await snapshot(p)).events) === JSON.stringify(mine.events), 'the demo is never restored after a reload; the real data is');
    }),
    part('history and native bridges', async ({ p, expect, dlg, paste, ready }) => {
    await buildOwn({ p, paste, dlg }); await p.evaluate(() => Store.save());
    // native bridges (faked): the iOS track recorder is asked for points newer than the last one in memory; a real capture never records into the demo
    expect(await p.evaluate(async () => {
      const asked = []; window.Capacitor = { Plugins: { LocationTrack: { getTrack: async o => { asked.push(o.since); return { points: [{ t: Date.parse('2026-11-11T09:07:10Z'), lat: 40.762, lon: -73.892, acc: 30 }] }; } } } };
      const last = S.track[S.track.length - 1].t, n1 = await TrackNative.pull(), n2 = await TrackNative.pull(); delete window.Capacitor;
      return n1 === 1 && n2 === 0 && asked[0] === last && asked[1] === Date.parse('2026-11-11T09:07:10Z') && S.track.length === 2;
    }), 'TrackNative.pull() asks for points newer than the last track point');
    expect(await p.evaluate(async n => {
      const calls = { listen: 0, start: 0 }; let deliver = null;
      window.Capacitor = { Plugins: { CellCapture: { requestPermissions: async () => ({}), addListener: async (name, fn) => { calls.listen++; deliver = fn; return { remove() { } }; }, start: async () => { calls.start++; }, stop: async () => { } } } };
      loadDemo(); const inDemo = S.demo;
      await Live.start(); const leftDemo = !S.demo && S.events.length === n; await Live.stop(); await Live.start();
      deliver({ t: Date.parse('2026-11-12T10:00:00Z'), tech: 'LTE', mcc: '310', mnc: '260', lac: '7001', cid: '40009', pci: 109, rssi: -90, neighbors: [] });
      const got = S.events.length === n + 1 && S.events.some(e => e.src === 'live' && e.cid === '40009');
      loadDemo(); const refused = !S.demo;                       // a running real capture keeps the demo closed
      await Live.stop(); delete window.Capacitor;
      return inDemo && leftDemo && got && refused && calls.listen === 1 && calls.start === 2 && Store._dirty;
    }, N), 'a native capture leaves the demo, records into the user\'s own data, and registers its listener once');
    await p.waitForTimeout(3000);                                // the reading is analyzed 2.5 s after it arrives, and saved
    expect(await p.evaluate(() => S.cellByKey.has('310-260-7001-40009') && Store._dirty && !!Store._h), 'the live reading is analyzed and queued for saving');
    // erase: the stored record goes; a reload gives an empty app
    expect(await p.evaluate(async () => (await Store.erase()) === true && !Store._dirty && Store.saved === null), 'Store.erase() deletes the stored history');
    await p.reload(); await ready(3);
    expect(await p.evaluate(async () => (await Store.ready) === 0 && S.events.length === 0 && S.cells.length === 0 && S.captures.length === 0 && S.track.length === 0 && $('#status').textContent === 'no data yet'), 'after Store.erase() a reload gives an empty app');
    // with the history switched off nothing is written
    expect(await p.evaluate(async () => { EXT.store.keep = false; const off = !Store.on() && (await Store.save()) === false; Store.touch(); const idle = !Store._dirty; EXT.store.keep = true; await RefDB.clear(); return off && idle; }), 'history switched off: nothing is saved');
    }),
    part('android bridge', async ({ p, expect, ready }) => {
    // the CellCapture plugin, faked: what the page does with the service's buffer, answers, states and settings
    await p.addInitScript(() => {
      const X = window.__x = { calls: [], on: {}, running: false, buffer: [], status: () => ({}), answer: async () => ({ running: true, restricted: false }) }, log = (n, r) => async o => { X.calls.push([n, o]); return r; };
      window.Capacitor = { convertFileSrc: f => URL.createObjectURL(new Blob([(X.files || {})[f] || X.file])), Plugins: { CellCapture: {
        addListener: async (n, f) => { (X.on[n] = X.on[n] || []).push(f); if (n === 'reading') for (const r of X.buffer.splice(0)) f(r); return { remove() { } }; },
        start: async o => { X.calls.push(['start', o]); const r = await X.answer(); X.running = true; return r; }, stop: async () => { X.running = false; }, status: async () => ({ running: X.running, why: '', ...X.status() }),
        notify: log('notify', { shown: true }), vibrate: log('vibrate'), forget: log('forget'), releaseFile: log('releaseFile'), openAppSettings: log('openAppSettings'), openLocationSettings: log('openLocationSettings') } } };
      X.cell = (sec, o) => ({ t: Date.parse('2026-11-12T10:00:00Z') + sec * 1000, tech: '4G', mcc: '262', mnc: '01', lac: 100, cid: 1000, pci: 7, rssi: -90, neighbors: [{ cid: '', pci: 9, rssi: -100 }], src: 'live', ...o });
      X.buffer = [X.cell(0), X.cell(5, { cid: 1001 })];
    });
    await p.reload(); await ready(); await p.waitForTimeout(300);
    expect(await p.evaluate(() => S.events.length === 2 && !EXT.live.running && __x.on.reading.length === 1), 'readings buffered by a capture that has ended since are fetched at start');
    await p.evaluate(async () => { switchView('live'); __x.answer = async () => { throw Object.assign(new Error('Location is switched off.'), { code: 'LOCATION_OFF' }); }; await Live.start(); });
    expect(await p.evaluate(() => !EXT.live.running && /Location is switched off/.test($('#v-live .callout.warn').textContent)), 'a refused start says what is in the way');
    await p.click('#liveFix');
    expect(await p.evaluate(async () => { const opened = __x.calls.pop()[0]; __x.answer = async () => { throw new Error('<img src=x onerror=alert(1)>'); }; await Live.start(); return opened === 'openLocationSettings' && !$('#v-live img') && !$('#liveFix'); }), 'its button opens the right settings page; an unknown error is shown as text');
    const opts = await p.evaluate(async () => {
      __x.answer = async () => ({ running: true, restricted: true }); __x.calls = []; await Live.start(); const warned = /Restricted/.test($('#v-live .callout.warn').textContent) && !!$('#liveFix'); __x.answer = async () => ({});
      $('#liveInt').value = 10; $('#liveInt').onchange({ target: $('#liveInt') }); $('#alNotify').click(); switchView('settings'); window.confirm = () => false; $('#setKeep').click(); await new Promise(r => setTimeout(r, 50));
      const o = __x.calls.filter(c => c[0] === 'start').map(c => c[1]); EXT.store.keep = true; EXT.alerts.notify = true; EXT.live.interval = 5; extSave(); switchView('live'); return { warned, o };
    });
    expect(opts.warned, 'battery use set to Restricted: the page says that the capture will end in the background');
    expect(JSON.stringify(opts.o) === JSON.stringify([[5000, true, true], [10000, true, true], [10000, false, true], [10000, false, false]].map(([intervalMs, alerts, buffer]) => ({ intervalMs, alerts, buffer, hidden: 'Urgent: open the app to see what changed.' }))), 'interval, alerts and "keep my history" reach the running service: ' + JSON.stringify(opts.o));
    expect(await p.evaluate(() => { Live.limited = false; const s = o => __x.on.state.forEach(f => f(o)), c = () => ($('#v-live .callout.warn') || {}).textContent || ''; s({ running: true, why: 'LOCATION_OFF' }); const off = c(); s({ running: true, why: 'NO_CELL' }); const none = c(); s({ running: true, why: '' }); return /switched off/.test(off) && /no cell/.test(none) && c() === ''; }), 'a capture that records nothing says why, and stops saying it');
    // notifications refused: no alert can come, and the capture goes on unseen after the app is closed
    expect(await p.evaluate(async () => {
      const c = () => ($('#v-live .callout.warn') || {}).textContent || '', wait = () => new Promise(r => setTimeout(r, 30)), seen = () => { document.dispatchEvent(new Event('visibilitychange')); return wait(); };
      __x.answer = async () => ({ running: true, restricted: false, notifications: false }); __x.status = () => ({ notifications: false }); await Live.start(); const said = c(), says = /after you close the app/.test($('#v-live').textContent);
      __x.calls = []; $('#liveFix').click(); const opened = __x.calls.some(c => c[0] === 'openAppSettings'); __x.status = () => ({ notifications: true }); await seen(); const on = c(); __x.status = () => ({ notifications: false }); await seen(); const off = c(); __x.status = () => ({}); await seen();
      return says && /Notifications are off/.test(said) && /goes on unseen/.test(said) && opened && on === '' && off === said && c() === '';
    }), 'notifications refused: the page says that there are no alerts and that the capture goes on unseen, and notices when the setting changes');
    // what an alert shows to everybody who sees the phone
    expect(await p.evaluate(async () => {
      const last = () => __x.calls.filter(c => c[0] === 'notify').pop()[1], c = { key: '262-01-100-4711', cid: '4711', score: 74, verdict: VERDICTS[VERDICTS.length - 1], findings: [] };
      EXT.lang = 'de'; __x.calls = []; await Alerts.fire(c); const n = last(), banner = $('#bannerText').textContent; EXT.lang = 'en'; await Alerts.fire(c); const e = last(); $('#v-live #alDetails').click(); await Alerts.fire(c); const d = last(), start = __x.calls.filter(c => c[0] === 'start').pop()[1]; $('#alDetails').click(); $('#banner').classList.remove('show');
      return n.title === 'Unidentified' && /^Dringend/.test(n.body) && n.public === true && !/4711|74/.test(n.title + n.body) && /4711/.test(banner) && /^Urgent/.test(e.body) && /4711/.test(d.title) && /74/.test(d.body) && !d.public && start.hidden === '' && EXT.alerts.details === false;
    }), 'a notification only says that it is urgent, unless the user allows details; the banner in the app has them');
    expect(await p.evaluate(async () => {
      let a = { title: 'Dropped to 2G', body: 'Phone fell back from 4G to GSM cell 60. 2G cannot authenticate the network. Consider airplane mode.', t: Date.parse('2026-11-12T10:00:00Z') }; __x.status = () => { const alert = a; a = null; return alert ? { alert } : {}; }; __x.calls = [];
      EXT.lang = 'es'; __x.on.state.forEach(f => f({ running: true, why: '' })); await new Promise(r => setTimeout(r, 30)); const t = $('#bannerText').textContent, open = $('#banner').classList.contains('show'); EXT.lang = 'en'; $('#banner').classList.remove('show'); __x.status = () => ({});
      return open && /2G/.test(t) && /60/.test(t) && !/Phone fell|Dropped|cannot|airplane/.test(t) && t.includes(fmtT(Date.parse('2026-11-12T10:00:00Z'))) && !__x.calls.some(c => c[0] === 'notify');
    }), 'an alert the service raised while the page was away is shown in the app, in its language, with its time');
    expect(await p.evaluate(() => {
      const f = r => __x.on.reading[0](r), dev = () => S.events.filter(e => e.type === 'device'), A = 'a'.repeat(16), B = 'b'.repeat(16), N = 'c'.repeat(16);
      f(__x.cell(10, { wifiBssid: A, wifiSsid: N, battery: 80 })); f(__x.cell(15, { wifiBssid: B, wifiSsid: N })); for (let i = 0; i < 6; i++) f(__x.cell(20 + 5 * i, { wifiBssid: i % 2 ? A : B, wifiSsid: N, battery: 80 })); f(__x.cell(60, { wifiBssid: 'd'.repeat(16), wifiSsid: 'e'.repeat(16) }));
      const d = dev(); return d.length === 1 && d[0].sub === 'wifi' && d[0].detail.includes(B);
    }), 'Wi-Fi: only an access point not met before counts, not roaming between known ones or a change of network');
    expect(await p.evaluate(() => { const at = Date.parse('2026-11-12T09:50:00Z'); __x.on.reading[0](__x.cell(65, { rebooted: at })); const d = S.events.filter(e => e.sub === 'reboot'); return d.length === 1 && d[0].t === at; }), 'a reboot is dated to the start of the phone, not to the next reading');
    expect(await p.evaluate(() => { __x.on.reading[0](__x.cell(70, { reject: 15, cid: 1002 })); analyze(); const c = S.cellByKey.get('262-01-100-1002'); return c.rejects === 1 && c.events[0].reject === '#15' && c.findings.find(f => f.id === 'rejects').applicable; }), 'a registration reject read by the service (Android 15+) counts as one');
    // device correlation: no Bluetooth claim, and an imported Bluetooth event adds nothing
    expect(await p.evaluate(() => { const r = ruleById('device_correlation'), c = S.cellByKey.get('262-01-100-1000'), f = {}, t = c.events[0].t; evalCorrelation(c, { dev: devIndex([{ t, type: 'device', sub: 'bluetooth', value: 'x' }]) }, f); const g = {}; evalCorrelation(c, { dev: devIndex([{ t, type: 'device', sub: 'reboot', value: '' }]) }, g); return !/bluetooth/i.test(r.desc + r.fp) && f.s === 0 && g.s === 1 && r.w === 12; }), 'device correlation makes no claim about Bluetooth devices');
    expect(await p.evaluate(async () => {
      await Live.stop(); if (Live._h) { clearTimeout(Live._h); Live._h = null; } const n = S.events.length; __x.calls = []; __x.asked = []; let yes = false; window.confirm = t => { __x.asked.push(t); return yes; };
      __x.file = 'timestamp,tech,mcc,mnc,tac,cell,rsrp\n2026-11-12T11:00:00Z,LTE,262,01,100,1003,-90\n'; const share = () => { __x.on.fileOpened.forEach(f => f({ name: 'a.csv', path: '/data/x/UnidentifiedInbox/1/a.csv', size: 81234 })); return SHARED_FILES; };
      await share(); const no = S.events.length === n && !Evidence.chain.some(r => r.name === 'a.csv') && __x.calls.map(c => c[0]).join() === 'releaseFile'; yes = true; __x.calls = []; await share();
      const both = S.events.length === n + 1 && __x.calls.some(c => c[0] === 'releaseFile'), q = __x.asked.join('|'); __x.on.fileOpened.forEach(f => f({ name: 'big.csv', error: 'too large' })); await SHARED_FILES; return no && both && q === Array(2).fill('Another app sends the file “a.csv” (79 KB). Add it to your data?').join('|') && __x.asked.length === 2;
    }), 'a file from another app is imported only after a question with its name and size; refused, it is released');
    expect(await p.evaluate(async () => {
      S.events = S.events.filter(e => e.cid !== '1003'); const n = S.events.length; __x.calls = [];
      await Promise.all(__x.on.fileOpened.map(f => f({ name: 'a.csv', path: '/data/x/UnidentifiedInbox/1/a.csv', size: 80 })));
      const c = __x.calls.find(c => c[0] === 'releaseFile'); return S.events.length === n + 1 && !!c && c[1].path === '/data/x/UnidentifiedInbox/1/a.csv';
    }), 'a shared file is imported and then released, so that the copy in the app cache goes');
    expect(await p.evaluate(async () => {
      const csv = cid => `timestamp,tech,mcc,mnc,tac,cell,rsrp\n2026-11-12T11:00:00Z,LTE,262,01,100,${cid},-90\n`, box = '/data/x/UnidentifiedInbox/', gone = () => __x.calls.filter(c => c[0] === 'releaseFile').map(c => c[1].path);
      __x.calls = []; __x.files = { [box + '2/b.csv']: csv(1004), [box + '3/c.csv']: csv(1005) }; for (const f of ['2/b.csv', '3/c.csv']) __x.on.fileOpened.forEach(g => g({ name: f.slice(2), path: box + f, size: 80 }));
      for (let i = 0; i < 100 && gone().length < 2; i++) await new Promise(r => setTimeout(r, 50));
      return [1004, 1005].every(c => S.events.filter(e => String(e.cid) === String(c)).length === 1) && gone().join() === box + '2/b.csv,' + box + '3/c.csv';
    }), 'a second file shared while the first is imported waits for it: both are read before they are released');
    expect(await p.evaluate(async () => { window.confirm = q => { __x.asked = q; return true; }; __x.calls = []; return (await eraseHistory()) && JSON.stringify(__x.calls.find(c => c[0] === 'forget')) === '["forget",{"all":false}]' && S.events.length === 0 && /map tiles you looked at/.test(__x.asked) && !/browser/.test(__x.asked); }), '"Delete my history" also clears what the native side keeps');
    // "Erase everything" ends with the native side, which closes the app: by then the page's own storage must be empty. When Android refuses, the user hears it
    await p.evaluate(() => { localStorage.setItem('unidentified.ocid', 'pk.x'); Trust.set('262-01-1-1', ''); window.Capacitor.Plugins.CellCapture.forget = async o => { sessionStorage.setItem('seen', JSON.stringify([o, Object.keys(localStorage), EXT.live.running, __x.asked])); throw new Error('no'); }; EXT.live.running = __x.running = true; eraseAll(); });
    await p.waitForFunction(() => sessionStorage.getItem('seen') && typeof Store !== 'undefined' && Store._ok && !Store.gone && /except/.test($('#toast').textContent), null, { timeout: 15000 });
    const all = JSON.parse(await p.evaluate(() => sessionStorage.getItem('seen'))); expect(all[0].all === true && all[1].join() === 'unidentified.erased' && all[2] === false && /The app closes/.test(all[3]) && await p.evaluate(() => /phone settings/.test($('#toast').textContent) && !Trust.map.size && !localStorage.getItem('unidentified.ocid')), '"Erase everything": the page empties its storage, then asks Android, and says when that refuses: ' + JSON.stringify(all));
    }),
    part('localhost', async ({ ctx, expect }) => {
    // served from localhost (as the desktop bridge does) the page works and does not register the service worker
    {
      const http = require('http'), www = WWW, files = { '/sw.js': 'text/javascript', '/manifest.webmanifest': 'application/manifest+json', '/icon-512.png': 'image/png' };
      const srv = http.createServer((req, res) => { const u = req.url.split('?')[0], f = files[u] ? u : '/index.html'; res.writeHead(200, { 'Content-Type': files[f] || 'text/html' }); fs.createReadStream(path.join(www, f)).pipe(res); });
      await new Promise(r => srv.listen(0, '127.0.0.1', r));
      const p2 = await ctx.newPage(); const errs2 = []; p2.on('pageerror', e => errs2.push(e.message));
      await p2.goto(`http://127.0.0.1:${srv.address().port}/index.html`); await p2.waitForTimeout(800);
      expect(await p2.evaluate(async () => 'serviceWorker' in navigator && (await navigator.serviceWorker.getRegistrations()).length === 0 && (await Store.ready) === 0 && Store._ok && $('#status').textContent === 'no data yet') && !errs2.length, 'on 127.0.0.1 the page starts cleanly and registers no service worker');
      await p2.close(); srv.close();
    }
    }),
    part('opened as a file', async ({ expect }) => {
      // in Chromium every local HTML file can read what a page opened as a file stores: nothing is kept there without a yes of its own, whatever the older setting says
      const c = await b.newContext(), q = await c.newPage(), asked = []; let yes = false; q.on('dialog', d => { asked.push(d.message()); (yes ? d.accept() : d.dismiss()).catch(() => { }); }); q.on('pageerror', e => expect(false, e.message)); const url = 'file://' + path.resolve(__dirname, '../www/index.html'), other = path.join(tmp, 'other.html'); fs.writeFileSync(other, '<p>x');
      const up = async () => { await q.waitForFunction(() => typeof Store !== 'undefined' && !!Store.ready && Store._ok); await q.waitForTimeout(200); }, open = async () => { await q.goto(url); await up(); };
      const spy = async () => { const o = await c.newPage(); await o.goto('file://' + other); const r = await o.evaluate(async () => { const db = await new Promise((ok, no) => { const r = indexedDB.open('unidentified'); r.onsuccess = () => ok(r.result); r.onerror = no; }), n = {}; for (const s of db.objectStoreNames) n[s] = await new Promise(ok => { const r = db.transaction(s).objectStore(s).count(); r.onsuccess = () => ok(r.result); }); db.close(); return [n.data || 0, n.ref || 0, ['evidence', 'trusted'].filter(k => localStorage.getItem('unidentified.' + k)).join('+')].join('/'); }); await o.close(); return r; };
      const fill = () => q.evaluate(async h => { await importFiles([new File([h + '2026-11-10T08:00:00Z,LTE,262,01,7001,12345,101,900,20,-95,50.1,8.6,3,cell'], 'a.csv')]); Trust.set('262-01-7001-12345', ''); S.ref.set('262-01-1-1', { lat: 1, lon: 1, source: 'x' }); await RefDB.save([...S.ref], { id: 'x', count: 1, ts: '' }); await Store.flush(); }, HDR);
      await open(); await q.evaluate(() => { localStorage.setItem('unidentified.ext', '{"store":{"keep":true}}'); }); await q.reload(); await up(); await fill();
      expect(await spy() === '0/0/' && await q.evaluate(() => { const cap = (switchView('capture'), $('#v-capture').textContent); switchView('settings'); return S.events.length === 1 && Evidence.chain.length === 1 && !$('#setKeep').checked && /opened as a file/.test($('#v-settings').textContent) && /they are gone when the page closes/.test(cap); }), 'nothing is stored, and the settings say why: ' + await spy());
      { const o = await c.newPage(); await o.goto('file://' + other); await o.evaluate(() => localStorage.setItem('unidentified.ext', '{"store":{"keep":true,"keepFile":true},"map":{"tiles":true}}')); await q.waitForTimeout(200); await o.close(); expect(await q.evaluate(() => { const r = !Store.wanted() && !EXT.map.tiles; extSave(); return r; }), 'another local file cannot switch the history or the street tiles on in the open app'); }
      expect(await q.evaluate(async () => { switchView('evidence'); switchView('refdb'); await new Promise(r => setTimeout(r, 200)); return /records are not kept/.test($('#v-evidence').textContent) && /gone when the page closes/.test($('#v-refdb').textContent) && !/stored on this device/.test($('#v-refdb').textContent); }), 'the Evidence and Reference tabs do not claim to store');
      await q.evaluate(() => switchView('settings')); await q.click('#setKeep'); expect(asked.length === 1 && /Any other HTML file/.test(asked[0]) && await q.evaluate(() => !$('#setKeep').checked && !Store.wanted()), 'switching it on asks first; no means off'); yes = true; await q.click('#setKeep'); await q.waitForTimeout(1500);
      expect(await spy() === '1/1/evidence+trusted', 'after a yes everything that waited in memory is stored: ' + await spy());
      // a history from before this rule: shown, said, not added to, and deleted by the button
      await q.evaluate(() => { localStorage.setItem('unidentified.ext', '{"store":{"keep":true}}'); Store.touch = () => { }; Store._dirty = false; }); await q.reload(); await up(); expect(await q.evaluate(() => S.events.length === 1 && /not kept any more/.test($('#toast').textContent) && (switchView('settings'), /earlier history is still stored/.test($('#v-settings').textContent))), 'an earlier history is loaded, and the user is told');
      await q.evaluate(() => { Trust.set('262-01-7001-99999', ''); Trust.del('262-01-7001-12345'); }); expect(await q.evaluate(() => localStorage.getItem('unidentified.trusted')) === null, 'while it is off no tower is added to the stored list, and one that was removed goes'); await q.click('#setErase'); await q.waitForFunction(() => $('#toast').textContent === 'Erased'); expect(await spy() === '0/1/', '"Delete my history" removes it: ' + await spy());
      await c.close();
    }),
    part('erasing in a browser', async ({ expect }) => {
      // both buttons on an address that other pages use as well
      const http = require('http'), srv = http.createServer((q, r) => { r.writeHead(200, { 'Content-Type': 'text/html' }); fs.createReadStream(path.join(WWW, 'index.html')).pipe(r); }); await new Promise(r => srv.listen(0, '127.0.0.1', r)); const c = await b.newContext(), q = await c.newPage(), asked = []; q.on('dialog', d => { asked.push(d.message()); d.accept().catch(() => { }); }); q.on('pageerror', e => expect(false, e.message));
      const up = () => q.waitForFunction(() => typeof Store !== 'undefined' && !!Store.ready && Store._ok), left = () => q.evaluate(async () => { const n = {}, db = await RefDB.open(); for (const s of ['ref', 'meta', 'data']) n[s] = await new Promise(ok => { const r = db.transaction(s).objectStore(s).getAllKeys(); r.onsuccess = () => ok(r.result.join()); }); return { ...n, ls: Object.keys(localStorage).sort().join(), dbs: (await indexedDB.databases()).map(d => d.name).sort().join(), caches: (await caches.keys()).join() }; });
      if (!LOOKUP) skip('answers from Apple among what is erased'); try {
        await q.goto(`http://127.0.0.1:${srv.address().port}/`); await up();
        const fill = () => q.evaluate(async h => { localStorage.setItem('other.app', '1'); await new Promise(ok => { indexedDB.open('other').onsuccess = e => { e.target.result.close(); ok(); }; }); await caches.open('other'); await importFiles([new File([h + '2026-11-10T08:00:00Z,LTE,262,01,7001,12345,101,900,20,-95,50.1,8.6,3,cell'], 'MARKER.csv')]); Trust.set('262-01-7001-12345', ''); S.ref.set('262-01-1-1', { lat: 1, lon: 1, source: 'OpenCelliD MCC 262' }); await RefDB.save([...S.ref], { id: 'OpenCelliD MCC 262', count: 1, ts: '' }); if (typeof ALS !== 'undefined') { S.ref.set('262-01-7001-12345', { lat: 50.1, lon: 8.6, source: 'ALS' }); await ALS.store(); }
          EXT.capture.profile = { state: 'active', seen: 1 }; Capture.pending({ at: Date.now() }); M._me = { lat: 50.1, lon: 8.6 }; $('#paste').value = '12345'; $('#impLoc').value = '50.1, 8.6'; S.filter.q = '12345'; Object.assign(M, { z: 16, lat: 50.1, lon: 8.6 }); EXT.community.token = 'tok'; saveSettings(); extSave(); switchView('refdb'); await Store.save(); }, HDR);
        await fill(); await q.waitForSelector('#refToken'); await q.fill('#refToken', 'pk.x'); await q.dispatchEvent('#refToken', 'change'); expect(await q.evaluate(() => $('#refToken').type === 'password' && localStorage.getItem('unidentified.ocid') === 'pk.x'), 'the OpenCelliD token is hidden and kept'); await q.fill('#refToken', ''); await q.dispatchEvent('#refToken', 'change'); expect(await q.evaluate(() => localStorage.getItem('unidentified.ocid')) === null, 'emptying the field removes the token'); await q.evaluate(() => { localStorage.setItem('unidentified.ocid', 'pk.x'); switchView('settings'); });
        await q.click('#setErase'); await q.waitForFunction(() => $('#toast').textContent === 'Erased'); let r = await left();
        expect(r.data === '' && r.ref === '262-01-1-1' && r.meta === 'OpenCelliD MCC 262' && r.ls === 'other.app,unidentified.ext,unidentified.ocid,unidentified.settings', '"Delete my history" leaves settings, token and tower list, nothing else: ' + JSON.stringify(r)); expect(/browser may keep map tiles/.test(asked[0]) && /keeps settings, tokens, tower lists and the offline map/.test(asked[0]), 'its question says what stays: ' + asked[0]);
        expect(await q.evaluate(async () => { let seen = $('#drawer').textContent; for (const v of ['overview', 'cells', 'timeline', 'events', 'map', 'report', 'evidence', 'refdb', 'live', 'capture', 'settings']) { switchView(v); await new Promise(r => setTimeout(r, 60)); seen += $('#v-' + v).innerText; } return !/12345|MARKER/.test(seen) && !$('#paste').value && !$('#impLoc').value && !S.filter.q && !M._me && !M.lat && !M.lon && !S.events.length && !S.cells.length && !S.captures.length && !Evidence.chain.length && !Trust.map.size && [...S.ref.keys()].join() === '262-01-1-1' && !EXT.capture.pending && !EXT.capture.profile && EXT.community.token === 'tok' && !JSON.parse(localStorage.getItem('unidentified.ext')).capture.pending; }), 'and nothing of it is left on the page or in the settings');
        await q.reload(); await up(); await fill(); await q.evaluate(() => { switchView('settings'); window.__old = true; }); await q.click('#setEraseAll'); await q.waitForFunction(() => !window.__old && typeof Store !== 'undefined' && Store._ok && /like new/.test($('#toast').textContent)); r = await left();
        expect(r.ref + r.meta + r.data === '' && r.ls === 'other.app' && r.dbs === 'other,unidentified' && r.caches === 'other' && await q.evaluate(() => !S.events.length && !S.ref.size && !EXT.community.token), '"Erase everything" starts like new and leaves alone what other pages on this address store: ' + JSON.stringify(r)); expect(/^Erase everything\? .*settings, tokens, trusted towers, tower lists and the offline map\..*browser may keep map tiles/.test(asked[1]), 'its question: ' + asked[1]);
        // erased while the history is still being read: it must not arrive afterwards
        await fill(); const t = await c.newPage(); t.on('dialog', d => d.accept().catch(() => { })); await t.addInitScript(() => { const get = IDBObjectStore.prototype.get; IDBObjectStore.prototype.get = function (k) { const r = get.call(this, k); if (k === 'history' && !window.__slow) { window.__slow = true; Object.defineProperty(this.transaction, 'oncomplete', { set(f) { this.addEventListener('complete', e => setTimeout(() => f(e), 900)); } }); } return r; }; });
        await q.close(); await t.goto(`http://127.0.0.1:${srv.address().port}/`); await t.waitForFunction(() => typeof eraseHistory === 'function' && !!window.__slow); const early = await t.evaluate(async () => { const ok = Store._ok; await eraseHistory(); await new Promise(r => setTimeout(r, 1200)); Store.touch(); await Store.flush(); const h = await Store._req('readonly', s => s.get('history')); return [ok, S.events.length, h ? h.events.length : 0].join(); }); expect(early === 'false,0,0', 'an erase waits for the history that is still being read: ' + early);
      } finally { await c.close(); srv.closeAllConnections(); srv.close(); }
    }),
    part('permissions and a second tab', async ({ expect }) => {
      const http = require('http'), srv = http.createServer((q, r) => { r.writeHead(200, { 'Content-Type': 'text/html' }); fs.createReadStream(path.join(WWW, 'index.html')).pipe(r); }); await new Promise(r => srv.listen(0, '127.0.0.1', r)); const c = await b.newContext(), tabs = [];
      for (let i = 0; i < 2; i++) { const t = await c.newPage(); t.on('dialog', d => d.accept().catch(() => { })); t.on('pageerror', e => expect(false, e.message)); tabs.push(t); } const [p, q] = tabs, imp = (t, i) => t.evaluate(([h, i]) => importFiles([new File([h + `2026-11-10T08:00:0${i}Z,LTE,262,01,7001,${12345 + i},101,900,20,-95,50.1,8.6,3,cell`], i + '.csv')]).then(() => Store.on() && Store.save()), [HDR, i]);
      const kept = () => p.evaluate(async () => { const x = JSON.parse(localStorage.getItem('unidentified.ext')), h = await Store._req('readonly', s => s.get('history')); return [x.store.keep, x.community.optin, !!x.als && x.als.optin, x.map.tiles, h ? h.events.length : 0, localStorage.getItem('unidentified.evidence') ? 1 : 0].join(); });
      try {
        for (const t of tabs) { await t.goto(`http://127.0.0.1:${srv.address().port}/`); await t.waitForFunction(() => typeof Store !== 'undefined' && Store._ok); }
        if (!LOOKUP) skip('its permission in two tabs'); await p.evaluate(() => { EXT.community.optin = EXT.map.tiles = true; if (EXT.als) EXT.als.optin = true; extSave(); }); await imp(p, 1); await q.waitForFunction(() => Evidence.chain.length === 1 && EXT.community.optin && $('#mapTiles').checked); await imp(q, 2); await p.waitForFunction(() => Evidence.chain.length === 2);
        expect(await q.evaluate(async () => (await Evidence.verify()).every(x => x.ok) && JSON.parse(localStorage.getItem('unidentified.evidence')).map(r => r.name).join()) === '1.csv,2.csv', 'files imported in two tabs are both in the evidence records, in one chain');
        await p.evaluate(() => { Trust.set('262-01-7001-12346', ''); }); await q.waitForFunction(() => Trust.map.size === 1); await q.evaluate(() => { Trust.set('262-01-7001-12347', ''); }); await p.waitForFunction(() => Trust.map.size === 2); expect(await q.evaluate(() => Object.keys(JSON.parse(localStorage.getItem('unidentified.trusted'))).length) === 2, 'neither tab undoes what the other marked as trusted');
        await q.evaluate(() => switchView('settings')); await p.evaluate(() => { switchView('settings'); EXT.map.tiles = false; if (EXT.als) EXT.als.optin = false; $('#comOpt').click(); $('#setKeep').click(); }); await p.waitForFunction(() => !Store.saved && !localStorage.getItem('unidentified.evidence')); await q.waitForFunction(() => !Store.wanted() && !$('#comOpt').checked && !$('#setKeep').checked);
        await imp(q, 3); await q.evaluate(() => { extSave(); Store.touch(); }); await q.waitForTimeout(1500); expect(await kept() === 'false,false,false,false,0,0', 'history and permissions switched off in one tab stay off when the other one goes on: ' + await kept());
      } finally { await c.close(); srv.closeAllConnections(); srv.close(); }
    }),
    part('one history in two tabs', async ({ expect }) => {
      const http = require('http'), srv = http.createServer((q, r) => { r.writeHead(200, { 'Content-Type': 'text/html' }); fs.createReadStream(path.join(WWW, 'index.html')).pipe(r); }); await new Promise(r => srv.listen(0, '127.0.0.1', r)); const url = `http://127.0.0.1:${srv.address().port}/`, c = await b.newContext(); c.setDefaultTimeout(6000);
      const tab = async () => { const t = await c.newPage(); t.on('dialog', d => d.accept().catch(() => { })); t.on('pageerror', e => expect(false, e.message)); await t.goto(url); await t.waitForFunction(() => typeof Store !== 'undefined' && !!Store.ready && Store._ok); return t; };
      const row = i => `2026-11-10T08:00:0${i}Z,LTE,262,01,7001,${12345 + i},101,900,20,-95,50.1,8.6,3,cell\n`, add = (t, i, append = true) => t.evaluate(([x, i, append]) => { $('#impAppend').checked = append; return importFiles([new File([x], i + '.csv')]).then(() => true); }, [HDR + row(i), i, append]);
      const has = t => t.evaluate(() => S.events.map(e => e.cid - 12345).join()), stored = t => t.evaluate(async () => { const h = await Store._req('readonly', s => s.get('history')); return h ? h.events.map(e => e.cid - 12345).join() + '/' + h.captures.length : 'none'; }), until = (t, x) => t.waitForFunction(x => S.events.map(e => e.cid - 12345).join() === x, x).catch(() => { });
      try {
        const p = await tab(), q = await tab();
        await add(p, 1); await until(q, '1'); await add(q, 2); await until(p, '1,2'); expect(await has(p) === '1,2' && await has(q) === '1,2' && await stored(p) === '1,2/2', 'one after the other: ' + await has(p) + ' ' + await stored(p));
        await Promise.all([add(p, 3), add(q, 4)]); await until(p, '1,2,3,4'); await until(q, '1,2,3,4'); await p.waitForTimeout(1500); expect(await stored(p) === '1,2,3,4/4' && await has(q) === '1,2,3,4', 'both at the same moment: ' + await stored(p) + ' ' + await has(q));
        const writes = await p.evaluate(async () => { const n = []; Store.bus.addEventListener('message', () => n.push(1)); const s = Store.saved; await new Promise(r => setTimeout(r, 3000)); return n.length + (Store.saved - s); }); expect(writes === 0, 'and the tabs do not go on answering each other: ' + writes);
        await q.evaluate(() => loadDemo()); await add(p, 5); await p.evaluate(() => Store.flush()); await q.waitForFunction(() => Store._behind).catch(() => { }); expect(await q.evaluate(() => S.demo && !S.events.some(e => e.cid === '12350')), 'nothing of it goes into the demo'); await q.evaluate(() => exitDemo()); await until(q, '1,2,3,4,5'); expect(await has(q) === '1,2,3,4,5', 'a tab in the demo catches up afterwards: ' + await has(q));
        await add(p, 6, false); await until(q, '6'); await add(q, 7); await until(p, '6,7'); expect(await has(q) === '6,7' && await has(p) === '6,7', 'what one tab replaced does not come back from the other: ' + await has(p));
        await add(p, 8); await p.evaluate(() => Store.flush()); await q.evaluate(() => eraseHistory()); await p.waitForFunction(() => !S.events.length).catch(() => { }); await p.waitForTimeout(1500); expect(await has(p) + await has(q) === '' && await stored(p) === 'none', 'erased in both: ' + await has(p) + '|' + await has(q) + '|' + await stored(p));
      } finally { await c.close(); srv.closeAllConnections(); srv.close(); }
    }),
    part('half a position', async ({ p, expect }) => {
      const c = await p.evaluate(async h => { S.events = []; await importFiles([new File([h.trim() + ',reject\n' + ['IMSI 262011234567890 illegal MS', 'IMEI 00-000000-000000', '#11 PLMN not allowed', 'cause 15 (0x000F)'].map((x, i) => `2026-11-10T08:0${i}:00Z,LTE,262,01,7001,12345,101,900,20,-95,50.1,8.6,3,reject,${x}`).join('\n')], 'r.csv')]); return S.events.map(e => e.reject).join('|'); }, HDR);
      expect(c === 'IMSI … illegal MS|IMEI …|#11 PLMN not allowed|cause 15 (0x000F)', 'no subscriber number is kept out of the cause column of a table: ' + c);
      const r = await p.evaluate(async h => { const o = []; for (const [i, at] of ['50.1,', ',8.6', '50.1,8.6'].entries()) { S.events = []; await importFiles([new File([h + `2026-11-10T08:00:00Z,LTE,262,01,7001,${12345 + i},101,900,20,-95,${at},3,cell`], 'a.csv')]); openCell(S.cells[0].key); o.push([S.events[0].lat, S.events[0].lon, S.cells[0].lat, $('#drawer').classList.contains('open') && $('#drawer').textContent.includes(String(12345 + i))]); } return JSON.stringify(o); }, HDR);
      expect(r === '[[null,null,null,true],[null,null,null,true],[50.1,8.6,50.1,true]]', 'a reading with only a latitude or only a longitude has no place, and its cell can be opened: ' + r);
    }),
    part('switches and tabs', async ({ expect }) => {
      const http = require('http'), srv = http.createServer((q, r) => { r.writeHead(200, { 'Content-Type': 'text/html' }); fs.createReadStream(path.join(WWW, 'index.html')).pipe(r); }); await new Promise(r => srv.listen(0, '127.0.0.1', r)); const url = `http://127.0.0.1:${srv.address().port}/`, ROW = '2026-11-10T08:00:00Z,LTE,262,01,7001,12345,101,900,20,-95,50.1,8.6,3,cell\n', c = await b.newContext();
      const tab = async () => { const q = await c.newPage(); q.on('dialog', d => d.accept().catch(() => { })); q.on('pageerror', e => expect(false, e.message)); await q.goto(url); await q.waitForFunction(() => typeof Store !== 'undefined' && !!Store.ready && Store._ok); return q; };
      const kept = q => q.evaluate(async () => { const db = await RefDB.open(), n = await new Promise(ok => { const r = db.transaction('data').objectStore('data').getAll(); r.onsuccess = () => ok(r.result.map(x => x.events.length).join('+')); }); return [n || 0, ...['evidence', 'trusted'].filter(k => localStorage.getItem('unidentified.' + k))].join(); });
      const add = (q, name, row) => q.evaluate(async ([n, t]) => { $('#impAppend').checked = true; await importFiles([new File([t], n)]); }, [name, HDR + row]);
      try {
        // the history is switched on while the demo is on screen: what waited in memory is stored when the demo closes
        const q = await tab(); await q.evaluate(() => { switchView('settings'); $('#setKeep').click(); }); await q.waitForFunction(() => !Store.wanted()); await add(q, 'a.csv', ROW); await q.evaluate(() => { Trust.set('262-01-7001-12345', ''); loadDemo(); switchView('settings'); $('#setKeep').click(); }); await q.waitForFunction(() => Store.wanted()); expect(await kept(q) === '0', 'nothing of the demo is stored'); await q.evaluate(() => exitDemo()); await q.waitForTimeout(1500); expect(await kept(q) === '1,evidence,trusted', 'history switched on inside the demo: ' + await kept(q));
        // a switch turned off in one tab is off in the other: that one would store its copy again, and its next saved setting would bring the old answer back
        const o = await tab(); await q.evaluate(() => { if (EXT.als) EXT.als.optin = true; EXT.community.optin = true; extSave(); }); await o.waitForFunction(() => (!EXT.als || EXT.als.optin) && EXT.community.optin); await q.evaluate(() => { if (EXT.als) EXT.als.optin = false; EXT.community.optin = false; extSave(); switchView('settings'); $('#setKeep').click(); }); await q.waitForFunction(() => !Store.wanted()); await o.waitForFunction(() => !Store.wanted()).catch(() => { });
        await add(o, 'b.csv', ROW.replace('08:00', '08:05')); await o.waitForTimeout(1500); await o.evaluate(() => extSave()); expect(await kept(q) === '0' && await q.evaluate(() => { const x = JSON.parse(localStorage.getItem('unidentified.ext')); return !x.store.keep && !(x.als && x.als.optin) && !x.community.optin; }), 'switched off in one tab, off in the other: ' + await kept(q)); await o.close();
        // versions before this one kept the records and trusted towers although the history was off
        await q.evaluate(() => { localStorage.setItem('unidentified.trusted', '[["262-01-7001-12345",{"t":1,"note":""}]]'); }); await q.reload(); await q.waitForFunction(() => typeof Store !== 'undefined' && !!Store.ready && Store._ok); expect(await q.evaluate(() => (switchView('settings'), /earlier history is still stored/.test($('#v-settings').textContent))), 'what an older version left is named in the settings'); await q.evaluate(() => eraseHistory()); expect(await q.evaluate(() => (renderSettings(), !/earlier history/.test($('#v-settings').textContent))), 'and no longer after the erase');
        // erased while the stored history is still being read: it must not come back
        await q.evaluate(() => { EXT.store.keep = true; extSave(); }); await add(q, 'a.csv', ROW); await q.evaluate(() => Store.save()); await q.close(); await c.addInitScript(() => { const g = IDBObjectStore.prototype.get; IDBObjectStore.prototype.get = function (k) { if (k === 'history') { let f = null; const tx = this.transaction; Object.defineProperty(tx, 'oncomplete', { set(x) { f = x; } }); tx.addEventListener('complete', () => setTimeout(() => f && f(), 700)); } return g.call(this, k); }; });
        const s = await c.newPage(); s.on('dialog', d => d.accept().catch(() => { })); await s.goto(url); await s.waitForFunction(() => typeof Store !== 'undefined' && !!Store.ready); await s.evaluate(() => eraseHistory()); await s.waitForTimeout(1000); expect(await s.evaluate(() => S.events.length) === 0 && await kept(s) === '0', '"Delete my history" during a slow start: ' + await kept(s));
        // one table that is too long does not cost the rest of the archive; a large table is read as a table, not as an archive
        const r = await s.evaluate(async h => { const enc = new TextEncoder(), parts = []; for (const [n, t] of [['logs/a/cells_all.csv', 'time,tech,mcc\n' + '1,2,3\n'.repeat(1000050)], ['logs/b/cells.csv', h]]) { const d = enc.encode(t), k = new Uint8Array(512); k.set(enc.encode(n)); k.set(enc.encode(d.length.toString(8).padStart(11, '0')), 124); k[156] = 48; parts.push(k, d, new Uint8Array((512 - d.length % 512) % 512)); } parts.push(new Uint8Array(1024)); const v = await importFiles([new File(parts, 'x.tar')]), a = [S.events.length, Evidence.chain.length, v.ok && /cells_all\.csv: the file has too many entries/.test(v.lines.join())].join();
          const f = new File([h + h.split('\n')[1].replace('08:00', '08:09') + '\n' + (','.repeat(13) + 'x'.repeat(430000) + '\n').repeat(100)], 'big.csv'); $('#impAppend').checked = true; await importFiles([f]); return [a, S.events.length].join(); }, HDR + ROW); expect(r === '1,1,true,2', 'long and large tables: ' + r);
      } finally { await c.close(); srv.closeAllConnections(); srv.close(); }
    }),
    part('no storage', async ({ ctx, expect }) => {
    // storage unavailable (sandboxed viewer, private mode — indexedDB.open throws): imports work, nothing is kept, nothing breaks
    {
      const p3 = await ctx.newPage(); const errs3 = []; p3.on('pageerror', e => errs3.push(e.message));
      await p3.addInitScript(() => { Object.defineProperty(window, 'indexedDB', { configurable: true, get() { return { open() { throw new DOMException('The operation is insecure.', 'SecurityError'); } }; } }); });
      await p3.goto(PAGE); await p3.waitForTimeout(300);
      const r = await p3.evaluate(async hdr => {
        const ready = await Store.ready; openImport(); $('#paste').value = hdr + '2026-11-10T08:00:00Z,LTE,310,260,7001,40001,101,900,20,-95,40.73,-73.89,3,cell'; $('#impPaste').click();
        await new Promise(r => setTimeout(r, 300));
        return { ready, events: S.events.length, cells: S.cells.length, saved: await Store.save(), ok: Store._ok, error: Store.error, metas: (await RefDB.metas()).length, loaded: await RefDB.loadAll() };
      }, HDR);
      expect(r.ready === 0 && r.events === 1 && r.cells === 1 && r.saved === false && r.ok === false && /insecure/.test(r.error || '') && r.metas === 0 && r.loaded === 0 && !errs3.length, 'without storage the app still imports and analyzes; Store.save() reports false');
      await p3.close();
    }
    }),
    part('answers from Apple', async ({ p, expect }) => {
      if (!LOOKUP) { skip('the whole part "answers from Apple"'); return; }
      // no request leaves the browser: the phone's HTTP plugin is a stand-in that plays Apple. All cells and places are made up
      await p.evaluate(() => {
        const I = x => ({ mcc: 262, mnc: 1, ...x }), at = (lat, accuracy = 900) => ({ lat: Math.round(lat * 1e8), lon: 860000000, accuracy, reach: 2000 });
        window.T = (cell, lat, o = {}) => ['lte', I({ cell, area: 7001, location: lat == null ? undefined : at(lat), channel: 1300, code: 101, ...o })];
        window.G = (cell, lat, o = {}) => ['gsm', I({ cell, area: 7002, location: at(lat), ...o })];
        window.NO = { lat: -18e9, lon: -18e9, accuracy: -1, reach: -1 };        // the place of a cell that Apple does not know
        window.apple = map => { window.__q = []; window.Capacitor = { isNativePlatform: () => true, Plugins: { CapacitorHttp: { request: async o => {
          const b = Uint8Array.from(atob(o.data), c => c.charCodeAt(0)), v = PB.decode(b.subarray(54), { 1: ['c', { 3: ['cell', 'int'] }], 25: ['c', { 3: ['cell', 'int'] }], 29: ['c', { 3: ['cell', 'int'] }] }), id = v.c.cell; __q.push(id);
          const l = map[id]; if (l === 'down') return { status: 503, data: '' }; const out = [0, 1, 0, 0, 0, 1, 0, 0, 0, 0]; for (const [kind, x] of l || []) out.push(...PB.encode({ [kind]: x }, WPS.answer)); return { status: 200, data: btoa(String.fromCharCode(...out)) }; } } } }; };
        window.ask = async (cells, map, before = []) => { S.demo = false; EXT.als.optin = true; S.ref = new RefMap(before); await RefDB.clear(); apple(map); try { const r = await ALS.lookup(cells); return { ...r, q: __q.join(), ref: [...S.ref].map(([k, v]) => k.slice(7) + '@' + v.lat.toFixed(1) + (v.source === 'ALS' ? '' : ' ' + v.source)).join(), set: (await RefDB.metas()).map(m => m.count).join() }; } finally { delete window.Capacitor; } };
        window.C = (cid, tech = '4G', lac = '7001') => ({ mcc: '262', mnc: '01', lac, cid: String(cid), tech });
      });
      const ask = (cells, map, before) => p.evaluate(`ask(${cells}, ${map}, ${before || '[]'})`), is = (r, asked, found, ref, m) => expect(r.asked === asked && r.q.split(',').length === asked && !r.failed && r.found === found && r.ref === ref && r.set === (found ? String(found) : ''), m + ': ' + JSON.stringify(r));
      is(await ask('[C(11)]', '{ 11: [T(12, 50.2), T(11, 50.1), T(13, 50.3)] }'), 1, 3, '7001-12@50.2,7001-11@50.1,7001-13@50.3', 'the asked cell and its neighbours, wherever the asked one stands');
      is(await ask('[C(11)]', '{ 11: [T(901, -33.9), T(902, 35.7)] }'), 1, 0, '', 'cells from somewhere else, the asked one is not among them: nothing of it counts');
      is(await ask('[C(11)]', '{ 11: [T(11, 0, { location: NO }), T(901, -33.9)] }'), 1, 0, '', 'the asked cell is not known, and unrelated ones follow');
      is(await ask('[C(11)]', '{ 11: [T(11, null), T(901, -33.9)] }'), 1, 0, '', 'the asked cell has no place at all');
      is(await ask('[C(11), C(21), C(31)]', '{ 11: [T(11, 50.1, { mnc: 2 }), T(12, 1)], 21: [["nr", { mcc: 262, mnc: 1, cell: 21, area: 7001, location: { lat: 1e8, lon: 1e8, accuracy: 5 } }]], 31: [T(31, 50.1, { mcc: 208 })] }'), 3, 0, '', 'the same number in another network, country or technology is another cell');
      is(await ask('[C(11, "2G", "7002"), C(12, "2G", "7002"), C(13, "3G", "")]', '{ 11: [G(11, 50.1)], 12: [G(12, 1, { area: 7009 })], 13: [["scdma", G(13, 50.3)[1]]] }'), 3, 2, '7002-11@50.1,7002-13@50.3', '2G counts its cells anew in every area');
      is(await ask('[C(11)]', '{ 11: [T(11, 50.1, { area: 7005 })] }'), 1, 1, '7005-11@50.1', 'a 4G cell whose area has another number by now is still that cell');
      const mix = await ask('[C(11), C(21), C(31), C(41), C(51)]', '{ 11: [T(11, 50.1), T(12, 50.2)], 21: [T(901, -33.9)], 31: "down", 41: [T(41, 50.4), T(12, 50.2), T(11, 50.1)] }', '[["262-01-7001-51", { lat: 50.5, lon: 8, source: "ALS" }], ["262-01-7001-12", { lat: 49, lon: 8, source: "list" }]]');
      expect(mix.q === '11,21,31,41' && mix.asked === 4 && mix.found === 2 && mix.failed === 1 && mix.known === 1 && mix.ref === '7001-51@50.5,7001-12@49.0 list,7001-11@50.1,7001-41@50.4' && mix.set === '3', 'a cell in two answers counts once, a list of the user stays, an answer that is thrown away does not stop the rest: ' + JSON.stringify(mix));
      // the same in the tab: what the user reads agrees with what is stored
      const ui = await p.evaluate(async () => { S.ref = new RefMap(); await RefDB.clear(); S.events = []; await importFiles([new File(['timestamp,tech,mcc,mnc,tac,cell,rsrp\n' + [11, 21, 41].map((c, i) => `2026-11-10T08:0${i}:00Z,LTE,262,01,7001,${c},-95\n`).join('')], 'a.csv')]); $('#overlay').classList.remove('open'); apple({ 11: [T(11, 50.1), T(12, 50.2)], 21: [T(901, -33.9)], 41: [T(41, 50.4), T(12, 50.2)] });
        switchView('refdb'); await renderRefDB(); $('#alsOpt').checked = true; $('#alsOpt').onchange({ target: $('#alsOpt') }); const b = $('#alsRun').textContent, on = !$('#alsRun').disabled; await $('#alsRun').onclick(); const o = { b, on, msg: $('#alsMsg').textContent, set: $('#v-refdb table').textContent, head: $('#v-refdb b').textContent, un: S.cells.map(c => c.cid + ':' + c.findings.find(f => f.id === 'ref_distance').applicable).join() }; delete window.Capacitor; return o; });
      expect(ui.b === 'Look up 3 cells' && ui.on && ui.msg === '3 looked up, 3 cells stored' && /Apple Location Services3/.test(ui.set) && ui.head === '3 cells loaded', 'the numbers in the tab: ' + JSON.stringify(ui));
      // the sentence is there only where the lookup is
      expect(await p.evaluate(() => { const o = [eraseWords().hist.join(' ')]; window.Capacitor = { Plugins: { CellCapture: {} } }; o.push(eraseWords().hist.join(' '), eraseWords().off.join(' ')); delete window.Capacitor; return o.map(x => /Answers from Apple/.test(x)).join(); }) === 'false,true,true', 'the questions before an erase name the answers on Android');
    }),
    part('page of the iPhone app', async ({ ctx, p, expect, ready }) => {
      const store = require('./store-www'), http = require('http'), root = path.resolve(__dirname, '..'), WORDS = /gs-loc|locationd|wloc|CapacitorHttp|GrapheneOS|ALS_Kt|LOOKUP_|\bals(Opt|Run|Msg)\b|Ortungsdienst|servicios de localizaci|(from|von|de) Apple\b.{0,20}(answer|gone|deleted|gel[oö]scht|borra)|(answers|Antworten|respuestas) (from|von|de) Apple/i;
      // each look at the page takes 0.1 s, several times that on a busy computer, and there are sixty: without a pause the other parts, which run in this process too, miss their time limits
      const breathe = () => new Promise(ok => setImmediate(ok));
      const dir = store.make(path.join(tmp, 'ios-www')), files = fs.readdirSync(dir), text = f => fs.readFileSync(path.join(dir, f), 'latin1');
      expect(files.join() === fs.readdirSync(path.join(root, 'www')).join() && !store.check(dir).length, 'all files are there and the check finds nothing: ' + store.check(dir)); for (const f of files) { const m = WORDS.exec(text(f)); expect(!m, `${f} still names the lookup: ${m && m[0]}`); }
      const left = text('index.html').split('\n').filter(l => l.length < 60000 && /\bALS\b|Apple Location/.test(l)); expect(left.length === 1 && left[0].startsWith("const ASKED={source:'ALS',set:'Apple Location Services',old:true,"), 'what recognises old answers is the only trace: ' + left);
      // it finds a page with the lookup, a page that was not made from this source, a folder without a page, and an address in a compiled file
      expect(store.check(path.join(root, 'www')).length > 20 && /no index\.html/.test(store.check(path.join(root, 'docs')).join()), 'the check notices the full page, and a folder where there is nothing to check');
      { const app = path.join(tmp, 'ipa/Payload/App.app'), put = (f, t) => fs.writeFileSync(path.join(app, f), t), bad = () => store.check(path.join(tmp, 'ipa')).join('|'), raw = f => fs.readFileSync(path.join(dir, f), 'utf8'); fs.mkdirSync(app, { recursive: true }); fs.cpSync(dir, path.join(app, 'public'), { recursive: true }); put('App', Buffer.from([0, 200, 1, 2])); const ok = bad(); put('App', Buffer.concat([Buffer.from([0, 200]), Buffer.from('https://gs-loc.apple.com/')])); const a = bad(); put('App', Buffer.concat([Buffer.from([1]), Buffer.from('clls/wloc', 'utf16le')])); const b = bad(); put('App', ''); put('public/index.html', raw('index.html') + ' '); const c = bad(); put('public/index.html', fs.readFileSync(path.join(root, 'www/index.html'))); const d = bad();
        // turned around: what is not one of our files, or not the same to the last byte, does not pass, whatever stands in it
        put('public/index.html', raw('index.html')); const conf = JSON.parse(fs.readFileSync(path.join(root, 'capacitor.config.json'), 'utf8')), setConf = o => put('capacitor.config.json', JSON.stringify(o)), P = f => path.join(app, 'public', f); setConf({ ...conf, packageClassList: ['A'] }); put('public/cordova.js', ''); put('public/cordova_plugins.js', '');
        fs.mkdirSync(path.join(app, 'Frameworks/Capacitor.framework'), { recursive: true }); put('Frameworks/Capacitor.framework/Info.plist', '<plist><string>Android</string></plist>'); expect(bad() === '', 'with the files Capacitor adds, whatever phones its own ones name: ' + bad());
        for (const [what, make, undo, re] of [['the full page, packed', () => put('public/index.html.gz', zlib.gzipSync(fs.readFileSync(path.join(root, 'www/index.html')))), () => fs.rmSync(P('index.html.gz')), /index\.html\.gz does not belong there/], ['a text in another file', () => put('public/README.md', 'x'), () => fs.rmSync(P('README.md')), /README\.md does not belong there/], ['a file in a folder', () => { fs.mkdirSync(P('a/b'), { recursive: true }); put('public/a/b/c.js', ''); }, () => fs.rmSync(P('a'), { recursive: true }), /a\/b\/c\.js does not belong there/], ['an empty folder', () => fs.mkdirSync(P('a')), () => fs.rmdirSync(P('a')), /public\/a does not belong there/],
          ['a symbolic link', () => { fs.rmSync(P('sw.js')); fs.symlinkSync(path.join(root, 'www/sw.js'), P('sw.js')); }, () => { fs.rmSync(P('sw.js')); put('public/sw.js', raw('sw.js')); }, /sw\.js is a symbolic link/], ['a changed file next to the page', () => put('public/manifest.webmanifest', raw('manifest.webmanifest') + ' '), () => fs.copyFileSync(path.join(dir, 'manifest.webmanifest'), P('manifest.webmanifest')), /manifest\.webmanifest was not made from the current/], ['the full notices', () => fs.copyFileSync(path.join(root, 'www/licences.txt'), P('licences.txt')), () => fs.copyFileSync(path.join(dir, 'licences.txt'), P('licences.txt')), /licences\.txt was not made from the current/],
          ['a file is missing', () => fs.rmSync(P('licences.txt')), () => fs.copyFileSync(path.join(dir, 'licences.txt'), P('licences.txt')), /licences\.txt is missing/], ['a script in the file for Cordova', () => put('public/cordova.js', 'x()'), () => put('public/cordova.js', ''), /cordova\.js is not empty/], ['no page', () => fs.rmSync(P('index.html')), () => put('public/index.html', raw('index.html')), /no index\.html/], ['a second page elsewhere', () => put('index.html', raw('index.html')), () => fs.rmSync(path.join(app, 'index.html')), /does not belong there/],
          ['a page from a server', () => setConf({ ...conf, server: { url: 'https://example.org' } }), () => setConf(conf), /the app would not load the page that was checked/], ['other settings', () => setConf({ ...conf, webDir: 'x' }), () => setConf(conf), /differs from the one of the repository/],
          ['another phone system in a permission text', () => put('Info.plist', '<plist><string>Unlike the ANDROID app</string></plist>'), () => put('Info.plist', '<plist/>'), /Info\.plist, line 1: .*another phone system/], ['the same compiled, after a length that is a letter', () => put('Info.plist', Buffer.concat([Buffer.from('bplist00_\x10A'), Buffer.from('Android'.padEnd(65, 'x')), Buffer.alloc(6)])), () => put('Info.plist', 'bplist00\0'), /Info\.plist, line 1: .*another phone system/],
          ['the same in two bytes a letter', () => { fs.mkdirSync(path.join(app, 'es.lproj'), { recursive: true }); put('es.lproj/InfoPlist.strings', Buffer.concat([Buffer.from('bplist00o\x10\x0f'), Buffer.from('Más que Android', 'utf16le').swap16()])); }, () => put('es.lproj/InfoPlist.strings', '"a" = "b";'), /InfoPlist\.strings, line 1: .*another phone system/], ['the address in big-endian letters', () => put('App', Buffer.from('gs-loc', 'utf16le').swap16()), () => put('App', ''), /App: contains "gs-loc"/], ['a look at a system file', () => put('App', '\0/private/var/preferences/Logging/Subsystems/x.plist\0'), () => put('App', ''), /App: contains "Logging\/Subsystems"/]]) { make(); const r = bad(); await breathe(); undo(); const then = bad(); await breathe(); expect(re.test(r) && then === '', `${what}: ${r.slice(0, 200) || 'nothing noticed'}; afterwards: ${then.slice(0, 100)}`); }
        expect(ok === '' && /App: contains "gs-loc"/.test(a) && /contains "clls\/wloc"/.test(b) && /not made from the current/.test(c) && /public\/index\.html, line \d+: "/.test(d), 'an unpacked app: ' + JSON.stringify([ok, a, b, c, d.slice(0, 200)])); }
      // marks that are missing, damaged, in the wrong order or around nothing stop it, and so does code that needs what is taken out
      const src = fs.readFileSync(path.join(root, 'www/index.html'), 'utf8'), B = '/*LOOKUP_BEGIN*/', E = '/*LOOKUP_END*/', cutLast = (s, m) => { const i = s.lastIndexOf(m); return s.slice(0, i) + s.slice(i + m.length); }, tryIt = (s, name = 'index.html') => { try { store.reduce(s, name); return 'accepted'; } catch (e) { return e.message.split('\n')[0]; } };
      for (const [what, s, re] of [['no first mark', src.replace(B, ''), /has not begun/], ['no last mark', cutLast(src, E), /has no end/], ['no mark at all', src.split(B).join('').split(E).join(''), /no marks found/], ['a pair is gone, its code is not', cutLast(cutLast(src, B), E), /ALS/], ['the big pair is gone', src.replace(B, '').replace(E, ''), /^index\.html, line \d+: "/], ['a pair around nothing', src.replace('\nconst MCCS=', `\n${B}\n\n${E}\nconst MCCS=`), /nothing stands between/], ['one inside the other', src.replace(B, B + '\n' + B), /begins inside/], ['a mark with something next to it', src.replace(E, E + ' x();'), /alone on its line/], ['a misspelt mark', src.replace(B, '/* LOOKUP_BEGIN */'), /alone on its line/],
        ['a call from outside', src.replace('\nconst MCCS=', '\nif(0)PB.encode({});\nconst MCCS='), /PB is still used/], ['its button elsewhere', src.replace('\nconst MCCS=', "\nconst _x=()=>$('#alsMsg');\nconst MCCS="), /alsMsg/], ['a text whose translation goes', src.replace('\nconst MCCS=', "\nconst _x=()=>_('not available in a browser');\nconst MCCS="), /translations stand between/], ['half a function', src.replace('\nconst MCCS=', `\n${B}\nfunction half(){\n${E}\n}\nconst MCCS=`), /does not compile/], ['the address in a text', src.replace('\nconst MCCS=', "\nconst _x='gs-loc';\nconst MCCS="), /gs-loc/], ['the end of another kind of part', src.replace(E, '/*ANDROID_END*/'), /end of another kind/], ['no marks for Android', src.replace(/\/\*ANDROID_BEGIN\*\/[\s\S]*?\/\*ANDROID_END\*\/\n/g, ''), /no marks found for texts about Android/], ['a text about Android', src.replace('\nconst MCCS=', "\nconst _x='On Android phones';\nconst MCCS="), /another phone system/], ['the same in the page itself', src.replace('<main', '<p>Samsung</p><main'), /another phone system/],
        ['the same in small letters', src.replace('<main', '<p>an android version, too</p><main'), /another phone system/], ['the same in an attribute', src.replace('<main', '<p title="ANDROID 12 OR NEWER"></p><main'), /another phone system/], ['the same after a slash that divides', src.replace('\nconst MCCS=', "\nconst _x=4/2,_y=/[/*]/,_z=`${{a:'//'}.a} Android`;\nconst MCCS="), /another phone system/], ['the old answers are forgotten', src.replace('old:true,', 'old:false,'), /recognises stored answers/]]) { const r = tryIt(s); await breathe(); expect(s !== src && re.test(r), `${what}: ${r}`); }
      expect(tryIt(src.replace('\nconst MCCS=', '\n// Android\n/* Samsung */const _x=1; // Android\nconst MCCS=').replace('<main', '<!-- Android --><main')) === 'accepted', 'a comment may name Android: ' + tryIt(src.replace('\nconst MCCS=', '\n// Android\nconst MCCS=')));
      const N = 'In the Android app and on the web page only: the location lookup', X = 'End of the part on the location lookup', lic = t => tryIt(t, 'licences.txt'); expect(store.reduce(`a\n${N}\nGrapheneOS\n${X}\nb`, 'licences.txt') === 'a\nb' && lic('a\nb') === 'accepted' && store.reduce('a\nIn the Android app only\nKotlin\nEnd of the part on the Android app\nb', 'licences.txt') === 'a\nb' && /another phone system/.test(lic('a\nfor Android\nb')) && /another phone system/.test(lic('a\nandroid/gradlew\nb')) && /GrapheneOS/.test(lic('a\nGrapheneOS\nb')) && /has no end/.test(lic(`a\n${N}\nx`)) && /alone/.test(lic(`a\n ${N}\nx\n${X}`)) && /nothing/.test(lic(`${N}\n${X}`)), 'the notices follow the same rules');
      // Capacitor's own command makes it, for the iPhone only, and leaves no page behind when that fails
      { const d = path.join(tmp, 'cap'), run = (args, env = {}) => new Promise(ok => { const c = require('child_process').spawn(process.execPath, args, { cwd: d, env: { ...process.env, HOME: tmp, CI: '1', ...env }, stdio: ['ignore', 'pipe', 'pipe'] }); let o = ''; c.stdout.on('data', x => { o += x; }); c.stderr.on('data', x => { o += x; }); c.on('close', code => ok({ code, o })); }), cap = pf => run([path.join(d, 'node_modules/@capacitor/cli/bin/capacitor'), 'copy', pf]), I = path.join(d, 'ios/App/App/public/index.html'), A = path.join(d, 'android/app/src/main/assets/public/index.html'), have = f => fs.existsSync(f) ? fs.readFileSync(f, 'utf8') : '';
        for (const f of ['package.json', 'capacitor.config.json', 'www', 'scripts/store-www.js', 'ios/App/App.xcodeproj', 'ios/App/App/Info.plist', 'ios/App/CapApp-SPM', 'android/app/src/main/AndroidManifest.xml', 'android/app/build.gradle']) fs.cpSync(path.join(root, f), path.join(d, f), { recursive: true }); fs.symlinkSync(fs.realpathSync(path.join(root, 'node_modules')), path.join(d, 'node_modules'));
        const i = await cap('ios'), a = await cap('android'); expect(have(I) === fs.readFileSync(path.join(dir, 'index.html'), 'utf8') && have(A) === src && have(path.join(path.dirname(A), 'licences.txt')) === fs.readFileSync(path.join(root, 'www/licences.txt'), 'utf8'), `cap copy ios gives the reduced page, cap copy android all of it: ${i.o.slice(-300)} ${a.o.slice(-300)}`);
        const k = await run(['scripts/store-www.js', '--check', 'ios/App/App/public']), l = await run(['scripts/store-www.js', '--check', 'android/app/src/main/assets/public']), h = await run(['scripts/store-www.js', '--hook'], { CAPACITOR_PLATFORM_NAME: '' }); expect(k.code === 0 && l.code === 1 && h.code === 1, 'the check by itself: ' + JSON.stringify([k, l.code, h]));
        // the step of codemagic.yaml that looks at the finished app, run on made-up ones: if it fails, no .ipa is left that could be published
        const ci = fs.readFileSync(path.join(root, 'codemagic.yaml'), 'utf8'), step = /- name: The finished app holds [^\n]*\n {8}script: \|\n((?: {10}[^\n]*\n)+)/.exec(ci), sh = step ? step[1].replace(/^ {10}/gm, '').split('/tmp/unidentified-ipa').join(path.join(tmp, 'unpacked')) : 'exit 9', out = path.join(d, 'build/ios/ipa'), exec = (cmd, args, cwd) => new Promise(ok => { const c = require('child_process').spawn(cmd, args, { cwd, stdio: 'ignore' }); c.on('error', () => ok(-1)); c.on('close', ok); });
        if (await exec('unzip', ['-v'], d) !== 0) console.log('  skipped, unzip is not installed: the step of codemagic.yaml that looks at the finished app'); else {
          const build = async (name, change) => { const w = path.join(tmp, 'w-' + name), A = path.join(w, 'Payload/App.app'); fs.mkdirSync(A, { recursive: true }); fs.cpSync(path.dirname(I), path.join(A, 'public'), { recursive: true }); fs.copyFileSync(path.join(d, 'ios/App/App/capacitor.config.json'), path.join(A, 'capacitor.config.json')); fs.writeFileSync(path.join(A, 'App'), 'x'); change(A); const z = path.join(tmp, name + '.zip'); await exec('python3', ['-I', '-m', 'zipfile', '-c', z, 'Payload'], w); return z; };
          const good = await build('good', () => { }), full = await build('full', A => fs.copyFileSync(path.join(root, 'www/index.html'), path.join(A, 'public/index.html'))), addr = await build('addr', A => fs.writeFileSync(path.join(A, 'App'), 'https://gs-loc.apple.com')), seen = [];
          for (const list of [[good], [full], [addr], [good, full], []]) { fs.rmSync(out, { recursive: true, force: true }); fs.mkdirSync(out, { recursive: true }); list.forEach((z, i) => fs.copyFileSync(z, path.join(out, i + '.ipa'))); const code = await exec('sh', ['-c', sh], d); seen.push((code ? 'fails' : 'passes') + ' ' + fs.readdirSync(out).length); }
          expect(seen.join() === 'passes 1,fails 0,fails 0,fails 0,fails 0', 'the step that looks at the finished app: ' + seen); }
        fs.writeFileSync(path.join(d, 'www/index.html'), src.replace(E, '')); const f = await cap('ios'), g = await run(['scripts/store-www.js', '--check', 'ios/App/App/public']); expect(/begins inside/.test(f.o) && !fs.existsSync(I) && g.code === 1, 'a damaged mark leaves no page in the app, and the check stops the build: ' + f.o.slice(-300)); }
      // nobody has to remember it: every build that syncs the iPhone app checks the copy, the one that uploads also the finished app before it goes out
      const ci = fs.readFileSync(path.join(root, 'codemagic.yaml'), 'utf8'), flows = ci.split(/^  (?=[\w-]+:$)/m).filter(t => t.includes('npx cap sync ios')); expect(flows.length === 2 && flows.every(t => /npx cap sync ios\n[\s\S]*store-www\.js --check ios\/App\/App\/public\n[\s\S]*xcodebuild/.test(t)) && /build-ipa[\s\S]*store-www\.js --check "\$to"[\s\S]*grep -rlaF[\s\S]*\n {10}ok=1\n[\s\S]*publishing:/.test(flows[0]), 'codemagic.yaml checks the copy and the finished app');
      // an update of the app: the full page has stored answers, then the reduced one opens the same storage
      let from = path.join(root, 'www'); const srv = http.createServer((q, r) => { const f = path.join(from, path.basename(new URL(q.url, 'http://x').pathname) || 'index.html'); if (!fs.existsSync(f)) { r.writeHead(404); r.end(); return; } r.writeHead(200, { 'Content-Type': /html/.test(f) ? 'text/html' : 'text/plain; charset=utf-8', 'Cache-Control': 'no-store' }); fs.createReadStream(f).pipe(r); }); await new Promise(r => srv.listen(0, '127.0.0.1', r));
      const go = async (refs, ref) => { if (ref) await p.goto(`http://127.0.0.1:${srv.address().port}/`); else await p.reload(); await ready(refs); }, TOWERS = 'radio,mcc,net,area,cell,unit,lon,lat,range,samples,changeable,created,updated,averageSignal\n' + [1, 2, 3].map(i => `LTE,262,1,7001,1000${i},,8.6,50.${i},500,9,1,1700000000,1700000000,0\n`).join('');
      const old = () => p.evaluate(async () => { const db = await RefDB.open(), tx = db.transaction(['ref', 'meta'], 'readwrite'); for (let i = 0; i < 5; i++) tx.objectStore('ref').put({ lat: 1, lon: 1, pci: null, arfcn: null, source: 'ALS', acc: 9, reach: 9 }, '262-01-7001-2000' + i); tx.objectStore('meta').put({ id: 'Apple Location Services', count: 5, ts: '2026-12-01T10:00:00Z' }, 'Apple Location Services'); await new Promise(r => { tx.oncomplete = r; }); });
      const db = () => p.evaluate(async () => { const d = await RefDB.open(), o = []; for (const s of ['ref', 'meta']) o.push((await new Promise(ok => { const r = d.transaction(s).objectStore(s).getAllKeys(); r.onsuccess = () => ok(r.result); })).map(k => k.replace('262-01-7001-', '')).join()); return o.join('|'); });
      const errors = []; p.on('pageerror', e => errors.push(e.message)); const LIST = '10001,10002,10003|towers.csv', asked = []; p.on('request', q => { if (!q.url().startsWith('http://127.0.0.1')) asked.push(q.url()); });
      try {
        await go(0, true); await p.evaluate(async ([t, h]) => { EXT.als.optin = true; extSave(); await importFiles([new File([h + '2026-11-10T08:00:00Z,LTE,262,01,7001,20001,101,900,20,-95,50.1,8.6,3,cell'], 'a.csv')]); await RefDB.importBytes('towers.csv', new TextEncoder().encode(t), 'towers.csv'); S.ref.set('262-01-7001-20001', { lat: 1, lon: 1, source: 'ALS', acc: 9 }); await ALS.store(); await Store.save(); }, [TOWERS, HDR]); await old();
        expect(await db() === '10001,10002,10003,20000,20001,20002,20003,20004|Apple Location Services,towers.csv', 'the version before has stored answers and a list: ' + await db());
        from = dir; await go(3); await p.waitForFunction(() => !ASKED.keys.size); await p.waitForTimeout(200); expect(await db() === LIST && await p.evaluate(() => S.ref.size === 3 && S.events.length === 1 && [...S.ref.values()].every(v => v.source === 'towers.csv')), 'the first start without the lookup deletes the answers; list and history stay: ' + await db());
        await p.evaluate(() => extSave()); expect(await p.evaluate(() => typeof PB + typeof WPS + typeof EXT.als + /"als"/.test(localStorage.getItem('unidentified.ext'))) === 'undefinedundefinedundefinedfalse', 'and its permission is gone from the settings');
        await go(3); expect(await p.evaluate(async () => { const c = S.cells[0], f = id => c.findings.find(f => f.id === id); return f('ref_unknown').applicable && f('ref_unknown').s > 0; }), 'the rules use the list, and no old answer');
        await old(); expect(await p.evaluate(async () => { S.ref = new RefMap(); await RefDB.loadAll(); return S.ref.size === 3 && ASKED.keys.size === 5; }), 'an old answer is not used while it is still there'); await go(3); await p.waitForFunction(() => !ASKED.keys.size);
        // a set that has only its name left
        await p.evaluate(async () => { const d = await RefDB.open(), tx = d.transaction('meta', 'readwrite'); tx.objectStore('meta').put({ id: 'Apple Location Services', count: 5, ts: '2026-12-01T10:00:00Z' }, 'Apple Location Services'); await new Promise(r => { tx.oncomplete = r; }); }); await go(3); await p.waitForTimeout(300); expect(await db() === LIST, 'nor does the name stay in the list of sets: ' + await db());
        // should an old answer still be there, both ways to erase take it along
        await old(); await p.evaluate(() => eraseHistory()); expect(await db() === LIST && await p.evaluate(() => S.ref.size === 3 && !S.events.length), '"Delete my history" takes them along and leaves the list: ' + await db());
        await old(); await p.evaluate(() => { window.__old = 1; eraseAll(); }); await p.waitForFunction(() => !window.__old && typeof Store !== 'undefined' && Store._ok); expect(await db() === '|', '"Erase everything": ' + await db());
        // the page in use, in each language: demo, import, a list of towers, every tab, both questions
        for (const lang of ['en', 'es', 'de']) {
          const r = await p.evaluate(async ([lang, h, t]) => { const o = {}, seen = [], wait = ms => new Promise(r => setTimeout(r, ms)), views = [...document.querySelectorAll('section.view')].map(x => x.id.slice(2)), look = async () => { for (const v of views) { switchView(v); await wait(40); seen.push(document.body.innerText, $('#v-' + v).textContent); } }; o.views = views.length;
            setLang(lang); loadDemo(); await look(); o.demo = S.cells.filter(c => c.verdict.id === 'rogue' || c.score >= 70).length; openCell(S.cells[0].key); seen.push($('#drawer').textContent); closeDrawer(); exitDemo(false);
            await importFiles([new File([h + '2026-11-10T08:00:00Z,LTE,262,01,7001,10001,101,900,20,-95,50.1,8.6,3,cell\n2026-11-10T08:05:00Z,LTE,262,01,7001,10009,101,900,20,-95,50.1,8.6,3,cell'], 'a.csv')]); $('#overlay').classList.remove('open'); o.events = S.events.length; switchView('refdb'); await renderRefDB();
            const dt = new DataTransfer(); dt.items.add(new File([t], 'towers.csv')); $('#refFile').files = dt.files; $('#refFile').onchange({ target: $('#refFile') }); for (let i = 0; i < 60 && !/\d/.test($('#refMsg').textContent); i++) await wait(50); o.msg = $('#refMsg').textContent; o.table = $('#v-refdb table').textContent; o.panel = [...$('#v-refdb').querySelectorAll('h3')].length; o.inputs = [...$('#v-refdb').querySelectorAll('input,button,select')].map(x => x.id).join();
            o.rule = S.cells.map(c => c.cid + ':' + (c.findings.find(f => f.id === 'ref_unknown').s > 0)).sort().join(); await look(); EXT.store.keep = false; await renderRefDB(); seen.push($('#v-refdb').textContent); renderSettings(); seen.push($('#v-settings').textContent); EXT.store.keep = true; for (const pf of [null, 'CellCapture', 'CaptureAssist']) { if (pf) window.Capacitor = { isNativePlatform: () => true, Plugins: { [pf]: {} } }; seen.push(JSON.stringify(eraseWords())); delete window.Capacitor; } for (const pf of ['ios', 'android', 'desktop']) { const was = Live.platform; Live.platform = () => pf; Guide.protect(); seen.push($('#howto').textContent, Guide.now(S.cells[0])); Live.airplane(); seen.push($('#howto').textContent); Live.block2G(); seen.push($('#howto').textContent, $('#toast').textContent); switchView('live'); seen.push($('#v-live').textContent); switchView('capture'); seen.push($('#v-capture').textContent); Live.platform = was; } $('#howto').classList.remove('open'); Privacy.show(); seen.push($('#howto').textContent); $('#howto').classList.remove('open'); switchView('settings'); let q = ''; const c = window.confirm; window.confirm = x => { q += tr(x); return true; }; await eraseHistory(); window.confirm = c; seen.push(q); o.left = S.events.length + ',' + S.ref.size; await RefDB.clear(); S.ref = new RefMap(); analyze();
            o.text = seen.join('\n'); return o; }, [lang, HDR, TOWERS]);
          const m = WORDS.exec(r.text) || /\bALS\b|opt-in\).{0,40}Apple|Android|Samsung|Google Play/.exec(r.text); expect(!m, `${lang}: a text names the lookup or another phone system: ${m && r.text.slice(Math.max(0, m.index - 60), m.index + 60)}`); delete r.text;
          expect(r.views >= 12 && r.demo >= 2 && r.events === 2 && /3/.test(r.msg) && /towers\.csv3/.test(r.table) && r.panel === 2 && r.inputs === 'refMcc,refToken,refDl,refFile,refClear' && r.rule === '10001:false,10009:true' && r.left === '0,3', `${lang}: demo, import, a list of towers, erase: ${JSON.stringify(r)}`);
        }
        expect(!errors.length && !asked.length, 'no error in the page and no request to anybody: ' + errors.concat(asked).join(' | '));
      } finally { srv.closeAllConnections(); srv.close(); }
    }),
    part('licences', async ({ ctx, p, expect }) => {
    // GPL section 5d and 6, and the notices MIT and Apache-2.0 ask for: About names the licence and the source and shows the texts
      const look = async q => { await q.evaluate(() => { switchView('about'); $('#licences').open = true; }); await q.waitForFunction(() => $('#licenceText').textContent.length > 20000 || $('#licenceFile').offsetHeight > 0, null, { timeout: 8000 }).catch(() => { });
        return q.evaluate(() => { const t = $('#licenceText').textContent, v = $('#v-about').innerText; return { about: /General Public License/.test(v) && /without any warranty/.test(v) && [...document.querySelectorAll('#v-about a')].some(a => a.href === 'https://github.com/AlienMajik/Unidentified-App'), text: /TERMS AND CONDITIONS/.test(t) && /Permission is hereby granted/.test(t) && /Apache License/.test(t) && /Capacitor/.test(t) && /macos-unifiedlogs/i.test(t), link: $('#licenceFile').offsetHeight > 0 }; }); };
      await p.goto('file://' + path.join(WWW, 'index.html')); let r = await look(p); expect(r.about && !r.text && r.link, 'opened as a file, About names licence and source and links the texts ' + JSON.stringify(r));
      const srv = require('http').createServer((q, a) => { const f = { '/': 'index.html', '/licences.txt': 'licences.txt' }[q.url]; a.writeHead(f ? 200 : 404, { 'content-type': f === 'index.html' ? 'text/html' : 'text/plain' }); a.end(f ? fs.readFileSync(path.join(WWW, f)) : ''); });
      await new Promise(d => srv.listen(0, '127.0.0.1', d));
      try { const q = await ctx.newPage(); await q.goto(`http://127.0.0.1:${srv.address().port}/`); r = await look(q); expect(r.about && r.text && !r.link, 'served, About shows the texts themselves ' + JSON.stringify(r)); await q.close(); } finally { srv.close(); }
    }),
    part('repository', async ({ expect }) => {
    // what protects the signing keys, your own captures and the build: easy to undo by accident, and nothing else would notice
      const root = path.resolve(__dirname, '..'), read = f => fs.readFileSync(path.join(root, f), 'utf8'), { execFile } = require('child_process');
      // not spawnSync: that would hold up the parts running next to this one
      const run = (cmd, args, o = {}) => new Promise(d => execFile(cmd, args, { cwd: root, timeout: 60000, ...o }, (e, stdout, stderr) => d({ status: e ? (typeof e.code === 'number' ? e.code : -1) : 0, stdout, stderr })));
      const ci = read('codemagic.yaml').replace(/^\s*#.*$/gm, ''), flows = ci.split(/^  (?=[a-z-]+:\s*$)/m).slice(1), strict = /-resolvePackageDependencies[^\n]*-onlyUsePackageVersionsFromResolvedFile/;
      expect(flows.length >= 4 && !/pull_request/.test(ci), 'no workflow is started by a pull request');
      for (const w of ['ios-check', 'android-check']) { const f = flows.find(x => x.startsWith(w + ':')) || ''; expect(f && !/^\s*(triggering|groups|ios_signing|android_signing|publishing|integrations):/m.test(f), w + ' has no trigger, keys or publishing'); }
      const names = re => flows.filter(f => re.test(f)).map(f => f.split(':')[0]).join(); expect(names(/^\s*triggering:/m) === 'ios-testflight' && names(/^\s*publishing:/m) === 'ios-testflight' && names(/^\s*android_signing:/m) === 'android-apk' && !/google.?play/i.test(ci), 'only the iPhone app starts by itself and is published, only android-apk has the Android key: ' + [names(/^\s*triggering:/m), names(/^\s*publishing:/m), names(/^\s*android_signing:/m)].join(' | '));
      // the step that builds the signed APK, with made-up tools: whatever is wrong with the result, no file is left to download
      { const step = /- name: Build the signed APK and check it\n {8}script: \|\n((?: {10}[^\n]*\n)+)/.exec(read('codemagic.yaml')), sh = step ? step[1].replace(/^ {10}/gm, '') : 'exit 9', tmp = fs.mkdtempSync(path.join(require('os').tmpdir(), 'unidentified-apk-')), seen = [];
        const tool = (f, s) => { f = path.join(tmp, f); fs.mkdirSync(path.dirname(f), { recursive: true }); fs.writeFileSync(f, '#!/bin/sh\n' + s + '\n', { mode: 0o755 }); }, badging = (code, name, id = 'com.alienmajik.unidentified') => `echo "package: name='${id}' versionCode='${code}' versionName='${name}' platformBuildVersionName='16'"`;
        try {
          for (const [what, version, o] of [['good', '1.2.3', {}], ['unsigned', '1.2.3', { file: 'app-release-unsigned.apk' }], ['bad signature', '1.2.3', { sign: 'exit 1' }], ['debug key', '1.2.3', { sign: 'echo "Signer #1 certificate DN: C=US, O=Android, CN=Android Debug"' }], ['debug build', '1.2.3', { info: badging(10203, '1.2.3') + '; echo application-debuggable' }],
            ['other version', '1.2.3', { info: badging(1, '1.0') }], ['other app', '1.2.3', { info: badging(10203, '1.2.3', 'org.example') }], ['Gradle fails', '1.2.3', { gradle: 'exit 1' }], ['no version', '1.2', {}], ['version too long', '1.2.345', {}]]) {
            fs.rmSync(tmp, { recursive: true, force: true }); fs.mkdirSync(tmp); fs.writeFileSync(path.join(tmp, 'package.json'), JSON.stringify({ version }));
            tool('android/gradlew', `echo "$@" > ../args; mkdir -p app/build/outputs/apk/release; echo x > app/build/outputs/apk/release/${o.file || 'app-release.apk'}; ${o.gradle || ''}`);
            for (const v of ['9.0.0', '36.0.0']) { tool(`sdk/build-tools/${v}/apksigner`, v === '9.0.0' ? 'exit 7' : o.sign || 'echo "Signer #1 certificate DN: CN=Unidentified"'); tool(`sdk/build-tools/${v}/aapt2`, o.info || badging(10203, '1.2.3')); }
            const r = await run('sh', ['-c', sh], { cwd: tmp, env: { ...process.env, ANDROID_SDK_ROOT: path.join(tmp, 'sdk') } }), out = path.join(tmp, 'build/apk'); seen.push(`${what} ${r.status ? 'stops' : 'passes'} ${fs.existsSync(out) ? fs.readdirSync(out).join('+') : '-'}`);
            if (what === 'good') { const args = fs.readFileSync(path.join(tmp, 'args'), 'utf8').trim(), sum = fs.readFileSync(path.join(out, 'unidentified-1.2.3.apk.sha256'), 'utf8'); expect(args === ':app:assembleRelease -PversionCode=10203 -PversionName=1.2.3' && sum === require('crypto').createHash('sha256').update('x\n').digest('hex') + '  unidentified-1.2.3.apk\n', 'the version goes to Gradle, the checksum belongs to the file: ' + args + ' ' + sum); }
          }
        } finally { fs.rmSync(tmp, { recursive: true, force: true }); }
        expect(seen.shift() === 'good passes unidentified-1.2.3.apk+unidentified-1.2.3.apk.sha256' && seen.length === 9 && seen.every(x => / stops -$/.test(x)), 'the step that builds the signed APK: ' + seen.join('; ')); }
      expect(flows.filter(f => /cap sync ios/.test(f)).length === 2 && flows.every(f => !/cap sync ios/.test(f) || strict.test(f)), 'both iOS builds take the Swift packages at the revisions in Package.resolved');
      expect(/ASSETS\s*=\s*\[[^\]]*'\.\/licences\.txt'/.test(read('www/sw.js')), 'the service worker keeps the licence texts');
      let r = await run('python3', ['-I', 'scripts/make-licences.py', '--check']); expect(r.status === 0, 'www/licences.txt matches NOTICE and LICENSE ' + r.stdout + r.stderr);
      r = await run('python3', ['-I', 'scripts/check-private.py', '--selftest']); expect(r.status === 0, 'check-private.py --selftest ' + r.stdout + r.stderr);
      if ((await run('git', ['rev-parse', '--git-dir'])).status === 0) {
        const secret = ['sysdiagnose_2026.01.02_03-04-05.tar.gz', 'iphone-logs_20260102-030405.tar', 'live-20260102-030405.ndjson.gz', 'a.cells.csv', 'a.commcenter.csv', 'a.commcenter.log', 'packets.txt', 'a.dump.txt', 'dump_v1.txt', 'cells_v1.csv', 'unidentified-report-2026-01-02-full.json', 'issues.jsonl', 'track.gpx', 'map.pmtiles', 'AuthKey_ABC.p8', 'dist.p12', 'upload.jks', 'release.keystore', 'a.mobileprovision', '.env', '.dev.vars', '.claude/settings.local.json'];
        const hit = (await run('git', ['-c', 'core.excludesFile=/dev/null', 'check-ignore', '--no-index', ...secret])).stdout.split('\n'); expect(secret.every(f => hit.includes(f)), 'git ignores captures and keys, not: ' + secret.filter(f => !hit.includes(f)));
        const lost = (await run('git', ['ls-files', '-ci', '--exclude-standard'])).stdout.trim(); expect(!lost, 'no tracked file is ignored: ' + lost);
      }
      // sysdiagnose2csv.sh with a made-up git and cargo: it compiles the pinned revision with locked crates or stops, whatever lies in the cache
      const rev = /^UL_REV=([0-9a-f]{40})$/m.exec(read('scripts/build-wasm.sh'))[1], d = path.join(tmp, 'pipeline'), bin = path.join(d, 'bin'), log = path.join(d, 'log'), exe = (f, t) => fs.writeFileSync(path.join(bin, f), '#!/bin/sh\n' + t, { mode: 0o755 });
      fs.mkdirSync(bin, { recursive: true }); fs.mkdirSync(path.join(d, 'in/system_logs.logarchive'), { recursive: true }); fs.writeFileSync(path.join(d, 'in/system_logs.logarchive/x'), 'x'); await run('tar', ['-czf', path.join(d, 'a.tar.gz'), '-C', path.join(d, 'in'), '.']);
      exe('git', `echo "git $*" >> "$LOG"; shift; t=$1; shift
case $1 in init) mkdir -p "$t/.git";; rev-parse) cat "$t/.git/rev" 2>/dev/null;; fetch) for x; do :; done; echo "$x" > "$t/.git/next";; checkout) mkdir -p "$t/examples/unifiedlog_iterator"; cp "$t/.git/next" "$t/.git/rev";; status) cat "$t/.git/dirty" 2>/dev/null; true;; esac`);
      exe('rustup', 'echo "stable-made-up (default)"\n');
      exe('cargo', `echo "cargo $* $RUSTUP_TOOLCHAIN" >> "$LOG"; mkdir -p ../target/release; printf '#!/bin/sh\\nwhile [ $# -gt 0 ]; do [ "$1" = --output ] && o=$2; shift; done; echo x > issues.jsonl; echo Timestamp,Process,Subsystem,Category,Message > "$o"\\n' > ../target/release/unifiedlog_iterator; chmod +x ../target/release/unifiedlog_iterator`);
      const go = async (home, env = {}) => { fs.rmSync(log, { force: true }); const cwd = path.join(d, 'cwd'); fs.mkdirSync(cwd, { recursive: true }); const x = await run('bash', [path.join(root, 'scripts/sysdiagnose2csv.sh'), path.join(d, 'a.tar.gz')], { cwd, env: { PATH: bin + ':/usr/bin:/bin', HOME: path.join(d, home), LOG: log, ...env } }); return { code: x.status, out: x.stdout + x.stderr, log: fs.existsSync(log) ? fs.readFileSync(log, 'utf8') : '', left: fs.readdirSync(cwd) }; };
      const cached = (home, at, dirty) => { const g = path.join(d, home, '.cache/macos-UnifiedLogs/.git'); fs.mkdirSync(path.join(g, '../examples/unifiedlog_iterator'), { recursive: true }); fs.mkdirSync(g, { recursive: true }); fs.writeFileSync(path.join(g, 'rev'), at + '\n'); if (dirty) fs.writeFileSync(path.join(g, 'dirty'), ' M src/lib.rs\n'); return path.dirname(g); };
      const built = x => x.code === 0 && /^cargo build --release --locked stable-made-up$/m.test(x.log);
      let x = await go('new'); expect(built(x) && x.log.includes('/macos-UnifiedLogs ' + rev) && !x.left.length, 'a first run compiles the pinned revision with locked crates and leaves nothing in the current folder ' + x.out);
      expect(fs.readFileSync(path.join(d, 'new/.cache/macos-UnifiedLogs/examples/Cargo.lock'), 'utf8') === read('scripts/unifiedlog-iterator.lock'), 'with the lock file of this repository');
      cached('old', 'a'.repeat(40)); x = await go('old'); expect(built(x) && /git .* checkout .*/.test(x.log) && x.log.includes(rev), 'a copy of another revision in the cache is moved to the pinned one ' + x.out);
      cached('same', rev); x = await go('same'); expect(built(x) && !/ fetch /.test(x.log), 'a copy at the pinned revision is not fetched again ' + x.out);
      cached('dirty', rev, true); x = await go('dirty'); expect(x.code === 1 && !/^cargo/m.test(x.log) && /changed by hand/.test(x.out), 'a copy changed by hand is refused ' + x.out);
      x = await go('new', { UNIFIEDLOG_DIR: cached('own', 'b'.repeat(40)) }); expect(x.code === 1 && !/^cargo/m.test(x.log), 'so is a folder of the user at another revision ' + x.out);
    }),
  ]);
  fs.rmSync(tmp, { recursive: true, force: true });
  if (!checks) errs.push(`no part is called "${only}"`);
  console.log(errs.length ? 'FAIL\n' + errs.join('\n') : `PASS (${checks} checks)`); await b.close(); process.exit(errs.length ? 1 : 0);
})();
