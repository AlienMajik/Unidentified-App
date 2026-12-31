// Runs the same baseband packets through both decoders, scripts/ari2cells.py and the ones in www/index.html, and compares every record of the
// packet readers (ari_read and ariRead, qmi_read and qmiRead), every event and every counter of dropped or corrected data.   node scripts/decoder-parity.js [<commcenter.csv> …] [--fuzz <seed>]
// Without a file: the made-up packets of scripts/decoder-vectors.json and scripts/reader-vectors.json (single packets with the record a reader
// has to make of them), whole, cut at every length, and with bytes changed at random. With files
// (telephony rows of a sysdiagnose, see scripts/ari2cells.py): those as well. Prints counts only, never an identity: a capture is private.
const fs = require('fs'), os = require('os'), path = require('path'), vm = require('vm'), { execFileSync } = require('child_process');
const page = fs.readFileSync(path.join(__dirname, '../www/index.html'), 'utf8'), py = path.join(__dirname, 'ari2cells.py');

/* the decoder sections of the page alone, with the few names they use from the rest of it */
function loadPage() {
  const from = page.indexOf('/* ===================== ARI baseband packet decoder'), to = page.indexOf('/* ===================== in-browser unified-log reader');
  const clean = page.match(/^function cleanId\(.*$/m);
  if (from < 0 || to < from || !clean) throw new Error('decoder sections not found in www/index.html');
  const ctx = vm.createContext({ Buffer, S: { events: [] }, console, AppleLog: { cellMonitor: () => 0, cellChanged: () => 0, reply: () => null, signal() { } } });
  vm.runInContext(clean[0] + '\n' + page.slice(from, to) + '\nthis.api = { ARI, QMI, LogDecode, ariRead, qmiRead };', ctx);
  return ctx.api;
}
const str = v => v == null ? '' : v;
const normJs = e => [e.t, e.tech, e.mcc, e.mnc, e.lac, e.cid, str(e.pci), str(e.arfcn), str(e.bw), str(e.rssi), str(e.neighbors), e.type, str(e.cipher), str(e.reject)];
/* a record as text, the same in both languages: names in order; an error only as such (the wording may differ); a number above 2^53 is no
   number for JavaScript, and no reader needs one, so both sides call it "big" */
const plain = v => Array.isArray(v) ? v.map(plain) : v && typeof v === 'object' ? Object.fromEntries(Object.keys(v).sort().map(k => [k, plain(v[k])])) : typeof v === 'number' && !(Math.abs(v) <= Number.MAX_SAFE_INTEGER) ? 'big' : v;
const normRec = r => JSON.stringify(r.kind === 'error' ? { kind: 'error' } : plain(r));
const counters = stats => Object.fromEntries(Object.entries(stats).filter(([k, v]) => v && /^(dropped|corrected|qmi|ari|event|sms_pid|reg_cause):/.test(k)).sort());

/* packets [ms, SIM or null, base64 or a record, category, message] → { events, stats, bad, truncated }; live: rows are handed out as soon as they are complete (when:
   after how many packets), at most keepMax wait */
function runJs(api, packets, live = false, keepMax = 2000) {
  const dec = new api.ARI.Decoder(), ready = [], records = [], when = []; let bad = 0, n = 0;
  const take = flush => { for (const e of dec.drain({ keepMax, flush })) { ready.push(e); when.push(n); } };
  for (const [t, sim, b, cat, m] of packets) {
    n++; const raw = typeof b === 'string' ? api.ARI.b64(b) : null, qmi = !!raw && (api.QMI.is(cat || '', m || '') || (!cat && raw[0] === 1)), rec = raw ? (qmi ? api.qmiRead : api.ariRead)(raw) : JSON.parse(JSON.stringify(b));
    records.push(normRec(rec)); if (rec.kind === 'error') { bad++; continue; }
    if (qmi) rec.sim = sim != null ? sim : (api.QMI.entry({ m: m || '', d: [b] }) || {}).sim || 0;
    dec.packet(t, cat || 'x', m ? (m.match(/^(ind|req|rsp)\b/i) || [0, '?'])[1].toLowerCase() : 'ind', rec);
    if (live) take(false);
  }
  if (live) take(true);
  const events = (live ? ready : dec.finish()).map(normJs); return { events, when, stats: counters(dec.stats), bad, truncated: dec.truncated, records };
}
const PY = `import sys, json, base64, datetime as dt
sys.path.insert(0, sys.argv[1])
import ari2cells as A
def norm(r):
    return [round(A.parse_ts(r["timestamp"]).timestamp() * 1000), r["tech"], str(r["mcc"]), r["mnc"], str(r["tac"]), str(r["cell"]), r["pci"], r["earfcn"], r["bandwidth"], r["rsrp"], r["neighbors"], r["event"], (r["cipher"] or "").upper(), r["reject"] or ""]
class Null:
    def write(self, s): pass
def plain(v):
    if isinstance(v, dict): return {k: plain(v[k]) for k in sorted(v)}
    if isinstance(v, (list, tuple)): return [plain(x) for x in v]
    if isinstance(v, float) and v.is_integer(): v = int(v)
    return "big" if isinstance(v, (int, float)) and abs(v) > 2 ** 53 - 1 else v
def text(r):
    return json.dumps({"kind": "error"} if r["kind"] == "error" else plain(r), separators=(",", ":"), ensure_ascii=False)
for line in sys.stdin:
    d, bad, out, records = A.Decoder(Null()), 0, [], []
    live, packets = json.loads(line)
    for t, sim, b, cat, m in packets:
        raw = b"" if isinstance(b, dict) else base64.b64decode(b); q = raw and (A.is_qmi(cat or "", m or "") or (not cat and raw[:1] == b"\\x01"))
        p = b if isinstance(b, dict) else (A.qmi_read if q else A.ari_read)(raw)
        records.append(text(p))
        if p["kind"] == "error":
            bad += 1; continue
        if q:
            n = A.QMI_SIM_RE.search(m or ""); p["sim"] = sim if sim is not None else int(n.group(1)) if n else 0
        d.packet(dt.datetime.fromtimestamp(t / 1000, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z", cat or "x", (m or "ind").split(" ")[0].lower() if m and m[:3].lower() in ("ind", "req", "rsp") else "ind" if not m else "?", p)
        if live:
            out += d.drain()
    if live:
        out += d.drain(flush=True)
    else:
        d.finish()
        out = [r for r in d.rows if r["mcc"] != "" and r["cell"] != ""]
    keep = lambda k: k.split(":")[0] in ("dropped", "corrected", "qmi", "ari", "event", "sms_pid", "reg_cause")
    print(json.dumps({"events": [norm(r) for r in out], "stats": {k: v for k, v in sorted(d.stats.items()) if v and keep(k)}, "bad": bad, "truncated": d.stats["truncated"], "records": records}))
`;
const runPy = sets => execFileSync('python3', ['-I', '-c', PY, __dirname], { input: sets.map(s => JSON.stringify([!!s.live, s.map(p => [p[0], p[1], p[2], p[3] || null, p[4] || null])])).join('\n') + '\n', maxBuffer: 1 << 30, stdio: ['pipe', 'pipe', 'inherit'] }).toString().trim().split('\n').map(l => JSON.parse(l));

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
/* what differs, as field names and counts (never values: they may come from a capture) */
function diff(a, b) {
  const F = ['t', 'tech', 'mcc', 'mnc', 'area', 'cell', 'pci', 'arfcn', 'bandwidth', 'rssi', 'neighbours', 'type', 'cipher', 'reject'], out = [];
  if (a.events.length !== b.events.length) out.push(`${a.events.length} events in the page, ${b.events.length} in Python`);
  const n = {}; a.events.forEach((e, i) => b.events[i] && e.forEach((v, k) => { if (v !== b.events[i][k]) n[F[k]] = (n[F[k]] || 0) + 1; }));
  if (Object.keys(n).length) out.push('fields that differ: ' + JSON.stringify(n));
  const keys = [...new Set([...Object.keys(a.stats), ...Object.keys(b.stats)])].filter(k => a.stats[k] !== b.stats[k]);
  if (keys.length) out.push('counters that differ: ' + keys.map(k => `${k} ${a.stats[k] || 0}/${b.stats[k] || 0}`).join(', '));
  for (const k of ['bad', 'truncated']) if (a[k] !== b[k]) out.push(`${k} ${a[k]}/${b[k]}`);
  const f = {}; a.records.forEach((r, i) => { if (r === b.records[i]) return; const x = JSON.parse(r), y = JSON.parse(b.records[i]); for (const k of new Set([...Object.keys(x), ...Object.keys(y)])) if (!same(x[k], y[k])) f[`${x.kind}.${k}`] = (f[`${x.kind}.${k}`] || 0) + 1; });
  if (Object.keys(f).length) out.push('fields of records that differ: ' + JSON.stringify(f));
  return out;
}

/* the vectors against their hand-written events, in the page's decoder; live: the same rows (but one that is out cannot be put right any more), and if the case says so in this order and after this many packets */
function checkVectors(api, cases) {
  const errs = [], sorted = ev => ev.map(e => JSON.stringify(e)).sort();
  for (const c of cases) {
    const r = runJs(api, c.packets), l = runJs(api, c.packets, true, c.live ? c.live.keep : undefined);
    if (c.live ? !same(l.events.map((e, i) => [l.when[i], e]), c.live.rows) : r.stats['corrected:rat'] || r.stats['corrected:plmn'] ? l.events.length !== r.events.length : !same(sorted(l.events), sorted(r.events))) errs.push(`${c.name}, live: ${l.events.length} events, not the expected ones or not at the expected moment`);
    if (!same(r.events, c.events)) errs.push(`${c.name}: ${r.events.length} events, ${c.events.length} expected; first difference: ${JSON.stringify(r.events.find((e, i) => !same(e, c.events[i])) || c.events[r.events.length])}`);
    for (const [k, v] of Object.entries(c.stats)) { const got = k === 'truncated' ? r.truncated : r.stats[k]; if (got !== v) errs.push(`${c.name}: ${k} is ${got}, expected ${v}`); }
  }
  return errs;
}
/* got has every field of want with its value; null stands for a missing one */
const says = (got, want) => Array.isArray(want) ? Array.isArray(got) && got.length === want.length && want.every((w, i) => says(got[i], w))
  : want && typeof want === 'object' ? !!got && Object.keys(want).every(k => says(got[k], want[k])) : (got ?? null) === want;
/* single packets, whose meaning was written down before there was a reader, through the page's readers; that Python's say the same shows in the comparison */
const checkReaders = (api, packets) => packets.filter(([name, b, { message = '', ...want }]) => {
  const r = (name.startsWith('QMI') ? api.qmiRead : api.ariRead)(api.ARI.b64(b)); return !r.label.startsWith(message) || !says(r, want);
}).map(([name]) => `${name}: the record says something else`);

function variants(cases, seed) {
  const sets = cases.map(c => c.packets); let x = seed >>> 0; const rnd = n => { x = (Math.imul(x, 1664525) + 1013904223) >>> 0; return Math.floor(x / 4294967296 * n); };
  const all = cases.flatMap(c => c.packets).filter(p => typeof p[2] === 'string');      // (a record is no packet)
  // cut at every length: one long session, so the state left behind by a cut packet is compared too
  sets.push(all.flatMap(([t, sim, b, cat], i) => { const raw = Buffer.from(b, 'base64'), out = []; if (raw.length < 700) for (let n = 0; n <= raw.length; n++) out.push([t + i * 1000 + n, sim, raw.subarray(0, n).toString('base64'), cat]); return out; }));
  for (let k = 0; k < 20; k++) sets.push(all.map(([t, sim, b, cat], i) => { const raw = Buffer.from(b, 'base64'); for (let j = 1 + rnd(4); j > 0; j--) raw[(raw[0] === 1 ? 6 : 12) + rnd(Math.max(1, raw.length - 12))] = [0, 0xFF, 0x7F, rnd(256)][rnd(4)]; return [t + i * 1000, sim, raw.toString('base64')]; }));
  return sets;
}
/* a capture as ari2cells.py reads it: time order, duplicates removed */
function capture(file) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'unid-parity-')), out = path.join(dir, 'packets.ndjson');
  try {
    execFileSync('python3', ['-I', py, file, '-o', path.join(dir, 'cells.csv'), '--packets', out], { stdio: ['ignore', 'ignore', 'pipe'], maxBuffer: 1 << 28 });
    return fs.readFileSync(out, 'utf8').split('\n').filter(Boolean).map(l => { const e = JSON.parse(l); return [Math.round(e.t), null, e.d[0], e.c, e.m]; });
  } finally { fs.rmSync(dir, { recursive: true, force: true }); }      // decoded from a private capture: nothing stays behind
}

