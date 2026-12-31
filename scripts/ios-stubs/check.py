#!/usr/bin/env python3
"""The parts of scripts/check-ios.sh that need no Swift compiler.

  check.py project            project.pbxproj lists every file of ios/App/App in all four places; plugins, manifest (its list of
                              collected data against the table in docs/privacy.md), strings, the pinned Swift packages; no text
                              names another phone system (store-www.js looks for that in the page); no full path to a place
                              outside the app
  check.py stubs              the stand-in modules say what Apple's documentation and Capacitor's sources say
  check.py prepare <out>      copies the sources for the compiler (Linux has no Objective-C, so its attributes are blanked)
  check.py refresh-docs       fetches the documentation pages again into apple-docs.json (the only part that uses the network)

ROOT (environment) points at another copy of the repository; check-ios.sh --selftest uses it for its damaged copies.
"""
import glob, json, os, plistlib, re, sys, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get('ROOT') or os.path.dirname(os.path.dirname(HERE))
APP, STUBS = os.path.join(ROOT, 'ios/App/App'), os.path.join(ROOT, 'scripts/ios-stubs')
PBX, DOCS = os.path.join(ROOT, 'ios/App/App.xcodeproj/project.pbxproj'), os.path.join(STUBS, 'apple-docs.json')
RESOLVED = 'ios/App/App.xcodeproj/project.xcworkspace/xcshareddata/swiftpm/Package.resolved'
CAPACITOR = os.path.join(ROOT, 'node_modules/@capacitor/ios/Capacitor/Capacitor')
PRIVACY = 'bundleresources/app-privacy-configuration/'
REASONS = PRIVACY + 'nsprivacyaccessedapitypes/nsprivacyaccessedapitype'
COLLECTED = PRIVACY + 'nsprivacycollecteddatatypes/nsprivacycollecteddatatype'      # + 'purposes': the values for the reasons
# App Review Guideline 2.3.10; the same names as OTHERS in scripts/store-www.js
OTHERS = re.compile('Android|Samsung|Google Play|Play Store', re.I)
# a comment may name them. Strings are stepped over whole, an address in one holds a //
COMMENT = {'.swift': r'("""[\s\S]*?"""|"(?:[^"\\\n]|\\.)*")|//[^\n]*|/\*[\s\S]*?\*/', '.strings': r'("(?:[^"\\]|\\.)*")|//[^\n]*|/\*[\s\S]*?\*/', '.plist': r'()<!--[\s\S]*?-->', '.storyboard': r'()<!--[\s\S]*?-->', '.xcstrings': None}
# a system folder at the start of a string or after file://, a way up out of a folder, and any full path given to a function that opens one
OUTSIDE = re.compile(r'''"\s*(?:file://\w*)?/{1,2}(?:\./)?(?:private|var|System|Library|Applications|Developer|Users|Volumes|usr|etc|dev|tmp|bin|sbin|opt|cores)(?=[/"])[^"\n]*|/private/var/[^"\n]*|[^"\n]*\.\./[^"\n]*|\b(?:fileURLWithPath|filePath|atPath|toPath|contentsOfFile):\s*"/[^"\n]*''')
problems = []


def bad(msg):
    problems.append(msg)


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def version(text):
    return tuple(int(x) for x in str(text).split('.'))


def swift_files():
    return sorted(glob.glob(APP + '/*.swift'))


