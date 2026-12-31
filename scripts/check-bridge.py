#!/usr/bin/env python3
"""The names the page and the native code share: plugins, methods, events, and the keys of what goes over.

A misspelt one compiles on both sides and passes every other test: the page is tested with pretend plugins (smoke.js,
smoke-iphone.js), the native code without the page. This compares the real sources with the table below, which has to name every
plugin method there is.   check-bridge.py [android|ios]
"""
import glob, os, re, sys

ROOT = os.environ.get('ROOT') or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# plugin.method or event | native functions that read and answer it | keys the page sends | keys the page reads
TABLE = {
    'android': ('android/app/src/main/java/com/alienmajik/unidentified/*.kt', '''
CellCapture.start | doStart started | intervalMs alerts buffer hidden | running restricted notifications
CellCapture.stop | stop | |
CellCapture.status | status alarm | | running why notifications alert title body t
CellCapture.forget | forget | all |
CellCapture.notify | post | id title body public |
CellCapture.vibrate | vibrate | ms |
CellCapture.openAirplaneSettings | openAirplaneSettings | |
CellCapture.open2GSettings | open2GSettings | |
CellCapture.openLocationSettings | openLocationSettings | |
CellCapture.openAppSettings | openAppSettings | |
CellCapture.releaseFile | releaseFile | path |
CellCapture.downloadTowers | downloadTowers | mcc token | path name size
CellCapture:reading | lte nr gsm wcdma plmn of oneSim publish service | | t tech mcc mnc lac cid pci arfcn bw rssi lat lon acc speed neighbors battery wifiBssid wifiSsid rebooted reject
CellCapture:state | stateSink | | running why
CellCapture:fileOpened | emitFile | | name path size
code | afterPerm LOCATION_OFF NO_CELL | | LOCATION_OFF NO_CELL LOCATION_BLOCKED LOCATION_DENIED'''),
    'ios': ('ios/App/App/*.swift', '''
LocationTrack.start | statusDict | | authorization points
LocationTrack.stop | statusDict | | authorization points
LocationTrack.status | statusDict | | enabled
LocationTrack.getTrack | getTrack locationManager | since | points t lat lon acc
LocationTrack.clear | clear | |
LocalAlert.notify | notify | title body tag |
LocalAlert.vibrate | vibrate | |
LocalAlert.schedule | schedule | tag title body inSeconds | scheduled
LocalAlert.cancel | cancel | tag |
LocalAlert.pending | pending | | tags
CaptureAssist.releaseFile | releaseFile | id |
CaptureAssist.releasePicked | releasePicked | |
CaptureAssist.downloadTowers | downloadTowers | mcc token | id name path size
CaptureAssist.forget | forget | all |
CaptureAssist:screenshot | load | |
RadioWatch.start | start status | hidden | alerts enabled sims rat
RadioWatch.stop | status | | enabled sims rat
RadioWatch.status | status | | enabled sims rat
RadioWatch.getLog | getLog refresh | since | entries t from to after
RadioWatch.clearLog | clearLog | |
RadioWatch:change | load | |
:unidentified:file | handOver | | id name path size error'''),
}
UNUSED = {'LocalAlert.pending'}      # native methods the page does not call
problems = []


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def body(code, name):
    """Every member called `name`: its first line and what is indented further below it."""
    return '\n'.join(m.group(0) for m in re.finditer(r'^[ ]*(?:.*\s)?(?:fun|func|val) (?:\w+\.)?%s\b.*(?:\n(?:[ ]{5,}.*|[ ]*$))*' % re.escape(name), code, re.M))


def check(platform, page):
    files, table = TABLE[platform]
    code = '\n'.join(read(f) for f in sorted(glob.glob(os.path.join(ROOT, files))))
    code = re.sub(r'(?m)(?<!:)//.*|^\s*(?:/\*\*|\*).*', '', code)      # comments name them too
    rows = [[c.strip() for c in line.split('|')] for line in table.strip().split('\n')]
    for name, functions, sent, answered in rows:
        text = ''
        for f in functions.split():
            found = body(code, f)
            if not found:
                problems.append('%s: no native member %s any more (update the table in check-bridge.py)' % (name, f))
            text += found
        for key in (sent + ' ' + answered).split():
            if '"%s"' % key not in text:
                problems.append('%s: the page %s "%s", which is not in %s' % (name, 'sends' if key in sent.split() else 'expects', key, functions.replace(' ', ', ')))
            if name not in UNUSED and not re.search(r'\b%s\b' % key, page):
                problems.append('%s: the page has no "%s"' % (name, key))
        event = re.match(r'(\w*):(.+)', name)
        if event and not re.search(r'''(?:emit|notifyListeners|CustomEvent)\(["']%s["']''' % event.group(2), code):
            problems.append('%s: the native code sends no such event' % name)
        if event and not re.search(r"addListener\('%s'|addEventListener\('%s'" % (event.group(2), event.group(2)), page):
            problems.append('%s: the page does not listen for it' % name)
        method = re.match(r'\w+\.(\w+)', name)
        if method and name not in UNUSED and not re.search(r"\.%s\(|'%s'" % (method.group(1), method.group(1)), page):
            problems.append('%s: the page does not call it' % name)
    # what each plugin really offers
    offered = set()
    for part in re.split(r'(?=@CapacitorPlugin\(|\bclass \w+: CAPPlugin\b)', code)[1:]:
        plugin = re.search(r'(?:name = |jsName = )"(\w+)"', part).group(1)
        offered |= {plugin + '.' + m for m in re.findall(r'@PluginMethod\s+fun (\w+)|CAPPluginMethod\(name: "(\w+)"', part) for m in m if m}
        if not re.search(r"'%s'|Plugins\.%s\b" % (plugin, plugin), page):
            problems.append('%s: the page knows no plugin of this name' % plugin)
    listed = {name for name, *_ in rows if re.match(r'\w+\.', name)}
    for m in sorted(listed ^ offered):
        problems.append('%s: %s' % (m, 'the native code does not offer it' if m in listed else 'not in the table of check-bridge.py'))
    return len(rows)


if __name__ == '__main__':
    which = sys.argv[1:] or sorted(TABLE)
    if set(which) - set(TABLE):
        sys.exit(__doc__)
    page = '\n'.join(line[:20000] for line in read(os.path.join(ROOT, 'www/index.html')).split('\n'))      # without the WebAssembly line
    n = sum(check(p, page) for p in which)
    for p in problems:
        print('  ' + p)
    print('bridge: %s, %d methods and events (%s)' % ('FAIL' if problems else 'ok', n, ', '.join(which)))
    sys.exit(1 if problems else 0)
