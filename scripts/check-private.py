#!/usr/bin/env python3
"""Looks for identifiers of your own captures in what a push would publish. Run it before every push.

  check-private.py --learn FOLDER    once per capture: reads the decoded files in FOLDER (*.cells.csv, *.commcenter.csv/.log,
                                     *.dump.txt, recordings of the USB bridge) and adds their identifiers to your list
  check-private.py                   compares the tracked files, and every commit of the current branch that no remote has yet, with
                                     the list
  check-private.py --selftest        with made-up captures and a made-up repository

Exit code: 0 nothing found, 1 something found, 2 not checked (there is no list yet, or git does not answer).

The list lies outside the repository, in ~/.config/unidentified/private-ids.json, readable by you only. It holds salted hashes,
so that no program shows a value by accident. It is no secret box: a cell id has few digits, and whoever has the list can find
it by trying all of them. Treat the list like the captures. No value is ever printed, only its kind, the file and the line.

What it knows: cell ids and area codes (5 digits and more), numbers as long as an IMSI, IMEI or SIM card number, phone numbers,
whole packets, the times of readings, the names of captures. What it cannot know: names, places, pictures, shorter numbers, and
a value that was written in another way (hexadecimal, for example).
"""
import argparse, base64, csv, glob, gzip, hashlib, hmac, json, os, re, secrets, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIST = os.path.join(os.environ.get('XDG_CONFIG_HOME') or os.path.expanduser('~/.config'), 'unidentified/private-ids.json')
FILES = ('*.cells.csv', 'cells*.csv', '*.commcenter.csv', '*.commcenter.log', '*.dump.txt', 'dump*.txt', '*.ndjson', '*.ndjson.gz')
CELL, AREA, LONG, PHONE, PACKET, TIME, NAME = 'cell id', 'area code', 'subscriber or device number', 'phone number', 'packet', 'time of a reading', 'capture name'
NO_VALUE = {'65535', '16777215', '268435455', '2147483647', '4294967295', '68719476735'}      # "not available" in the packets
FIELD = re.compile(r'(?:\b|Gsm)(cell_?id|ci|nci|eci|tac|lac)"?\s*[=:]\s*"?(\d{5,11})\b', re.I)
B64, WHEN = re.compile(r'[A-Za-z0-9+/]{40,}={0,2}'), re.compile(r'(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d:\d\d)')
PACKED = re.compile(r'(?:Bin=\[|"d":\[")([A-Za-z0-9+/]{40,}={0,2})')      # only what surely is one: a long path looks like base64, too
CAPTURE = re.compile(r'(?<!\d)(\d{4})[-./:](\d\d)[-./:](\d\d)[T_ ]{1,2}(\d\d)[-:.](\d\d)[-:.](\d\d)')      # the time in a capture's name, however it is written
SPACED = re.compile(r'\+?\d[\d ()./-]{6,}\d')
csv.field_size_limit(1 << 30)


def words(text):
    """(kind, value) of everything in a text that could stand for one of the learned identifiers"""
    for m in re.finditer(r'\d{5,22}', text):
        v = m.group()
        yield CELL, v
        yield AREA, v
        yield LONG, v
    for m in SPACED.finditer(text):
        d = re.sub(r'\D', '', m.group())
        if len(d) >= 8:
            yield PHONE, d[-8:]             # with or without country code, with or without spaces
    for m in B64.finditer(text):
        yield PACKET, m.group()
    for m in WHEN.finditer(text):
        yield TIME, ' '.join(m.groups())
    for m in CAPTURE.finditer(text):
        yield NAME, '%s.%s.%s_%s-%s-%s' % m.groups()


def lines_of(path):
    with (gzip.open if path.endswith('.gz') else open)(path, 'rt', encoding='utf-8', errors='replace', newline='') as f:
        try:
            yield from f
        except EOFError:                    # a recording that was cut off
            return


def learn(folder):
    """(kind, value) of the identifiers in a folder of decoded captures"""
    paths = sorted({p for pattern in FILES for p in glob.glob(os.path.join(glob.escape(folder), '**', pattern), recursive=True) if os.path.isfile(p)})
    for path in paths:
        for v in CAPTURE.findall(os.path.basename(path)):
            yield NAME, '%s.%s.%s_%s-%s-%s' % v
        if re.search(r'cells[^/]*\.csv$', os.path.basename(path)):
            for row in csv.DictReader(lines_of(path)):
                yield CELL, (row.get('cell') or '').strip()
                yield AREA, (row.get('tac') or '').strip()
                for m in WHEN.finditer(row.get('timestamp') or ''):
                    yield TIME, ' '.join(m.groups())
            continue
        for line in lines_of(path):
            for m in FIELD.finditer(line):
                yield (AREA if m.group(1).lower() in ('tac', 'lac') else CELL), m.group(2)
            for v in re.findall(r'(?<![\w.])(\d{14,17}|89\d{16,20})(?![\w.])', line):
                yield LONG, v
            for v in re.findall(r'(?<![\w+/])\+(\d{8,15})(?!\w)', line):
                yield PHONE, v[-8:]
            for v in PACKED.findall(line):
                yield PACKET, v
    if not paths:
        raise SystemExit('no decoded capture in this folder: scripts/sysdiagnose2csv.sh makes them')