# ---------------------------------------------------------------- project
def collected(manifest, names):
    """The data the manifest calls collected, and the answers for App Store Connect in docs/privacy.md, must be the same: Apple shows
    both. An answer in the table is "None" or "Coarse location; purpose: app functionality"; <br> stands between two of them."""
    words = lambda name, head: re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', name[len(head):]).lower()
    KIND, WHY = 'NSPrivacyCollectedDataType', 'NSPrivacyCollectedDataTypePurpose'
    types, purposes = ({words(n, h): n for n in names[k]} for k, h in (('types', KIND), ('purposes', WHY)))
    want = {KIND: str, KIND + 'Linked': bool, KIND + 'Tracking': bool, KIND + 'Purposes': list}
    ours = set()
    for d in manifest.get('NSPrivacyCollectedDataTypes', []):
        if set(d) != set(want) or any(type(d[k]) is not t for k, t in want.items()):
            bad('PrivacyInfo.xcprivacy: an entry of NSPrivacyCollectedDataTypes needs exactly %s' % ', '.join('%s (%s)' % (k, t.__name__) for k, t in want.items()))
            continue
        for value, known in [(d[KIND], names['types'])] + [(p, names['purposes']) for p in d[KIND + 'Purposes']]:
            if value not in known:
                bad('PrivacyInfo.xcprivacy: %s is no value that Apple lists' % value)
        ours.add((words(d[KIND], KIND), d[KIND + 'Linked'], d[KIND + 'Tracking'], tuple(sorted(words(p, WHY) for p in d[KIND + 'Purposes']))))
    page = read(os.path.join(ROOT, 'docs/privacy.md'))
    rows = dict(re.findall(r'^\| (Data (?:used to track|linked to|not linked to) you) \| ([^|]*?) \|', page[page.find('**Apple, App privacy'):], re.M))
    if set(rows) != {'Data used to track you', 'Data linked to you', 'Data not linked to you'}:
        bad('docs/privacy.md: the table "Apple, App privacy" does not have its three rows about data any more')
        return
    said = {}
    for row, answer in rows.items():
        for part in [] if answer == 'None' else re.split(r'\s*<br>\s*', answer.lower()):
            what, _, why = part.partition('; purpose: ')
            why = tuple(sorted(x.strip() for x in why.split(',') if x.strip()))
            if what not in types or not why or [x for x in why if x not in purposes]:
                bad('docs/privacy.md, "%s": "%s" is not a kind of data with a purpose, in Apple\'s words' % (row, part))
            said[row, what] = why
    track = {what for row, what in said if row == 'Data used to track you'}
    form = {(what, row == 'Data linked to you', what in track, why) for (row, what), why in said.items() if row != 'Data used to track you'}
    for what, linked, tracking, why in sorted(ours ^ form):
        bad('PrivacyInfo.xcprivacy and docs/privacy.md do not agree. Only %s has: %s, %slinked to the user, %stracking, for %s'
            % ('the manifest' if (what, linked, tracking, why) in ours else 'the document', what, '' if linked else 'not ', '' if tracking else 'no ', ', '.join(why)))


def section(pbx, name):
    m = re.search(r'/\* Begin %s section \*/(.*?)/\* End %s section \*/' % (name, name), pbx, re.S)
    return m.group(1) if m else ''


