// Test of community-worker.js without Cloudflare — run: node scripts/test-community-worker.mjs (about two seconds, no packages, no network).
// The pretend KV store refuses what the real one refuses. Limits read on 2026-12-30 in developers.cloudflare.com/kv: platform/limits (1,000
// operations per call, keys of 512 bytes, metadata of 1,024 bytes, one write per second to the same key, 1,000 writes per day on the free plan),
// api/list-keys (1,000 keys per page, sorted by bytes, a page may be empty although more follow, answers up to 60 s old) and
// api/write-key-value-pairs (an entry has to live for 60 s or more). All cells and places in here are made up.
import { readFileSync } from 'node:fs'; import { pathToFileURL } from 'node:url';

export class FakeKV {
  constructor({ lag = 0, page = 1000, writesPerDay = Infinity } = {}) { this.m = new Map(); this.ops = 0; this.most = 0; Object.assign(this, { lag, page, writesPerDay }); }
  begin() { this.ops = 0; }                                                          // a new call of the worker
  op() { if (++this.ops > 1000) throw new Error('Too many API requests by single Worker invocation.'); this.most = Math.max(this.most, this.ops); }
  // what a reader sees: the last write that is older than the delay, unless it has expired
  seen(k) { const at = Date.now(), v = (this.m.get(k) || []).filter(w => w.at <= at - this.lag).pop(); return v && !(v.expiration * 1000 <= at) ? v : null; }
  async get(k) { this.op(); const v = this.seen(k); return v ? v.value : null; }
  async put(k, value, { metadata, expiration, expirationTtl } = {}) {
    this.op(); const at = Date.now(), bytes = s => new TextEncoder().encode(s).length, old = this.m.get(k) || [];
    if (typeof k !== 'string' || !k || k === '.' || k === '..' || bytes(k) > 512) throw new Error('KV PUT failed: 414 UTF-8 encoded length of the key exceeds key length limit of 512.');
    if (typeof value !== 'string' || bytes(value) > 25 * 1024 * 1024) throw new Error('KV PUT failed: 413 Value length exceeds limit.');
    if (metadata !== undefined && bytes(JSON.stringify(metadata)) > 1024) throw new Error('KV PUT failed: 413 Metadata length exceeds limit of 1024.');
    if (expirationTtl !== undefined) expiration = Math.floor(at / 1000) + expirationTtl;
    if (expiration !== undefined && !(Number.isInteger(expiration) && expiration >= at / 1000 + 60)) throw new Error('KV PUT failed: 400 Invalid expiration.');
    if (this.writesPerDay-- <= 0) throw new Error('KV put() limit exceeded for the day.');
    if (old.length && at - old[old.length - 1].at < 1000) throw new Error('KV PUT failed: 429 Too Many Requests');
    this.m.set(k, [...old, { value, metadata: metadata && JSON.parse(JSON.stringify(metadata)), expiration, at }]);
  }
  async list({ prefix = '', cursor, limit = 1000 } = {}) {
    this.op(); if (!this.sorted || this.sorted.length !== this.m.size) this.sorted = [...this.m.keys()].sort((a, b) => Buffer.compare(Buffer.from(a), Buffer.from(b)));
    const all = this.sorted.filter(k => k.startsWith(prefix)), from = cursor ? +atob(cursor) : 0, to = from + Math.min(limit, this.page, 1000), done = to >= all.length;   // expired keys are walked over and take their place in a page
    const keys = all.slice(from, to).flatMap(name => { const v = this.seen(name); return v ? [{ name, ...(v.expiration && { expiration: v.expiration }), ...(v.metadata && { metadata: v.metadata }) }] : []; });
    return done ? { keys, list_complete: true } : { keys, list_complete: false, cursor: btoa(String(to)) };
  }
}
/* the file as it is, whatever Node thinks of its extension */
export const loadWorker = async () => (await import('data:text/javascript,' + encodeURIComponent(readFileSync(new URL('../community-worker.js', import.meta.url), 'utf8')))).default;

