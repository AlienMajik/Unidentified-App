#!/usr/bin/env node
// The copy of www/ that goes into the iPhone app: www/ without the lookup of cell locations at Apple, which only the Android app offers,
// and without the texts about Android (App Review Guideline 2.3.10: no other mobile platform is named in the app).
//
//   node scripts/store-www.js <new folder>       the reduced www/ (what the tests use)
//   node scripts/store-www.js --check <folder>   fails when the page in there is not exactly that: ios/App/App/public, or an unpacked .ipa
//   node scripts/store-www.js --hook             Capacitor's CLI runs this after every copy (package.json, "capacitor:copy:after"), so
//                                                `npx cap copy ios` and `npx cap sync ios` always give the reduced page; Android gets all of it
//
// What is taken out stands in www/index.html between lines that hold nothing but /*LOOKUP_BEGIN*/ and /*LOOKUP_END*/, or /*ANDROID_BEGIN*/
// and /*ANDROID_END*/, in licences.txt (NOTICE) between the readable lines in MARKS. New code and new texts for it go between such lines, too.
//
// What the check knows for certain: a folder with a page holds exactly the files of www/, reduced where that applies, and the empty files
// of Capacitor, byte for byte, no other file and no symbolic link, and the app loads that page and no other (capacitor.config.json).
// In an unpacked app it also reads the app's own .plist and .strings files, which hold what iOS shows, for the names in OTHERS. The
// texts in the Swift code and the storyboards are compiled there: `scripts/ios-stubs/check.py project` reads their sources.
// What it cannot know: whether something of the lookup stands in www/ itself without marks. It finds names, ids and translations that are
// defined between the marks and used outside, a script that no longer compiles, the word Android in a text, and the words in WORDS. A new
// sentence about the lookup in other words, or its address put together from pieces, passes. Whoever writes one has to set the marks.
// Plain Node.js, no package needed.
const fs = require('fs'), path = require('path'), vm = require('vm');
const ROOT = path.resolve(__dirname, '..');
const mark = (what, begin, end) => ({ what, begin, end }), code = (what, w) => mark(what, new RegExp(`^\\s*/\\*${w}_BEGIN\\*/\\s*$`), new RegExp(`^\\s*/\\*${w}_END\\*/\\s*$`));
const MARKS = {
  'index.html': { parts: [code('the lookup', 'LOOKUP'), code('texts about Android', 'ANDROID')], like: /(?:LOOKUP|ANDROID)_(?:BEGIN|END)/i, needed: true },
  // readable, because About shows this text
  'licences.txt': { parts: [mark('the lookup', /^In the Android app and on the web page only: the location lookup$/, /^End of the part on the location lookup$/), mark('the Android app', /^In the Android app only$/, /^End of the part on the Android app$/)],
    like: /^\s*(?:In the Android app\b|End of the part\b)/i, needed: false }
};
// The one thing that stays: how answers are recognised that an earlier version has stored on the phone, so that they can be deleted
const KEPT = "const ASKED={source:'ALS',set:'Apple Location Services',old:true,";
// in the page and the files next to it
const WORDS = [/gs-loc/i, /\bwloc\b/i, /locationd/i, /CapacitorHttp/, /\bALS/, /[a-z]ALS\b/, /\bals[A-Z]\w*/, /EXT\.als\b/, /["'`]als["'`]/, /apple_wps/i, /GrapheneOS/i, /ALS_Kt/i, /chakotay/i, /NetworkLocation\b/, /PositioningService/, /Location Services/i,
  /servicios de localizaci[oó]n/i, /Ortungsdienst/i, /(?:answers?|cells?|places?) from Apple/i, /respuestas? de Apple/i, /Antwort(?:en)? von Apple/i, /\{a\} looked up/, /LOOKUP/, /location lookup/i, /demo ALS/];
// in the texts of the scripts, which may ask for the platform 'android'; everywhere else, the HTML of the page included, in small and capital
// letters. There without \b: in a compiled .plist a length stands before the text, and it can be a letter
const OTHERS = /\bAndroid|\bSamsung\b|\bGoogle Play\b|\bPlay Store\b/, ANYWHERE = /Android|Samsung|Google Play|Play Store/i;
// what iOS itself shows of an app; the ones in a framework or bundle are not ours
const SHOWN = /\.(?:plist|strings)$/i, THEIRS = /\.(?:framework|bundle)[\\/]/i;
// Capacitor's own library in the app has a script that names its HTTP plugin (native-bridge.js in Capacitor.framework)
const CAPACITORS = [/CapacitorHttp/];
// in every other file of an app, the compiled ones included. The last one: up to 2026-12-30 the app looked at a system file in this folder,
// outside its own area, to see whether the Baseband profile is installed
const TRACES = ['gs-loc', 'clls/wloc', 'com.apple.locationd', 'LOOKUP_BEGIN', 'Logging/Subsystems'].flatMap(s => [Buffer.from(s, 'latin1'), Buffer.from(s, 'utf16le'), Buffer.from(s, 'utf16le').swap16()].map(b => [s, b]));
const TEXT = /\.(?:html?|m?js|css|json|txt|md|webmanifest|map|svg|xml|plist|strings)$/i, NAMES = Object.keys(MARKS);
// Capacitor puts these next to the page; without a Cordova plugin they are empty. packageClassList is what it adds to its settings
const CAPACITOR = ['cordova.js', 'cordova_plugins.js'], CONFIG = 'capacitor.config.json';
const fail = m => { throw new Error(m); };

/** The text without what stands between the marks; every irregularity is an error. */
function reduce(text, name) {
  const M = MARKS[name] || fail(`${name}: no marks are defined for this file`), rest = [], cut = [], seen = new Set(); let from = 0, kind = null, part = [];
  text.split('\n').forEach((line, i) => {
    const at = `${name}, line ${i + 1}: `, b = M.parts.find(p => p.begin.test(line)), e = M.parts.find(p => p.end.test(line));
    if (b) { if (from) fail(`${at}a part begins inside the one of line ${from}`); from = i + 1; kind = b; part = []; }
    else if (e) { if (!from) fail(at + 'a part ends that has not begun'); if (e !== kind) fail(`${at}this is the end of another kind of part than the one of line ${from}`); if (!part.some(l => l.trim())) fail(`${at}nothing stands between the marks`); cut.push(part.join('\n')); seen.add(e); from = 0; }
    else if (M.like.test(line)) fail(at + 'a mark has to stand alone on its line, exactly as in scripts/store-www.js');
    else (from ? part : rest).push(line);
  });
  if (from) fail(`${name}, line ${from}: this part has no end`);
  if (M.needed) for (const p of M.parts) if (!seen.has(p)) fail(`${name}: no marks found for ${p.what}`);
  const out = rest.join('\n'), html = /\.html$/.test(name);
  if (html) {
    const code = scripts(out); if (!code.length) fail(name + ': no script found');
    for (const c of code) try { new vm.Script(c); } catch (e) { fail(`${name}: without the marked parts the script does not compile: ${e.message}`); }
  }
  const left = [...found(out, name), ...others(out, name)]; if (left.length) fail(left.join('\n'));
  if (html) {
    const plain = readable(out).replace(KEPT, '');
    for (const c of cut) for (const [, id] of c.matchAll(/^(?:const|let|var|class|function|async function)\s+([\w$]+)/gm)) if (new RegExp(`(?<![\\w$])${id.replace(/\$/g, '\\$')}(?![\\w$])`).test(plain)) fail(`${name}: ${id} is still used, but it is defined between the marks`);
    for (const c of cut) for (const [, id] of c.matchAll(/\bid="([\w-]+)"/g)) if (new RegExp(`(?<![\\w-])${id}(?![\\w-])`).test(plain)) fail(`${name}: the element ${id} is still used, but it is made between the marks`);
    for (const c of cut) for (const [, k] of c.matchAll(/(?:^\s*|\],\s*)\['((?:[^'\\]|\\.)*)','/gm)) if (k.length > 15 ? plain.includes(k) : plain.includes(`'${k}'`)) fail(`${name}: the text "${k}" is still used, but its translations stand between the marks`);
  }
  return out;
}
const scripts = html => [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]);
/** Without the WebAssembly module: 100 KB of random letters contain every short word sooner or later. */
const readable = t => t.replace(/(["'`])[A-Za-z0-9+/=]{2000,}\1/g, "''");
/** A script with its comments blanked: they may name what no user sees. Strings, templates and regular expressions are stepped over whole;
 *  a slash begins an expression where no value stands before it. The caller checks that the result still compiles. */
function bare(js) {
  const S = { string: /'(?:[^'\\\n]|\\[\s\S])*'|"(?:[^"\\\n]|\\[\s\S])*"/y, regex: /\/(?:[^\\/[\n]|\\.|\[(?:[^\]\\\n]|\\.)*\])+\/[a-z]*/y, comment: /\/\/[^\n]*|\/\*[\s\S]*?\*\//y, word: /[\w$]+/y, text: /(?:[^`\\$]|\\[\s\S]|\$(?!\{))*/y };
  const open = [], at = (k, i) => { S[k].lastIndex = i; const m = S[k].exec(js); return m ? m[0] : null; }; let out = '', i = 0, before = '';
  while (i < js.length) {
    const c = js[i]; let t = null;
    if (c === '`' || (c === '}' && open.length && open[open.length - 1] === 0)) { if (c === '}') open.pop(); t = c + at('text', i + 1); const n = js.slice(i + t.length, i + t.length + 2); if (n === '${') { t += n; open.push(0); before = '('; } else { t += '`'; before = 'a'; } }
    else if (c === '/' && (t = at('comment', i))) { out += t.replace(/[^\n]/g, ' '); i += t.length; continue; }
    else if ((c === "'" || c === '"') && (t = at('string', i))) before = 'a';
    else if (c === '/' && !/[\w$)\]]$/.test(before) && (t = at('regex', i))) before = 'a';
    else if ((t = at('word', i))) before = /^(?:return|typeof|case|in|of|delete|void|throw|new|else|do|await|yield)$/.test(t) ? '(' : t;
    else { t = c; if (/\S/.test(c)) before = c; if (open.length) { if (c === '{') open[open.length - 1]++; else if (c === '}') open[open.length - 1]--; } }
    out += t; i += t.length;
  }
  try { new vm.Script(out); } catch (e) { fail('scripts/store-www.js cannot tell the comments of the page from its code: ' + e.message); }
  return out;
}
/** Texts that name another phone system. → list of complaints */
function others(text, name) {
  const t = readable(text), blank = s => s.replace(/[^\n]/g, ' '), out = [];
  if (/\.m?js$/i.test(name)) out.push(...lines(bare(t), name, [OTHERS]));
  else if (/\.html?$/i.test(name)) { const page = t.replace(/<!--[\s\S]*?-->/g, blank), S = /(<script>)([\s\S]*?)(<\/script>)/g; out.push(...lines(page.replace(S, blank), name, [ANYWHERE]));
    let at = 0, code = ''; for (const m of page.matchAll(S)) { code += blank(page.slice(at, m.index)) + blank(m[1]) + bare(m[2]) + blank(m[3]); at = m.index + m[0].length; } out.push(...lines(code, name, [OTHERS])); }
  else out.push(...lines(t, name, [ANYWHERE]));
  return out.map(x => x + ' (another phone system is named)');
}
/** The text of a .plist or .strings file. Compiled ones, as they are in an app, hold it in one or two bytes a letter. */
const shown = raw => raw.includes(0) ? raw.toString('latin1').replace(/\0/g, '').replace(/[^\n -~]/g, ' ') : raw.toString('utf8');
const lines = (t, name, words) => t.split('\n').flatMap((l, i) => words.flatMap(w => { const m = w.exec(l); return m ? [`${name}, line ${i + 1}: "${l.slice(Math.max(0, m.index - 30), m.index + 40).trim()}"`] : []; }));
/** What of the lookup is in a text file. elsewhere: not in the folder of the page. → list of complaints */
function found(text, name, elsewhere = false) {
  let t = readable(text); const n = t.split(KEPT).length - 1, out = [];
  if (path.basename(name) === 'index.html') { if (n !== 1) out.push(`${name}: the line that recognises stored answers is there ${n} times, not once: ${KEPT}`); t = t.replace(KEPT, ''); }
  return out.concat(lines(t, name, elsewhere ? WORDS.filter(w => !CAPACITORS.some(c => c.source === w.source)) : WORDS));
}
const read = f => fs.readFileSync(f, 'utf8');
/** Every entry below a folder: { name: 'a/b.txt', kind: 'file' | 'link' | 'empty' (a folder) | 'other' } */
function tree(dir, base = '') {
  const l = fs.readdirSync(path.join(dir, base), { withFileTypes: true }); if (!l.length && base) return [{ name: base, kind: 'empty' }];
  return l.flatMap(e => { const name = path.join(base, e.name); return e.isDirectory() ? tree(dir, name) : [{ name, kind: e.isFile() ? 'file' : e.isSymbolicLink() ? 'link' : 'other' }]; });
}
/** What has to lie in the folder of the page. → Map of name → bytes */
function wanted(www) {
  const l = new Map(CAPACITOR.map(n => [n, Buffer.alloc(0)]));
  for (const { name, kind } of tree(www)) { if (kind !== 'file') fail(`www/${name} is not an ordinary file`); if (l.has(name)) fail(`www/${name}: Capacitor writes a file of this name`);
    const raw = fs.readFileSync(path.join(www, name)); if (!NAMES.includes(name) && TEXT.test(name)) { const bad = others(raw.toString('utf8'), name); if (bad.length) fail(bad.join('\n')); }
    l.set(name, NAMES.includes(name) ? Buffer.from(reduce(raw.toString('utf8'), name)) : raw); }
  for (const n of NAMES) if (!l.has(n)) fail(`www/${n} is missing`);
  return l;
}
/** Writes the reduced files of one www/ into a folder that has the others already. If that fails there is no page in it: Capacitor's
 *  CLI goes on after a failed hook and reports success, and the full page must not be what stays behind. */