def project():
    pbx = read(PBX)
    refs, builds = {}, {}
    for rid, body in re.findall(r'^\s*([0-9A-F]{24}) /\*.*?\*/ = \{isa = PBXFileReference;(.*?)\};$', section(pbx, 'PBXFileReference'), re.M):
        m = re.search(r'path = "?([^";]+)"?;', body)
        refs[rid] = m.group(1) if m else ''
    for bid, rid in re.findall(r'^\s*([0-9A-F]{24}) /\*.*?\*/ = \{isa = PBXBuildFile; fileRef = ([0-9A-F]{24})', section(pbx, 'PBXBuildFile'), re.M):
        builds.setdefault(rid, []).append(bid)
    ids = re.findall(r'^\s*([0-9A-F]{24}) (?:/\*.*?\*/ )?= \{\s*isa = ', pbx, re.M)
    for i in sorted({i for i in ids if ids.count(i) > 1}):
        bad('project.pbxproj defines the id %s more than once' % i)
    listed = lambda text: re.findall(r'^\s*([0-9A-F]{24}) /\*.*?\*/,$', text, re.M)
    group, variants = listed(section(pbx, 'PBXGroup')), {}
    for vid, body in re.findall(r'([0-9A-F]{24}) /\* [^*]+ \*/ = \{\s*isa = PBXVariantGroup;(.*?)\n\t\t\};', section(pbx, 'PBXVariantGroup'), re.S):
        for rid in listed(body):
            variants[rid] = vid
    phase = {'Sources': listed(section(pbx, 'PBXSourcesBuildPhase')), 'Resources': listed(section(pbx, 'PBXResourcesBuildPhase'))}

    files = [f for f in os.listdir(APP) if not f.startswith('.')] + ['Base.lproj/' + f for f in os.listdir(APP + '/Base.lproj')]
    generated = {'public', 'capacitor.config.json', 'config.xml'}   # written by `npx cap sync ios`, not in git
    for name in sorted(files):
        if name in generated or name in ('Base.lproj', 'Info.plist'):
            continue
        want = 'Sources' if name.endswith('.swift') else 'Resources' if name.endswith(('.xcprivacy', '.xcassets', '.storyboard', '.strings', '.xcstrings')) else None
        if want is None:
            bad('%s: no rule for this kind of file in check.py' % name)
            continue
        rid = next((r for r, p in refs.items() if p == name), None)
        if rid is None:
            bad('%s is not in PBXFileReference' % name)
            continue
        owner = variants.get(rid, rid)      # a localised file belongs to its group, which is what the target lists
        if group.count(owner) != 1:
            bad('%s is in %d groups instead of one' % (name, group.count(owner)))
        ids = builds.get(owner, [])
        if len(ids) != 1:
            bad('%s has %d PBXBuildFile entries instead of one' % (name, len(ids)))
        if sum(phase[want].count(b) for b in ids) != 1:
            bad('%s is not in the %s phase exactly once' % (name, want))
    for rid, path in refs.items():
        if path.endswith(('.swift', '.xcprivacy', '.storyboard', '.xcassets')) and not os.path.exists(os.path.join(APP, path)):
            bad('project.pbxproj lists %s, which does not exist' % path)

    for name in sorted(files):
        kind = os.path.splitext(name)[1]
        if kind in COMMENT and name not in generated:
            text = read(os.path.join(APP, name))
            if COMMENT[kind]:
                text = re.sub(COMMENT[kind], lambda m: m.group(1) or re.sub(r'[^\n]', ' ', m.group(0)), text)
            for i, line in enumerate(text.split('\n')):
                if OTHERS.search(line):
                    bad('%s, line %d names another phone system: %s' % (name, i + 1, line.strip()[:80]))

    source = {os.path.basename(f): read(f) for f in swift_files()}
    everything = '\n'.join(source.values())
    # A plugin method missing on either side only fails when the page calls it.
    for name, text in source.items():
        for cls, body in re.findall(r'public class (\w+): CAPPlugin(.*?)(?=\npublic class |\Z)', text, re.S):
            named = set(re.findall(r'CAPPluginMethod\(name: "(\w+)"', body))
            found = set(re.findall(r'@objc func (\w+)\(_ call: CAPPluginCall\)', body))
            for m in sorted(named ^ found):
                bad('%s.%s: %s' % (cls, m, 'listed in pluginMethods without an "@objc func %s(_ call: CAPPluginCall)"' % m if m in named else 'not listed in pluginMethods'))
            if '@objc(%s)' % cls not in text:
                bad('%s has no @objc(%s)' % (cls, cls))
            if cls + '()' not in source.get('UnidentifiedViewController.swift', ''):
                bad('%s is not registered in UnidentifiedViewController' % cls)
    code = re.sub(r'//.*', '', everything)
    # App Review Guideline 2.5.2: an app may not read outside its own container. It asks iOS for its folders and never names a place by
    # its full path. This finds a path written out in the code; one put together from pieces at run time passes.
    for name, text in source.items():
        text = re.sub(COMMENT['.swift'], lambda m: m.group(1) or re.sub(r'[^\n]', ' ', m.group(0)), text)
        for m in OUTSIDE.finditer(text):
            bad('%s, line %d names a place outside the app (ask FileManager for a folder of the app): %s' % (name, text.count('\n', 0, m.start()) + 1, m.group(0).strip()[:80]))

    # Privacy manifest: exactly the categories of "required reason" API the code uses, with reasons Apple lists for them.
    use = {'UserDefaults': r'\bUserDefaults\b', 'FileTimestamp': r'\b(creationDate|modificationDate|contentModificationDateKey|creationDateKey|contentModificationDate|fileModificationDate|f?getattrlist(?:at|bulk)?|f?stat|fstatat|lstat)\b',
           'SystemBootTime': r'\b(systemUptime|mach_absolute_time)\b', 'DiskSpace': r'\b(volumeAvailableCapacity\w*|volumeTotalCapacity\w*|systemFreeSize|systemSize|f?statv?fs)\b', 'ActiveKeyboards': r'\bactiveInputModes\b'}
    used = {'NSPrivacyAccessedAPICategory' + k for k, r in use.items() if re.search(r, code)}
    manifest = plistlib.loads(read(APP + '/PrivacyInfo.xcprivacy').encode())
    if manifest.get('NSPrivacyTracking') is not False or 'NSPrivacyTrackingDomains' in manifest:
        bad('PrivacyInfo.xcprivacy: tracking must be false, and then Apple wants no NSPrivacyTrackingDomains (TN3181)')
    for key in set(manifest) - {'NSPrivacyTracking', 'NSPrivacyCollectedDataTypes', 'NSPrivacyAccessedAPITypes'}:
        bad('PrivacyInfo.xcprivacy: unexpected key ' + key)
    declared = {d['NSPrivacyAccessedAPIType']: d['NSPrivacyAccessedAPITypeReasons'] for d in manifest.get('NSPrivacyAccessedAPITypes', [])}
    for c in sorted(used ^ set(declared)):
        bad('PrivacyInfo.xcprivacy: %s is %s' % (c, 'used but not declared' if c in used else 'declared but not used'))
    allowed = json.loads(read(DOCS))['reasons']
    collected(manifest, json.loads(read(DOCS))['collected'])
    for c, reasons in declared.items():
        for r in reasons:
            if r not in allowed.get(c, []):
                bad('PrivacyInfo.xcprivacy: %s is not a reason Apple lists for %s' % (r, c))

    # Without these strings iOS ends the app at the first use. Camera and microphone: WebKit's file chooser offers them.
    info = plistlib.loads(read(APP + '/Info.plist').encode())
    for key in ('NSLocationWhenInUseUsageDescription', 'NSLocationAlwaysAndWhenInUseUsageDescription', 'NSCameraUsageDescription', 'NSMicrophoneUsageDescription'):
        if not str(info.get(key, '')).strip():
            bad('Info.plist: %s is missing' % key)
    if 'allowsBackgroundLocationUpdates = true' in code and 'location' not in info.get('UIBackgroundModes', []):
        bad('Info.plist: allowsBackgroundLocationUpdates needs UIBackgroundModes = location')
    # Swift packages: a version tag can be moved later, so Package.resolved names the revision. codemagic.yaml fetches with
    # -onlyUsePackageVersionsFromResolvedFile; `cap sync` writes the version of the installed Capacitor into Package.swift.
    wanted = dict(re.findall(r'\.package\(url: "([^"]+)", exact: "([^"]+)"\)', read(os.path.join(ROOT, 'ios/App/CapApp-SPM/Package.swift'))))
    pins = {p['location']: p['state'] for p in json.loads(read(os.path.join(ROOT, RESOLVED)))['pins']}
    for url in sorted(set(wanted) | set(pins)):
        state = pins.get(url, {})
        if state.get('version') != wanted.get(url) or not re.fullmatch('[0-9a-f]{40}', state.get('revision', '')):
            bad('Package.resolved has %s %s, Package.swift wants %s. The revision: git ls-remote --tags %s' % (url, state.get('version'), wanted.get(url), url))
    if 'NSAppTransportSecurity' in info:
        bad('Info.plist: an App Transport Security exception; the app only talks https')
    if info.get('UIFileSharingEnabled'):
        bad('Info.plist: UIFileSharingEnabled opens the Documents folder to every computer the phone trusts, and nothing needs it')
    if not info.get('LSSupportsOpeningDocumentsInPlace'):
        bad('Info.plist: without LSSupportsOpeningDocumentsInPlace a document type cannot be opened from other apps')
    return '%d Swift files, %d other files' % (len(source), len([f for f in files if not f.endswith('.swift')]) - 2)