def usable(kind, v):
    if kind in (CELL, AREA, LONG):
        return v.isdigit() and len(v) >= 5 and len(set(v)) > 1 and v not in NO_VALUE
    return bool(v)


def digest(salt, kind, v):
    return hmac.new(salt, (kind + '\0' + v).encode(), hashlib.sha256).hexdigest()[:20]


def load(path):
    with open(path, encoding='utf-8') as f:
        d = json.load(f)
    return bytes.fromhex(d['salt']), {k: set(v) for k, v in d['ids'].items()}


def cmd_learn(folder, path):
    if os.path.commonpath([os.path.realpath(path), os.path.realpath(ROOT)]) == os.path.realpath(ROOT):
        raise SystemExit('the list must not lie in the repository')
    if not os.path.isdir(folder):
        raise SystemExit('this folder does not exist')
    salt, ids = load(path) if os.path.exists(path) else (secrets.token_bytes(16), {})
    before = sum(map(len, ids.values()))
    for kind, v in set(learn(folder)):
        if usable(kind, v):
            ids.setdefault(kind, set()).add(digest(salt, kind, v))
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path + '.part', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump({'salt': salt.hex(), 'ids': {k: sorted(v) for k, v in sorted(ids.items())}}, f)
    os.replace(path + '.part', path)
    print('learned %d new identifiers; the list now has: %s' % (sum(map(len, ids.values())) - before, ', '.join('%d × %s' % (len(v), k) for k, v in sorted(ids.items())) or 'none'))
    return 0