function main(argv) {
  const at = argv.indexOf('--fuzz'), seed = at >= 0 ? +argv.splice(at, 2)[1] || 1 : 1, api = loadPage();
  const { cases } = JSON.parse(fs.readFileSync(path.join(__dirname, 'decoder-vectors.json'), 'utf8')), errs = checkVectors(api, cases);
  const { packets: single } = JSON.parse(fs.readFileSync(path.join(__dirname, 'reader-vectors.json'), 'utf8')), wrong = checkReaders(api, single); errs.push(...wrong);
  console.log(`made-up packets: ${cases.length} cases, ${cases.reduce((n, c) => n + c.packets.length, 0)} packets, ${errs.length} differences from the expected events`);
  console.log(`single packets: ${single.length}, ${wrong.length} with another meaning than written down`);
  cases.push({ name: 'single packets', packets: single.map(([name, b], i) => [i * 1000, 0, b, name.startsWith('QMI') ? 'qmux1' : 'ARI']) });
  const sets = variants(cases, seed), names = sets.map((_, i) => i < cases.length ? cases[i].name : i === cases.length ? 'cut at every length' : `changed at random ${i - cases.length}`);
  for (const f of argv) { sets.push(capture(f)); names.push(`capture ${argv.indexOf(f) + 1}`); }
  const files = sets.length - argv.length;
  for (let i = 0, n = sets.length; i < n; i++) { const s = sets[i].slice(); s.live = true; sets.push(s); names.push(names[i] + ', live'); }      // the same again, rows taken after every packet
  const b = runPy(sets); let packets = 0, events = 0, bad = 0;
  sets.forEach((s, i) => {
    const a = runJs(api, s, s.live), d = diff(a, b[i]); if (d.length) errs.push(`${names[i]}: ${d.join('; ')}`);
    if (i % (sets.length / 2) < files) { packets += s.length; events += a.events.length; bad += a.bad; }
    else console.log(`${names[i]}: ${s.length} packets, ${a.events.length} events, ${new Set(a.events.map(e => e.slice(1, 6).join())).size} cells, ${JSON.stringify(Object.fromEntries(Object.entries(a.stats).filter(([k]) => /^(dropped|corrected)/.test(k))))}, ${d.length ? 'NOT EQUAL' : 'both decoders equal'}`);
  });
  console.log(`made-up, cut and changed packets through both decoders: ${packets} packets (${bad} refused), ${events} events`);
  for (const e of errs) console.log('DIFFERENT ' + e);
  console.log(errs.length ? 'PARITY FAIL' : 'PARITY OK'); process.exitCode = errs.length ? 1 : 0;
}
if (require.main === module) main(process.argv.slice(2)); else module.exports = { loadPage, checkVectors, checkReaders, runJs, normJs };