# ---------------------------------------------------------------- stubs
def marks():
    """(file, line number, kind, reference, declaration) of every `//@` and `//=` mark"""
    for path in sorted(glob.glob(STUBS + '/*.swift')) + [STUBS + '/Foundation.txt']:
        lines = read(path).split('\n')
        for i, line in enumerate(lines):
            m = re.match(r'\s*//(@|=) (.+?)\s*$', line)
            if m:
                yield os.path.basename(path), i + 1, m.group(1), m.group(2), lines[i + 1].strip()


ATTR = r'(?:@(?:NSCopying|objc|discardableResult|preconcurrency)|\b(?:public|open|final|optional|convenience|required|weak|mutating|nonisolated\(unsafe\)))\s+'
squeeze = lambda s: re.sub(r'\s*([:,()\[\]{}?=]|->)\s*', r'\1', re.sub(r'\s+', ' ', s)).strip()


def signature(text):
    text = re.sub(ATTR, '', text)
    text = re.sub(r'\b(?:class|static) (let|var|func)\b', r'static \1', text)
    text = text.replace('any ', '')
    head = re.split(r'\s*\{|(?<=[\w?\]]) = (?=[A-Z"])', text)[0] if re.search(r'\b(var|let)\b', text.split('(')[0]) else text.split(' {')[0]
    return squeeze(re.sub(r'(var \w+: \w+) = \w+$', r'\1', head))