if (import.meta.url === pathToFileURL(process.argv[1] || '').href) {
  const worker = await loadWorker(), errs = [], t0 = performance.now(); let checks = 0, clock = Date.UTC(2026, 11, 30, 11, 22, 33, 456); Date.now = () => clock;
  const ok = (cond, msg) => { checks++; if (!cond) errs.push(msg); }, DAY = 864e5, day = n => new Date(clock + n * DAY).toISOString().slice(0, 10);
  const cell = o => ({ mcc: '262', mnc: '01', lac: '7001', cid: '666', tech: '4G', score: 88, verdict: 'rogue', rules: ['cipher', 'pci_mismatch'], day: day(0), lat: 52.52, lon: 13.4, ...o });
  const server = (kv = {}, env = {}) => {
    const KV = new FakeKV(kv), E = { REPORTS: KV, REPORT_TOKEN: 'secret', ...env };
    const call = async (method, path, { ip = '198.51.100.7', token = 'secret', body } = {}) => {
      KV.begin(); const r = await worker.fetch(new Request('https://w.example' + path, { method, headers: { 'cf-connecting-ip': ip, ...(token && { authorization: 'Bearer ' + token }) }, body: body === undefined ? undefined : typeof body === 'string' ? body : JSON.stringify(body) }), E, { waitUntil() { } });
      const text = await r.text(); let j = null; try { j = JSON.parse(text); } catch (e) { } return { status: r.status, j, text, h: r.headers };
    };
    return { KV, E, call, post: (cells, o) => call('POST', '/v2/report', { body: { app: 'unidentified', v: 2, cells: [].concat(cells) }, ...o }), near: async (lat = 52.5, lon = 13.5, km = 100) => (await call('GET', `/v2/reports?lat=${lat}&lon=${lon}&km=${km}`)).j };
  };
  const dump = KV => JSON.stringify([...KV.m].map(([k, w]) => [k, w.map(({ at, ...x }) => x)]));

  { // who may do what
    let s = server({}, { REPORT_TOKEN: undefined }); let a = await s.post(cell()), b = await s.call('GET', '/v2/reports?lat=52.5&lon=13.5&km=100', { token: '' });
    ok(a.status === 503 && b.status === 503 && !s.KV.m.size && /REPORT_TOKEN/.test(a.j.error), `without a REPORT_TOKEN nothing is written or read: ${a.status} ${b.status}`);
    a = await s.post(cell(), { token: 'undefined' }); ok(a.status === 503, 'and "undefined" is not a token');
    s = server(); await s.post(cell()); for (const token of ['', 'wrong', 'secret2']) { a = await s.post(cell({ cid: '1' }), { token }); b = await s.call('GET', '/v2/reports?lat=52.5&lon=13.5&km=100', { token }); ok(a.status === 401 && b.status === 401 && !b.text.includes('666') && s.KV.m.size === 1, `token "${token}": writing ${a.status}, reading ${b.status}`); }
    b = await s.call('GET', '/v2/reports?lat=52.5&lon=13.5&km=100'); ok(b.status === 200 && b.j.reports.length === 1 && b.h.get('cache-control') === 'private, no-store', 'with the token the list comes, and no cache may keep it');
    const o = await s.call('OPTIONS', '/v2/reports', { token: '' }); ok(o.status === 200 && /authorization/.test(o.h.get('access-control-allow-headers')) && o.h.get('access-control-allow-origin') === '*', 'a browser may send the token');
    ok(a.h.get('access-control-allow-origin') === '*', 'a refusal can be read by the page, too');
  }
  { // nobody can hide, move or lower a report
    const s = server({ lag: 60000 }); for (let i = 0; i < 9; i++) { await s.post(cell()); clock += 2000; } clock += 61000;
    await s.post(cell({ lat: -54.42, lon: 3.38 })); clock += 61000; let r = await s.near(); ok(r.reports.length === 1 && r.reports[0].lat === 52.52, 'a report from elsewhere does not move the first one'); r = await s.near(-54.5, 3.5); ok(r.reports.length === 1, 'and stands beside it: the same cell in two places');
    for (const v of ['suspicious', 'watch', 'trusted', 'normal', '__proto__']) { await s.post(cell({ verdict: v, score: 0, tech: '2G', lat: 52.55, lon: 13.45 })); clock += 1100; } clock += 61000;
    r = (await s.near()).reports; ok(r.length === 1 && r[0].verdict === 'rogue' && r[0].score === 88 && r[0].tech === '4G' && r[0].lat === 52.52, `contrary reports do not lower it: ${JSON.stringify(r)}`);
    await s.post(cell({ score: 0, rules: [], lat: 52.58, lon: 13.48 })); clock += 61000; r = (await s.near()).reports; ok(r.length === 1 && r[0].score === 88 && r[0].lat === 52.52 && r[0].rules.length === 2, `nor does the same day and verdict with another score and place: ${JSON.stringify(r)}`);
    // the store shows a write to other readers only after a minute: whoever comes in between must not undo it
    const t = server({ lag: 60000 }); await t.post(cell()); clock += 1500; await t.post(cell({ verdict: 'suspicious', score: 41 })); clock += 1500; await t.post(cell({ day: day(-1) })); clock += 61000;
    r = (await t.near()).reports; ok(r.length === 1 && r[0].verdict === 'rogue' && r[0].score === 88 && r[0].count === 2, `reports within the same minute do not undo each other: ${JSON.stringify(r)}`);
  }
  { // one count per cell and day
    const s = server(); let a = await s.post(Array(50).fill(cell())); ok(a.j.stored === 1 && (await s.near()).reports[0].count === 1, 'one cell fifty times in one report counts once');
    for (let i = 0; i < 5; i++) { clock += 5000; await s.post(cell(), { ip: '198.51.100.' + i }); } ok((await s.near()).reports[0].count === 1, 'pressing Share five times is still one day');
    clock += DAY; await s.post(cell({ rules: ['identity'] })); const r = (await s.near()).reports[0]; ok(r.count === 2 && r.day === day(0) && r.rules.join() === 'cipher,pci_mismatch,identity', `the next day counts again: ${JSON.stringify(r)}`);
  }
  { // far away reports, invented or real, change nothing here
    const s = server(); for (let i = 0; i < 101; i++) { const a = await s.post(Array.from({ length: 50 }, (_, j) => cell({ mcc: '000', cid: String(i * 50 + j + 1), lat: -54, lon: 3 }))); if (a.status !== 200) ok(false, 'flood not taken: ' + a.text); }
    await s.post(cell()); s.KV.most = 0; let r = await s.near(); ok(r.reports.length === 1 && r.truncated === false && s.KV.most <= 4, `5,050 invented cells elsewhere: ${r.reports.length} report, ${s.KV.most} operations`);
    // next door they can fill the answer (they need the token for that), but then it says so, stays within the limits, and the nearest come first
    for (let i = 0; i < 540; i++) await s.post(Array.from({ length: 50 }, (_, j) => cell({ mcc: '000', cid: String(i * 50 + j + 1), lat: 50.01, lon: 10.01 }))); clock += 2000;
    s.KV.most = 0; const a = await s.call('GET', '/v2/reports?lat=52.5&lon=13.5&km=100'); ok(a.status === 200 && a.j.truncated === true && s.KV.most <= 30, `27,000 in the same square: ${a.status}, incomplete ${a.j.truncated}, ${s.KV.most} operations`);
    const n = server(); for (let i = 0; i < 12; i++) await n.post(Array.from({ length: 50 }, (_, j) => cell({ cid: String(1000 + i * 50 + j), lat: 52.1, lon: 13.5 }))); await n.post(cell({ cid: '9999', lat: 52.5, lon: 13.5 })); r = await n.near(); ok(r.reports.length === 500 && r.truncated === true && r.reports[0].cid === '9999', 'more than 500: the nearest are sent, and that some are missing');
  }
  { // a question without a place is not answered with the Atlantic
    const s = server(); for (const q of ['', '?lat=52.5', '?lon=13.5', '?lat=&lon=', '?lat=x&lon=y', '?lat=%20&lon=%20', '?lat=91&lon=0', '?lat=0&lon=181', '?lat=NaN&lon=NaN']) { const a = await s.call('GET', '/v2/reports' + q); ok(a.status === 400 && !a.j.reports, `"${q}": ${a.status}`); }
    const a = await s.post([cell({ lat: null, lon: null }), cell({ lat: '52', lon: '13' }), cell({ lat: undefined }), cell({ lat: 91 }), cell({ lon: 180.1 })]); ok(a.status === 200 && a.j.stored === 0 && !s.KV.m.size, 'and a report without a place is not stored at 0,0');
    ok((await s.call('GET', '/v2/reports?lat=0&lon=0&km=100')).status === 200, '0,0 itself is a place like any other');
  }
  { // days, never times; nothing about the sender
    const s = server(), late = server(), old = clock; const send = x => x.call('POST', '/v2/report', { ip: '203.0.113.99', body: { app: 'unidentified', v: 2, ts: '2026-12-30T07:41:12.418Z', verified: [{ mcc: '262', mnc: '01', lac: '7001', cid: '40001' }], cells: [cell({ day: '2026-12-29', time: '07:41', who: 'x' })] } });
    clock = Date.UTC(2026, 11, 30, 1, 2, 3); await send(s); clock = Date.UTC(2026, 11, 31, 21, 5, 9); await send(late); const d = dump(s.KV), g = (await s.call('GET', '/v2/reports?lat=52.5&lon=13.5&km=100')).text;
    ok(d === dump(late.KV), 'the store looks the same whenever the report was sent'); ok(!/07:41|\d{2}:\d{2}:\d{2}|T\d\d|203\.0|40001|secret|who/.test(d + g) && /2026-12-29/.test(g), `no time, address, token or trusted tower in store or answer: ${d} ${g}`);
    ok(Object.keys(JSON.parse(g).reports[0]).sort().join() === 'count,cid,day,lac,lat,lon,mcc,mnc,rules,score,tech,verdict'.split(',').sort().join(), 'the answer has the documented fields only'); clock = old;
  }
  { // days that make no sense, and the end after 180 days
    const s = server(); const a = await s.post([day(-181), day(3), '2026-11-31', '2026-13-01', '', null, '2026-12-30T10:00:00Z'].map((d, i) => cell({ cid: String(i + 1), day: d }))); ok(a.status === 200 && a.j.stored === 0, `impossible, old and future days are refused: ${dump(s.KV)}`);
    const b = await s.post([cell({ day: day(-179) }), cell({ cid: '7' })]), old = clock; ok(b.j.stored === 2, 'half a year back is taken'); clock += 5 * DAY; ok((await s.near()).reports.map(r => r.cid).join() === '7', 'and ends 180 days after the day it happened'); clock += 180 * DAY; ok(!(await s.near()).reports.length, 'like everything else'); clock = old;
  }
  { // the longest report that passes the checks still fits into a key and its metadata
    const s = server(), x = 'Z'.repeat(32), a = await s.post(cell({ mcc: x, mnc: x, lac: x, cid: x, lat: -89.99, lon: -179.99, rules: Array.from({ length: 40 }, (_, i) => 'r'.repeat(30) + String(i).padStart(2, '0')) })); ok(a.status === 200 && a.j.stored === 1, `longest report: ${a.text}`);
    const r = (await s.near(-89.9, 100, 200)).reports; ok(r.length === 1 && r[0].rules.length > 20 && r[0].cid === x, 'and comes back, also across the pole');
    const h = await s.post([null, 7, 'x', [], cell({ cid: '<img src=x>' }), cell({ cid: 'a:b' }), cell({ cid: '1-2' }), cell({ mcc: '' }), ...['cid', 'day', 'lat', 'verdict'].map(k => cell({ [k]: { toString: 1, valueOf: 1 } }))]); ok(h.status === 200 && h.j.stored === 0, `ids that would break a key are refused: ${h.text}`);
    const z = await s.post([cell({ cid: '0' }), cell({ cid: 0 }), cell({ cid: '000' }), cell({ cid: '2147483647' }), cell({ cid: '10' })]); ok(z.status === 200 && z.j.stored === 1, `a report without a cell (id 0) is refused, the others of the same request are not: ${z.text}`);
    for (const [body, st] of [['{', 400], ['[]', 400], ['{"cells":1}', 400], ['x'.repeat(70000), 413]]) ok((await s.call('POST', '/v2/report', { body })).status === st, `body ${body.slice(0, 12)}: ${st}`);
    const m = server(); ok((await m.post(cell({ score: 1e9, rules: [{ toString: 1 }, 'X Y'], tech: '<b>' }))).j.stored === 1 && (await m.post(cell({ cid: '5', score: { valueOf: 1 }, lat: -52 }))).j.stored === 1 && (r => r.score === 100 && r.tech === '?' && !r.rules.length)((await m.near()).reports[0]), 'odd values are cut to size'); await m.post(Array.from({ length: 60 }, (_, i) => cell({ cid: String(i + 1) }))); ok(m.KV.m.size === 52, 'at most 50 cells per report');
  }
  { // when the store refuses
    const s = server(); await s.post(cell()); let a = await s.post(cell()); ok(a.status === 200 && a.j.stored === 1, `two people in the same second: ${a.status}`);
    const f = server({ writesPerDay: 30 }); a = await f.post(Array.from({ length: 50 }, (_, i) => cell({ cid: String(i + 1) }))); ok(a.status === 503 && a.j.stored === 30 && a.h.get('access-control-allow-origin') === '*', `daily limit of the free plan: ${a.text}`);
    const g = server(); g.E.REPORTS.list = async () => { throw new Error('KV list() limit exceeded for the day.'); }; a = await g.call('GET', '/v2/reports?lat=1&lon=1'); ok(a.status === 503 && !a.j.reports, 'a list that fails is an error, not an empty list');
    const e = server({ page: 7 }); await e.post(cell({ cid: '1', day: day(-179) })); for (let i = 0; i < 20; i++) await e.post(cell({ cid: '1' + i, day: day(-179) })); await e.post(cell({ cid: '9' })); const old = clock; clock += 5 * DAY; ok((await e.near()).reports.length === 1, 'pages without keys are not the end'); clock = old;
  }
  { // the limit per sender (Cloudflare counts), also for guessing the token
    const n = new Map(), LIMITER = { async limit({ key }) { const c = n.get(key) || 0; if (c < 20) n.set(key, c + 1); return { success: c < 20 }; } }, s = server({}, { LIMITER }); const many = async (c, o) => { let k = 0; for (let i = 0; i < c; i++) k += (await s.call('GET', '/v2/reports?lat=52.5&lon=13.5&km=50.0000' + i, o(i))).status !== 429; return k; };
    ok(await many(30, () => ({ token: 'guess' })) === 20, 'twenty guesses a minute'); ok(await many(30, i => ({ ip: '2001:db8:1:2:' + i.toString(16) + '::1' })) === 20, 'one IPv6 customer is one sender'); ok(await many(5, i => ({ ip: '2001:db8:1:' + (i + 3) + '::1' })) === 5 && n.has('2001:db8:1:3') && n.has('198.51.100.7'), `another one is not: ${[...n.keys()]}`); n.clear(); await s.call('GET', '/v2/reports', { ip: '2001:db8::1' }); ok([...n.keys()].join() === '2001:db8:0:0', `short form: ${[...n.keys()]}`);
  }
  { // an old app
    const s = server(); for (const [m, p] of [['POST', '/report'], ['GET', '/reports?lat=1&lon=1']]) { const a = await s.call(m, p, m === 'POST' ? { body: { cells: [cell()] } } : {}); ok(a.status === 410 && /update/.test(a.j.error) && !s.KV.m.size, `${p}: ${a.status}`); } const i = await s.call('GET', '/'); ok(i.status === 200 && i.j.api === 2, 'the server says which version it is'); ok((await s.call('GET', '/v2/report')).status === 404, 'nothing else is there');
  }
  { // the squares that are searched: same answer as comparing every distance, also at the poles, at the 180th meridian and on the borders of squares
    const s = server(), R = Math.PI / 180, far = (a, b, c, d) => 6371 * 2 * Math.asin(Math.sqrt(Math.sin((c - a) * R / 2) ** 2 + Math.cos(a * R) * Math.cos(c * R) * Math.sin((d - b) * R / 2) ** 2)); let seed = 7; const rnd = () => (seed = seed * 16807 % 2147483647) / 2147483647, spots = [[52.5, 13.4], [0, 0], [-17, 179.9], [-17, -179.9], [89.9, 20], [-89.9, -100], [70, 25], [50, 10], [85, -180], [55, 15]], all = [];
    for (const [a, o] of spots) for (let i = 0; i < 100; i++) { const lat = +Math.max(-90, Math.min(90, a + (rnd() - .5) * 5)).toFixed(2); let lon = +(o + (rnd() - .5) * (Math.abs(a) > 80 ? 360 : 8)).toFixed(2); if (lon > 180) lon = +(lon - 360).toFixed(2); if (lon < -180) lon = +(lon + 360).toFixed(2); all.push({ cid: String(all.length + 1), lat, lon }); }
    for (let i = 0; i < all.length; i += 50) { const a = await s.post(all.slice(i, i + 50).map(cell)); if (a.j.stored !== 50) ok(false, 'spots not stored: ' + a.text); } let wrong = [], found = 0; s.KV.most = 0;
    for (let i = 0; i < 200; i++) { const [a, o] = spots[i % spots.length], lat = Math.round(Math.max(-90, Math.min(90, a + (rnd() - .5) * 4)) * 2) / 2, lon = Math.max(-180, Math.min(180, Math.round((o + (rnd() - .5) * 6) * 2) / 2)), km = [25, 50, 100, 200][i % 4], want = all.filter(p => far(lat, lon, p.lat, p.lon) <= km).map(p => p.cid).sort().join(), r = await s.near(lat, lon, km), got = r.reports.map(x => x.cid).sort().join(); found += r.reports.length; if (got !== want || r.truncated) wrong.push(`${lat},${lon},${km}`); }
    ok(!wrong.length && found > 500, `searches that miss something: ${wrong.slice(0, 5).join(' ')} (${found} found)`); ok(s.KV.most <= 216, `most operations for one search: ${s.KV.most}`);
  }
  for (const e of errs) console.log('FAIL ' + e); console.log(`${errs.length ? 'FAILED' : 'PASS'}: community worker, ${checks} checks, ${((performance.now() - t0) / 1000).toFixed(1)} s`); process.exitCode = errs.length ? 1 : 0;
}
