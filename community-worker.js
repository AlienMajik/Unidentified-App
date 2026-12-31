/**
 * Unidentified community layer — reference Cloudflare Worker (KV-backed), interface version 2.
 * For a closed group: whoever has the token can read and add reports, nobody else can do either. Without a token the server refuses both.
 * Deploy with Wrangler 4.36 or later and this wrangler.toml next to the file:
 *   name = "unidentified-community"
 *   main = "community-worker.js"
 *   compatibility_date = "2026-10-01"
 *   [[kv_namespaces]]
 *   binding = "REPORTS"
 *   id = "<printed by: wrangler kv namespace create REPORTS>"
 *   [[ratelimits]]
 *   name = "LIMITER"
 *   namespace_id = "1001"
 *     [ratelimits.simple]
 *     limit = 20
 *     period = 60
 * then: wrangler deploy ; wrangler secret put REPORT_TOKEN   (long and random, e.g. from `openssl rand -hex 24`; the same goes into the app's
 * Settings → Community layer). Without the [[ratelimits]] part everything works, but nothing limits how often the token can be guessed.
 * Endpoints, both with "Authorization: Bearer <token>":
 *   POST /v2/report   {app,v,cells:[{mcc,mnc,lac,cid,tech,score,verdict,rules[],day,lat,lon}]} -> {stored}
 *   GET  /v2/reports?lat=&lon=&km=  -> {reports:[{…,count}],truncated}; count = days on which the cell was reported there, not people
 * Privacy: keeps only what is in "cells": place to about 1 km, the day, never a time, an address or who sent it. Entries end 180 days after
 * their day. Cloudflare itself sees every client's IP address, and so does whoever runs the account.
 * KV has no safe "read, change, write" (an answer may be 60 s old), so a report never reads: place, cell, day, verdict and score are the key, only
 * the technology and the rules are its metadata. So no report can move, lower or overwrite another one, and sending the same again changes nothing.
 */
const ID = /^[0-9A-Za-z]{1,32}$/;
const RULE = /^[a-z0-9_]{1,32}$/;
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const TECH = new Set(['2G', '3G', '4G', '5G']);
const VERDICTS = ['watch', 'suspicious', 'rogue'];             // lowest first; "trusted" is not a report
const MAX_BODY = 64 * 1024, MAX_CELLS = 50, MAX_OUT = 500, KEEP_DAYS = 180, DAY_MS = 864e5;
const MAX_META = 1024;                                         // Cloudflare's limit for the metadata of a key, in bytes
const EXTRA_PAGES = 20;                                        // every square gets one page of 1,000 keys, all together this many more (1,000 operations per call are allowed)

const isNum = (x, max) => typeof x === 'number' && Math.abs(x) <= max;
function cleanCell(c, now) {
  if (!c || typeof c !== 'object') return null;
  const id = ['mcc', 'mnc', 'lac', 'cid'].map(k => typeof c[k] === 'string' || typeof c[k] === 'number' ? String(c[k]) : '');
  if (!id.every(x => ID.test(x)) || /^(?:0+|2147483647)$/.test(id[3])) return null;   // these stand for "cell not known": such an entry can hold messages of many cells
  if (!isNum(c.lat, 90) || !isNum(c.lon, 180)) return null;   // null is not a place: it would become 0,0
  const verdict = VERDICTS.indexOf(c.verdict), t = typeof c.day === 'string' && DAY.test(c.day) ? Date.parse(c.day + 'T00:00:00Z') : NaN;
  if (verdict < 0 || !(t > now - KEEP_DAYS * DAY_MS && t < now + DAY_MS) || new Date(t).toISOString().slice(0, 10) !== c.day) return null;
  const meta = { t: TECH.has(c.tech) ? c.tech : '?', s: Math.max(0, Math.min(100, Math.round(typeof c.score === 'number' ? c.score : 0))), y: +c.lat.toFixed(2), x: +c.lon.toFixed(2),
    r: (Array.isArray(c.rules) ? c.rules : []).filter(r => typeof r === 'string' && RULE.test(r)).slice(0, 32) };
  while (JSON.stringify(meta).length > MAX_META) meta.r.pop();   // all of it is ASCII
  // the end depends on the day alone, so not even the store knows when something was sent
  return { key: `${square(meta.y, meta.x)}${id.join('-')}:${c.day}:${verdict}:${meta.s}:${meta.y}:${meta.x}`, meta, expiration: t / 1000 + (KEEP_DAYS + 1) * 86400 };
}

/* Places in keys: a square of 5 degrees, which is what a search lists, then one of 0.1 degrees, in which reports of a cell belong together.
   Counted in whole hundredths of a degree from the south pole and the 180th meridian. */
const pad = (n, w) => String(n).padStart(w, '0');
const big = (row, col) => `cell:${pad(row, 2)}-${pad(col, 2)}:`;
function square(lat, lon) {
  const y = Math.round(lat * 100) + 9000, x = (Math.round(lon * 100) + 18000) % 36000;
  return `${big(Math.floor(y / 500), Math.floor(x / 500))}${pad(Math.floor(y / 10), 4)}-${pad(Math.floor(x / 10), 4)}:`;
}
/* the 5 degree squares that a circle touches: one to four in most places, 216 at a pole */
function squaresAround(lat, lon, km) {
  const dy = km / 111 + .01, s = Math.sin(km / 6371) / Math.cos(lat * Math.PI / 180), dx = Math.abs(lat) + dy >= 90 || s >= 1 ? 180 : Math.asin(s) * 180 / Math.PI + .02, out = new Set();
  for (let r = Math.max(0, Math.floor((lat - dy + 90) / 5)); r <= Math.min(36, Math.floor((lat + dy + 90) / 5)); r++)
    for (let c = Math.floor((lon - dx + 180) / 5); c <= Math.floor((lon + dx + 180) / 5); c++) out.add(big(r, (c + 72) % 72));
  return [...out];
}
function dist(a, b, c, d) { const R = 6371, t = x => x * Math.PI / 180; const h = Math.sin(t(c - a) / 2) ** 2 + Math.cos(t(a)) * Math.cos(t(c)) * Math.sin(t(d - b) / 2) ** 2; return 2 * R * Math.asin(Math.sqrt(h)); }