no_defaults = lambda s: re.sub(r'=(nil|\[\])', '', s)


def matches(stub, page):
    for said in page['swift']:
        kind = re.match(r'(?:@MainActor )?(class|struct|enum) (\w+)', said)
        if kind:
            m = re.match(r'(@MainActor )?(?:public |open )*(class|struct|enum) (\w+)(?:: (\w+))?', stub)
            if m and (m.group(2), m.group(3)) == kind.groups() and bool(m.group(1)) == said.startswith('@MainActor'):
                if m.group(2) != 'class' or m.group(4) in page.get('inherits', [m.group(4)]):
                    return True
            continue
        a, b = signature(stub), signature(said)
        if a != b and no_defaults(a) != no_defaults(b):
            continue
        if a != b and not (no_defaults(a) == a and 'public' not in stub and 'open' not in stub):
            continue        # a protocol cannot repeat Apple's default values, a class has to
        read_only, body = said.rstrip().endswith('{ get }'), re.search(r'\{(.*)', stub)
        if ' var ' in ' ' + said and read_only != bool(body and 'set' not in body.group(1).split('}')[0]):
            continue
        return True
    return False


def stubs():
    docs, target = json.loads(read(DOCS)), min(version(v) for v in re.findall(r'IPHONEOS_DEPLOYMENT_TARGET = ([\d.]+);', read(PBX)))
    apple = capacitor = 0
    have = os.path.isdir(CAPACITOR)
    squash = lambda s: re.sub(r'\s+', '', s)
    sources = {}
    for name, line, kind, ref, stub in marks():
        where = '%s:%d' % (name, line)
        if kind == '@':
            ref, _, excuse = ref.partition(' ~ ')
            page = docs['pages'].get(ref)
            apple += 1
            if page is None:
                bad('%s: %s is not in apple-docs.json (run check.py refresh-docs)' % (where, ref))
                continue
            if not excuse and not matches(stub, page):
                bad('%s: the stand-in differs from the documentation\n      ours : %s\n      Apple: %s%s' % (where, stub, ' | '.join(page['swift']), ' (inherits %s)' % ' or '.join(page['inherits']) if page.get('inherits') else ''))
            if page.get('ios') and version(page['ios']) > target and '~' not in ref:
                bad('%s: %s needs iOS %s, the app supports iOS %s' % (where, ref, page['ios'], '.'.join(map(str, target))))
        else:
            capacitor += 1
            file, _, quote = ref.partition(' | ')
            if have:
                sources.setdefault(file, squash(read(os.path.join(CAPACITOR, file))))
                if squash(quote) not in sources[file]:
                    bad('%s: Capacitor\'s %s no longer contains: %s' % (where, file, quote))
    # A declaration nobody checked would make the type check worthless.
    ours = re.compile(r'stub|rawValue|^extension |^@_exported|JSValue')
    for path in sorted(glob.glob(STUBS + '/*.swift')):
        if os.path.basename(path) == 'tests.swift':
            continue
        lines = read(path).split('\n')
        for i, line in enumerate(lines):
            text = line.strip()
            if re.match(r'(@\w+ |nonisolated )*(public|open)\b|(func|var|case) \w', text) and not ours.search(text) and not re.match(r'\s*//[@=] ', lines[i - 1]):
                bad('%s:%d: no `//@` or `//=` mark says where this comes from: %s' % (os.path.basename(path), i + 1, text))
    return '%d declarations against Apple\'s documentation (read %s), %d against Capacitor%s' % (apple, docs['read'], capacitor, '' if have else ' (SKIPPED: node_modules is missing)')