function put(www, to) {
  for (const n of NAMES) fs.rmSync(path.join(to, n), { force: true });
  const done = NAMES.map(n => [n, reduce(read(path.join(www, n)), n)]);
  for (const [n, t] of done) fs.writeFileSync(path.join(to, n), t);
  const bad = check(to, www); if (bad.length) { for (const n of NAMES) fs.rmSync(path.join(to, n), { force: true }); fail(bad.join('\n')); }
}
function make(to, www = path.join(ROOT, 'www')) {
  if (fs.existsSync(to) && fs.readdirSync(to).length) fail(to + ' is not empty');
  fs.cpSync(www, to, { recursive: true }); put(www, to); return to;
}
/** Looks through a folder. → list of complaints; none: the page is in it, made from this www/, nothing else lies next to it, and the
 *  other files of the app show nothing of the lookup and name no other phone system where iOS shows it */
function check(dir, www = path.join(ROOT, 'www')) {
  if (!fs.existsSync(dir)) return [dir + ' does not exist'];
  let want; try { want = wanted(www); } catch (e) { return [e.message]; }
  const bad = [], all = tree(dir), pages = new Set(path.basename(path.resolve(dir)) === 'public' ? ['.'] : []), above = (n, d) => d === '.' || n.startsWith(d + path.sep);
  for (const { name, kind } of all) { const at = name.split(path.sep), i = at.indexOf('public'); if (i >= 0) pages.add(at.slice(0, i + 1).join(path.sep)); if (kind === 'file' && /^index\.html?$/i.test(path.basename(name))) pages.add(path.dirname(name)); }
  for (const { name, kind } of all) {
    if (kind === 'link') bad.push(`${name} is a symbolic link`); else if (kind === 'other') bad.push(`${name} is not an ordinary file`); if (kind !== 'file') continue;
    const raw = fs.readFileSync(path.join(dir, name)), elsewhere = ![...pages].some(d => above(name, d)); if (TEXT.test(name)) bad.push(...found(raw.toString('utf8'), name, elsewhere)); if (elsewhere && SHOWN.test(name) && !THEIRS.test(name)) bad.push(...others(shown(raw), name));
    for (const [s, bytes] of TRACES) if (raw.includes(bytes)) bad.push(`${name}: contains "${s}"`);
  }
  if (!all.some(f => f.kind === 'file' && path.basename(f.name) === 'index.html')) bad.push(`${dir}: there is no index.html in it (${all.length} files)`);
  for (const d of pages) {
    const here = new Set(all.map(f => path.relative(d, f.name)).filter(n => !n.startsWith('..')));
    for (const n of here) if (!want.has(n)) bad.push(`${path.join(d, n)} does not belong there: neither www/ nor Capacitor has such a file`);
    for (const [n, bytes] of want) { const f = path.join(dir, d, n); if (!here.has(n)) { if (!CAPACITOR.includes(n)) bad.push(`${path.join(d, n)} is missing: run npx cap copy ios`); } else if (fs.lstatSync(f).isFile() && !fs.readFileSync(f).equals(bytes)) bad.push(`${path.join(d, n)} ${CAPACITOR.includes(n) ? 'is not empty, as Capacitor leaves it without a Cordova plugin' : `was not made from the current www/${n}: run npx cap copy ios`}`); }
    const conf = path.join(dir, d, '..', CONFIG); if (path.basename(path.resolve(dir, d)) === 'public' && fs.existsSync(conf)) bad.push(...config(conf, path.join(www, '..', CONFIG)));
  }
  return [...new Set(bad)];
}
/** The settings Capacitor reads in the app: the ones of this repository. With "server" the app can load its page from elsewhere. */
function config(file, ours) {
  let c; try { c = JSON.parse(read(file)); } catch (e) { return [`${CONFIG} cannot be read: ${e.message}`]; }
  const { packageClassList, ...rest } = c, flat = o => JSON.stringify(Object.entries(o).sort()); if ('server' in rest) return [`${CONFIG}: "server" ${JSON.stringify(rest.server)}: the app would not load the page that was checked`];
  return fs.existsSync(ours) && flat(rest) !== flat(JSON.parse(read(ours))) ? [`${CONFIG} differs from the one of the repository: run npx cap copy ios`] : [];
}
module.exports = { reduce, make, put, check, bare };