/* one entry into the cell it belongs to: every day once, the highest verdict and what was said with it */
function merge(cells, { name, metadata: m }) {
  const [, , place, id, day, v] = name.split(':'); if (!m || !v) return;
  let c = cells.get(place + id); if (!c) cells.set(place + id, c = { days: new Set(), rules: new Set(), rank: -1 });
  c.days.add(day); for (const r of m.r) c.rules.add(r);
  const rank = +v * 1000 + m.s;
  if (rank > c.rank) { const [mcc, mnc, lac, cid] = id.split('-'); c.rank = rank; c.out = { mcc, mnc, lac, cid, tech: m.t, score: m.s, verdict: VERDICTS[v], lat: m.y, lon: m.x }; }
}

/* whom to count: an IPv6 customer has a whole /64 to choose addresses from */
function client(req) {
  const ip = req.headers.get('cf-connecting-ip') || ''; if (!ip.includes(':')) return ip;
  const [a, b] = ip.split('::').map(x => x ? x.split(':') : []);
  return (b ? [...a, ...Array(Math.max(0, 8 - a.length - b.length)).fill('0'), ...b] : a).slice(0, 4).join(':');
}

const HEADERS = { 'access-control-allow-origin': '*', 'access-control-allow-methods': 'GET,POST,OPTIONS', 'access-control-allow-headers': 'content-type,authorization', 'content-type': 'application/json', 'x-content-type-options': 'nosniff', 'cache-control': 'private, no-store' };
const json = (obj, status = 200, extra = {}) => new Response(JSON.stringify(obj), { status, headers: { ...HEADERS, ...extra } });

async function report(req, env) {
  if (+(req.headers.get('content-length') || 0) > MAX_BODY) return json({ error: 'body too large' }, 413);
  const text = await req.text();
  if (text.length > MAX_BODY) return json({ error: 'body too large' }, 413);
  let body = null; try { body = JSON.parse(text); } catch (e) { }
  if (!body || !Array.isArray(body.cells)) return json({ error: 'bad body' }, 400);
  const now = Date.now(), put = new Map();
  for (const raw of body.cells.slice(0, MAX_CELLS)) { const c = cleanCell(raw, now), old = c && put.get(c.key); if (c && !(old && old.meta.s >= c.meta.s)) put.set(c.key, c); }
  const done = await Promise.all([...put.values()].map(async c => {
    try { await env.REPORTS.put(c.key, '', { metadata: c.meta, expiration: c.expiration }); return true; }
    catch (e) { return (await env.REPORTS.get(c.key)) !== null; }   // one write per second and key: then somebody has just reported the same, and it is there
  }));
  const stored = done.filter(Boolean).length;
  return stored < done.length ? json({ error: 'not everything was stored', stored }, 503) : json({ ok: true, stored });
}

async function reports(url, env) {
  const num = (k, max) => { const s = url.searchParams.get(k); return s && s.trim() && Math.abs(+s) <= max ? +s : null; };
  const lat = num('lat', 90), lon = num('lon', 180), km = Math.min(200, Math.max(1, num('km', 1e6) || 50));
  if (lat === null || lon === null) return json({ error: 'lat and lon are needed' }, 400);   // an answer for 0,0 would look like "nothing near you"
  const cells = new Map(); let extra = EXTRA_PAGES, truncated = false;
  await Promise.all(squaresAround(lat, lon, km).map(async prefix => {
    for (let cursor; ;) {
      const page = await env.REPORTS.list({ prefix, cursor }); for (const k of page.keys) merge(cells, k);
      if (page.list_complete) return; if (extra-- <= 0) { truncated = true; return; } cursor = page.cursor;
    }
  }));
  const out = [...cells.values()].map(c => ({ d: dist(lat, lon, c.out.lat, c.out.lon), c })).filter(x => x.d <= km).sort((a, b) => a.d - b.d);
  if (out.length > MAX_OUT) truncated = true;
  return json({ reports: out.slice(0, MAX_OUT).map(({ c }) => ({ ...c.out, rules: [...c.rules].slice(0, 32), day: [...c.days].sort().pop(), count: c.days.size })), truncated });
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url), what = req.method + ' ' + url.pathname;
    if (req.method === 'OPTIONS') return new Response(null, { headers: HEADERS });
    if (url.pathname === '/report' || url.pathname === '/reports') return json({ error: 'this app is too old for this server: update the app' }, 410);
    if (what !== 'POST /v2/report' && what !== 'GET /v2/reports') return json({ name: 'unidentified-community', api: 2, endpoints: ['POST /v2/report', 'GET /v2/reports'] }, url.pathname === '/' ? 200 : 404);
    if (!env.REPORT_TOKEN) return json({ error: 'this server is not set up: REPORT_TOKEN is missing' }, 503);
    if (env.LIMITER && !(await env.LIMITER.limit({ key: client(req) })).success) return json({ error: 'rate limited' }, 429, { 'retry-after': '60' });
    if (req.headers.get('authorization') !== 'Bearer ' + env.REPORT_TOKEN) return json({ error: 'unauthorized' }, 401);
    try { return await (req.method === 'POST' ? report(req, env) : reports(url, env)); }
    catch (e) { return json({ error: 'the store did not answer' }, 503); }   // e.g. the daily limit of the free plan
  }
};