def fetch(page):
    r = urllib.request.Request('https://developer.apple.com/tutorials/data/documentation/%s.json' % page, headers={'User-Agent': 'Mozilla/5.0'})
    return json.load(urllib.request.urlopen(r, timeout=30))


def refresh():
    import datetime
    from concurrent.futures import ThreadPoolExecutor
    names = sorted({ref.partition(' ~ ')[0] for _, _, kind, ref, _ in marks() if kind == '@'})

    def one(name):
        d = fetch(name)
        ios = next((p for p in d['metadata'].get('platforms', []) if p.get('name') == 'iOS'), {})
        swift = [''.join(t['text'] for t in x['tokens']) for s in d.get('primaryContentSections', []) if s['kind'] == 'declarations' for x in s['declarations'] if 'swift' in x['languages']]
        out = {'swift': [re.sub(r'\s+', ' ', x) for x in swift], 'ios': ios.get('introducedAt')}
        if ios.get('deprecatedAt'):
            out['deprecated'] = ios['deprecatedAt']
        up = next((r for r in d.get('relationshipsSections', []) if r['type'] == 'inheritsFrom'), None)
        if up:
            out['inherits'] = [d['references'].get(i, {}).get('title') or i.split('/')[-1] for i in up['identifiers']]   # WKWebView: UIView and NSView
        return name, out
    with ThreadPoolExecutor(8) as pool:
        pages = dict(pool.map(one, names))
    listed = lambda page: next(s for s in fetch(page)['primaryContentSections'] if s['kind'] == 'possibleValues')['values']
    values = listed(REASONS)
    names = {'types': sorted(v['name'] for v in listed(COLLECTED)), 'purposes': sorted(v['name'] for v in listed(COLLECTED + 'purposes'))}
    reasons = {v['name']: sorted(set(re.findall(r'"([0-9A-F]{4}\.\d)"', json.dumps(v)))) for v in values}
    with open(DOCS, 'w', encoding='utf-8') as f:
        json.dump({'source': 'https://developer.apple.com/documentation/<page>', 'read': datetime.date.today().isoformat(), 'reasons': reasons, 'collected': names, 'pages': pages}, f, indent=1, ensure_ascii=False, sort_keys=True)
        f.write('\n')
    return '%d pages' % len(pages)


def prepare(out):
    os.makedirs(out, exist_ok=True)
    for path in swift_files():
        # blanked, not removed: the compiler's line and column numbers stay those of the real file
        text = re.sub(r'@objc(\(\w+\))?|@UIApplicationMain', lambda m: ' ' * len(m.group(0)), read(path))
        with open(os.path.join(out, os.path.basename(path)), 'w', encoding='utf-8') as f:
            f.write(text)
    return out


if __name__ == '__main__':
    what = sys.argv[1] if len(sys.argv) > 1 else ''
    run = {'project': project, 'stubs': stubs, 'refresh-docs': refresh, 'prepare': lambda: prepare(sys.argv[2])}.get(what)
    if not run:
        sys.exit(__doc__)
    said = run()
    for p in problems:
        print('  ' + p)
    print('%s: %s%s' % (what, 'FAIL, ' if problems else 'ok, ', said))
    sys.exit(1 if problems else 0)
