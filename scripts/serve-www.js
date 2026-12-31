// Serves www/ (or the given folder, or the one in SMOKE_WWW, such as a copy made by store-www.js) on 127.0.0.1 for the smoke tests and resolves to the address of the page. Not opened as a file, because Chromium now and then
// gives such a page an empty localStorage after a reload on a busy computer (6 of 88 times, over http 0 of 88), and real use is over http, too.
const http = require('http'), fs = require('fs'), path = require('path'); const WWW = path.resolve(__dirname, '../www');
const TYPE = { '.html': 'text/html', '.js': 'text/javascript', '.txt': 'text/plain; charset=utf-8', '.png': 'image/png', '.webmanifest': 'application/manifest+json' };
module.exports = (dir = process.env.SMOKE_WWW || WWW) => new Promise(done => {
  const srv = http.createServer((q, r) => {
    const name = path.basename(new URL(q.url, 'http://x').pathname) || 'index.html', f = path.join(dir, name);
    fs.stat(f, (e, s) => { if (e || !s.isFile()) { r.writeHead(404); r.end(); return; } r.writeHead(200, { 'Content-Type': TYPE[path.extname(name)] || 'application/octet-stream', 'Cache-Control': 'no-store' }); fs.createReadStream(f).pipe(r); });
  });
  srv.listen(0, '127.0.0.1', () => { srv.unref(); done(`http://127.0.0.1:${srv.address().port}/index.html`); });
});
