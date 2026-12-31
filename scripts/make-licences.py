#!/usr/bin/env python3
"""Puts www/licences.txt together, the file that About shows and that goes out with both apps: NOTICE, then the licence texts.

  make-licences.py            after a change of NOTICE or LICENSE
  make-licences.py --check    only says whether the file is up to date (scripts/smoke.js does)

Both fail when NOTICE does not name somebody whose copyright line stands in Capacitor's sources, or not the file: the apps carry
that code. Without node_modules (`npm ci`) this part is left out, and the script says so.

The MIT and Apache-2.0 texts are kept in the file itself, the BSD text (Chromium's LICENSE) stands below; NOTICE and LICENSE are copied in.
"""
import os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'www/licences.txt')
PARTS = ('NOTICES', 'MIT LICENCE', 'BSD 3-CLAUSE LICENCE', 'APACHE LICENSE, VERSION 2.0', 'GNU GENERAL PUBLIC LICENSE, VERSION 3')

BSD = """Redistribution and use in source and binary forms, with or without modification, are permitted provided that the
following conditions are met:

   * Redistributions of source code must retain the above copyright notice, this list of conditions and the following
     disclaimer.
   * Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the following
     disclaimer in the documentation and/or other materials provided with the distribution.
   * Neither the name of Google LLC nor the names of its contributors may be used to endorse or promote products derived
     from this software without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES,
INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL,
EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF
USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT
LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF
THE POSSIBILITY OF SUCH DAMAGE."""


def read(path):
    with open(os.path.join(ROOT, path), encoding='utf-8') as f:
        return f.read()


def unnamed():
    """Files of Capacitor's libraries with a copyright line that NOTICE does not cover. → ['holder (file)']"""
    notice, base, out = read('NOTICE'), os.path.join(ROOT, 'node_modules/@capacitor'), []
    if not os.path.isdir(base):
        print('Capacitor\'s own notices were not compared: there is no node_modules')
    for part in ('android/capacitor/src/main', 'ios/Capacitor/Capacitor', 'ios/CapacitorCordova', 'core/dist'):
        for folder, _, files in os.walk(os.path.join(base, part)):
            for name in sorted(files):
                if not name.endswith(('.java', '.kt', '.swift', '.h', '.m', '.js', '.xml', '.css')):
                    continue
                for m in re.finditer(r'copyright\s*(?:\(c\)|©)?\s*\d{4}[-–\d ,]*(?:present)?\s+(\S[^\n]*)', read(os.path.join(folder, name))[:4000], re.I):
                    holder = re.sub(r'\s*all rights reserved.*', '', m.group(1), flags=re.I).strip(' .*/')
                    if holder not in notice or holder != 'Drifty Co' and name not in notice:      # Drifty Co: Capacitor itself
                        out.append('%s (%s)' % (holder, os.path.relpath(os.path.join(folder, name), base)))
    return out


bar = '=' * 78
heading = lambda name: '%s\n%s\n%s\n\n' % (bar, name, bar)
have = read(OUT)
texts = {'NOTICES': read('NOTICE').strip('\n'), PARTS[2]: BSD, PARTS[4]: read('LICENSE').strip('\n')}
for name in PARTS:
    if name not in texts:       # it ends where the next heading or the file ends
        m = re.search(re.escape(heading(name)) + r'(.*?)(?=%s\n[^\n]+\n%s\n|\Z)' % (bar, bar), have, re.S)
        texts[name] = m.group(1).strip('\n') if m else sys.exit('www/licences.txt: the part "%s" is missing' % name)
want = 'This file holds, in this order: ' + ', '.join(n.lower() if n == 'NOTICES' else n for n in PARTS) + '.\n\n'
want += '\n\n'.join(heading(n) + texts[n] for n in PARTS) + '\n'
missing = unnamed()
if missing:
    sys.exit('NOTICE does not name, for code in the apps: ' + '; '.join(missing))
if '--check' in sys.argv:
    sys.exit(0 if want == have else 'www/licences.txt does not match NOTICE and LICENSE: run scripts/make-licences.py')
with open(OUT, 'w', encoding='utf-8') as f:
    f.write(want)
print('www/licences.txt: %d KB' % (len(want.encode()) // 1024))