if (require.main === module) {
  const [a, b] = process.argv.slice(2), usage = 'usage: store-www.js <new folder> | --check <folder> | --hook';
  try {
    if (a === '--hook') {
      const platform = process.env.CAPACITOR_PLATFORM_NAME, root = process.env.CAPACITOR_ROOT_DIR || ROOT;
      if (platform === 'ios') { const to = path.join(root, 'ios/App/App/public'); put(process.env.CAPACITOR_WEB_DIR || path.join(root, 'www'), to); console.log('store-www: the iPhone app gets the page without the location lookup and without the texts about Android'); }
      else if (platform !== 'android' && platform !== 'web') fail('CAPACITOR_PLATFORM_NAME is ' + (platform ? `"${platform}"` : 'not set') + ': Capacitor\'s CLI starts this');
    } else if (a === '--check' && b) {
      const bad = check(path.resolve(b)); if (bad.length) fail(bad.slice(0, 20).join('\n') + (bad.length > 20 ? `\n… ${bad.length} in all` : ''));
      console.log(`store-www: ok, the page in ${b} is www/ without the location lookup and the texts about Android, and nothing else`);
    } else if (a && !a.startsWith('-') && !b) console.log('store-www: ' + make(path.resolve(a)));
    else fail(usage);
  } catch (e) { console.error('store-www: FAIL\n' + e.message); process.exit(1); }
}
