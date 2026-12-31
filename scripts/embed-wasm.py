#!/usr/bin/env python3
"""Embed a .wasm file into www/index.html as gzip+base64 between the UNIFIEDLOG_WASM markers (keeps the app one file)."""
import base64, gzip, re, sys
wasm, html = sys.argv[1], sys.argv[2]
raw = open(wasm, "rb").read()
gz = gzip.compress(raw, 9, mtime=0)
b64 = base64.b64encode(gz).decode()
s = open(html, encoding="utf-8").read()
begin, end = "/*UNIFIEDLOG_WASM_BEGIN*/", "/*UNIFIEDLOG_WASM_END*/"
if begin not in s or end not in s:
    print(f"embed-wasm: markers {begin} … {end} not found in {html}; nothing embedded", file=sys.stderr)
    sys.exit(0)
old = re.search(re.escape(begin) + r"const UNIFIEDLOG_WASM_GZ_B64='([^']*)';" + re.escape(end), s)
if old and old.group(1) and gzip.decompress(base64.b64decode(old.group(1))) == raw:      # gzip differs between Python versions, the module does not
    print(f"embed-wasm: {html} already holds this module; unchanged")
    sys.exit(0)
new = f"{begin}const UNIFIEDLOG_WASM_GZ_B64='{b64}';{end}"
s2 = re.sub(re.escape(begin) + r".*?" + re.escape(end), lambda _: new, s, count=1, flags=re.S)
open(html, "w", encoding="utf-8").write(s2)
print(f"embed-wasm: {len(raw)/1048576:.2f} MB wasm → {len(gz)/1048576:.2f} MB gzip → {len(b64)/1048576:.2f} MB base64 embedded in {html}")