def git(root, *args, data=None):
    p = subprocess.run(['git', '-C', root, *args], input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if p.returncode:
        raise SystemExit(2)
    return p.stdout


def texts(root):
    """(where, text) of all that a push would publish"""
    for name in git(root, 'ls-files', '-z').decode('utf-8', 'surrogateescape').split('\0'):
        path = os.path.join(root, name)
        if name and os.path.isfile(path) and not os.path.islink(path):
            with open(path, 'rb') as f:
                yield name, f.read().decode('utf-8', 'replace')
    seen = set()
    new = git(root, 'rev-list', 'HEAD', '--not', '--remotes').decode().split()
    for commit in new:
        yield 'commit %s, message' % commit[:8], git(root, 'log', '-1', '--format=%B', commit).decode('utf-8', 'replace')
        for entry in git(root, 'ls-tree', '-rz', commit).decode('utf-8', 'surrogateescape').split('\0'):
            meta, _, name = entry.partition('\t')
            if name and meta.split()[1] == 'blob' and (meta.split()[2], name) not in seen:
                seen.add((meta.split()[2], name))
                yield 'commit %s, %s' % (commit[:8], name), git(root, 'cat-file', 'blob', meta.split()[2]).decode('utf-8', 'replace')


def cmd_check(path, root):
    if not os.path.exists(path):
        print('not checked: there is no list yet. Make it with  scripts/check-private.py --learn <folder with decoded captures>')
        return 2
    salt, ids = load(path)
    known, hits, places, current = {}, 0, 0, set()

    def find(text):
        for kind, v in words(text):
            if kind not in ids:
                continue
            if (kind, v) not in known:
                known[kind, v] = digest(salt, kind, v) in ids[kind]
            if known[kind, v]:
                yield kind, v
    try:
        for where, text in texts(root):
            places += 1
            old = where.startswith('commit ')
            for number, line in [(0, where)] + list(enumerate(text.split('\n'), 1)):
                found = {(k, v) for k, v in find(line)}
                file = where.split(', ', 1)[-1]
                if old:                     # once is enough for what the working copy has as well
                    found = {x for x in found if (file, x) not in current}
                current |= {(file, x) for x in found}
                if found:
                    hits += 1
                    shown = re.sub(r'\d{4,}', '#', where.encode('ascii', 'replace').decode()) if not old else 'commit ' + where[7:15] + re.sub(r'\d{4,}', '#', where[15:].encode('ascii', 'replace').decode())
                    print('%s%s: %s' % (shown, ':%d' % number if number else ' (its name)', ', '.join(sorted({k for k, _ in found}))))
    except SystemExit:
        print('not checked: git does not answer here')
        return 2
    print('%d files and commit messages compared with %d identifiers: %s' % (places, sum(map(len, ids.values())),
          'nothing found' if not hits else 'places that hold something from your captures: %d. Do not push. What is in a commit stays in the history: ask for help before you push it anywhere' % hits))
    return 1 if hits else 0


def selftest():
    me, run = os.path.abspath(__file__), lambda *a, **k: subprocess.run([sys.executable, '-I', *a], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **k)
    with tempfile.TemporaryDirectory(prefix='check-private-') as td:
        cap, repo, home = (os.path.join(td, x) for x in ('captures', 'repo', 'config'))
        for d in (cap, repo + '/scripts'):
            os.makedirs(d)
        env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        env.update(XDG_CONFIG_HOME=home, HOME=td, GIT_CONFIG_NOSYSTEM='1')
        packet, cut = base64.b64encode(bytes(range(60))).decode(), 'sysdiagnose_2026.01.02_03-04-05+0000_iPhone-OS'
        secret = ['262019876', '48151', '262011234567890', '15551234', packet, '03:04:05', '03-04-05', '90817263']
        with open(os.path.join(cap, cut + '.cells.csv'), 'w') as f:
            f.write('timestamp,tech,mcc,mnc,tac,cell,pci\n2026-01-02T03:04:05Z,4G,262,01,48151,262019876,7\n2026-01-02T03:04:06Z,4G,262,01,65535,268435455,7\n')
        with open(os.path.join(cap, cut + '.commcenter.log'), 'w') as f:
            f.write('x CommCenter: { kCTRegistrationGsmCellId = 90817263; }; imsi 262011234567890 tel:+4915551234 max 18446744073709551615 Bin=[%s]\n' % packet)
        tool = os.path.join(repo, 'scripts/check-private.py')
        with open(me, encoding='utf-8') as a, open(tool, 'w', encoding='utf-8') as b:
            b.write(a.read())
        g = lambda *a: subprocess.run(['git', '-C', repo, '-c', 'user.name=x', '-c', 'user.email=x@example.org', *a], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)

        def put(name, text):
            with open(os.path.join(repo, name), 'w') as f:
                f.write(text)
            g('add', '-A')
        out = []

        def check(want, *must):
            r = run(tool, env=env)
            out.append(r.stdout)
            assert r.returncode == want and all(m in r.stdout for m in must), (want, must, r.returncode, r.stdout)
        g('init', '-q')
        with open(os.path.join(repo, '.git/info/exclude'), 'w') as f:
            f.write('scripts/\n')                    # this file names the made-up values itself
        put('a.txt', 'a cell 12345678, area 12345, 65535, 268435455, 18446744073709551615, 2026-01-02\n')
        g('commit', '-qm', 'clean')
        check(2, 'no list yet')
        r = run(tool, '--learn', cap, env=env)
        assert r.returncode == 0 and 'learned' in r.stdout, r.stdout
        out.append(r.stdout)
        listed = os.path.join(home, 'unidentified/private-ids.json')
        with open(listed) as f:
            out.append(f.read())
        assert os.name != 'posix' or os.stat(listed).st_mode & 0o777 == 0o600
        assert run(tool, '--learn', cap, '--list', os.path.join(repo, 'x.json'), env=env).returncode == 1 and not os.path.exists(os.path.join(repo, 'x.json'))
        check(0, 'nothing found')
        for text, kind in (('const c=262019876;', CELL), ('tac 48151', AREA), ("'262011234567890'", LONG), ('call 0155 512-34', PHONE), ('call +49 1555 1234', PHONE), ('[%s]' % packet, PACKET), ('2026-01-02 03:04:05.123', NAME + ', ' + TIME), (cut, NAME), ('2026-01-02 03-04-05', NAME), ('eci: 90817263', CELL)):
            put('a.txt', 'first line\n%s\n' % text)
            check(1, 'a.txt:2: ' + kind, 'Do not push')
        put('a.txt', 'clean again\n')
        check(0, 'nothing found')
        put('b-262019876.txt', '')
        check(1, 'b-#.txt (its name): ' + CELL)
        g('commit', '-qm', 'cell 262019876')         # gone from the files, still in a commit that nobody has yet
        g('rm', '-qf', 'b-262019876.txt')
        g('commit', '-qm', 'removed')
        check(1, ', message:1: ' + CELL, 'commit ')
        g('update-ref', 'refs/remotes/origin/main', 'HEAD')
        check(0, 'nothing found')                    # already published: not a matter of this push
        assert not [i for i, s in enumerate(secret) for o in out if s in o], 'a value was printed or stored'
    print('selftest PASS')
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--learn', metavar='FOLDER', help='add the identifiers of the decoded captures in this folder to the list')
    ap.add_argument('--list', default=LIST, help='the list (default ~/.config/unidentified/private-ids.json)')
    ap.add_argument('--selftest', action='store_true')
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    return cmd_learn(a.learn, os.path.abspath(a.list)) if a.learn else cmd_check(os.path.abspath(a.list), ROOT)


if __name__ == '__main__':
    sys.exit(main())
