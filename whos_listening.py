#!/usr/bin/env python3
"""Who's Listening: a history of which apps used your microphone, camera or screen."""
import argparse, json, os, re, signal, sqlite3, subprocess, sys, threading, time
from pathlib import Path

KINDS = {'mic': 'Microphone', 'camera': 'Camera', 'screen': 'Screen', 'sound': 'Computer sound'}
BEAT = 30       # seconds between "still running" marks


def db_path():
    return Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local/state') / 'whos-listening/history.db'


def tidy(name):
    name = re.sub(r'^\.(.+)-wrapped$', r'\1', str(name or '').strip())
    return re.sub(r'\.bin$', '', name)


class Graph:
    """Follows PipeWire, the part of Linux that hands sound and video to apps."""
    def __init__(self): self.items = {}

    def update(self, objects):
        for o in objects:
            if o.get('info') is None: self.items.pop(o['id'], None)     # it went away
            elif o['id'] in self.items and self.items[o['id']].get('type') == o.get('type'):
                old = self.items[o['id']]['info']
                self.items[o['id']]['info'] = {**old, **o['info']}
            else: self.items[o['id']] = o

    def props(self, i): return ((self.items.get(i) or {}).get('info') or {}).get('props') or {}

    def app(self, node):
        p = self.props(node)
        try: c = self.props(int(p.get('client.id', -1)))
        except (TypeError, ValueError): c = {}
        name = tidy(c.get('application.process.binary') or p.get('application.process.binary') or c.get('application.name')
                    or p.get('application.name') or p.get('node.name') or 'Unknown app')
        flatpak = c.get('pipewire.access.portal.app_id') or ''
        if name in ('pw-cat', 'pw-record', 'parec', 'arecord', 'ffmpeg'):       # say which program runs these helpers
            boss = parent_name(c.get('application.process.id'))
            if boss: name = f'{name} (started by {boss})'
        return name, flatpak

    def active(self):
        """{(app, kind): details} for everything being recorded right now."""
        out = {}
        for o in self.items.values():
            if not str(o.get('type', '')).endswith(':Link'): continue
            link = o['info']
            if link.get('state') not in ('active', None): continue
            src, dst = link.get('output-node-id'), link.get('input-node-id')
            a, b = self.props(src), self.props(dst)
            to, frm = str(b.get('media.class', '')), str(a.get('media.class', ''))
            if to == 'Stream/Input/Audio':
                # A filter that offers its own microphone is plumbing; its users are listed instead.
                if self.is_filter(dst): continue
                kind = 'sound' if frm.startswith(('Audio/Sink', 'Stream/Output')) else 'mic'
            elif to == 'Stream/Input/Video':
                kind = 'camera' if frm == 'Video/Source' and not self.is_screen(a) else 'screen'
            else: continue
            app, flatpak = self.app(dst)
            out[app, kind] = {'flatpak': flatpak, 'source': str(a.get('node.description') or a.get('node.name') or '')}
        return out

    def is_screen(self, p):
        text = ' '.join(str(p.get(k, '')) for k in ('node.name', 'media.name', 'media.role')).lower()
        return any(w in text for w in ('kwin', 'screencast', 'screen-cast', 'mutter', 'gnome-shell', 'xdpw', 'xdph', 'gamescope', 'screen'))

    def is_filter(self, node):
        p = self.props(node); group = p.get('node.link-group')
        return bool(group) and not p.get('client.id.app') and any(
            i != node and self.props(i).get('node.link-group') == group and str(self.props(i).get('media.class', '')).startswith('Audio/')
            for i in self.items)


def parent_name(pid):
    try:
        ppid = int(Path(f'/proc/{int(pid)}/stat').read_text().rsplit(')', 1)[1].split()[1])
        args = Path(f'/proc/{ppid}/cmdline').read_bytes().decode(errors='replace').split('\0')
        shown = next((a for a in args[1:] if a and not a.startswith('-')), args[0]) if re.search(r'python|node|bash|/sh$', args[0]) else args[0]
        return tidy(Path(shown).name)
    except (OSError, ValueError, TypeError, IndexError): return ''


def camera_users():
    """Apps that open a webcam directly, without PipeWire."""
    out = {}
    if not list(Path('/dev').glob('video[0-9]*')): return out
    for pid in filter(str.isdigit, os.listdir('/proc')):
        try:
            for fd in os.scandir(f'/proc/{pid}/fd'):
                if os.readlink(fd.path).startswith('/dev/video'):
                    name = tidy(Path(f'/proc/{pid}/comm').read_text())
                    if name not in ('pipewire', 'wireplumber'): out[name, 'camera'] = {'flatpak': '', 'source': 'webcam'}
                    break
        except OSError: pass
    return out


class History:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(path, timeout=5); os.chmod(path, 0o600)
        self.db.execute('CREATE TABLE IF NOT EXISTS uses(id INTEGER PRIMARY KEY, app TEXT, kind TEXT, flatpak TEXT, source TEXT, start REAL, seen REAL, ended INTEGER DEFAULT 0)')
        self.db.execute('CREATE TABLE IF NOT EXISTS watching(id INTEGER PRIMARY KEY, start REAL, seen REAL)'); self.db.commit()
        self.open, self.watch_id = {}, None

    def begin(self, now):
        self.db.execute('UPDATE uses SET ended=1 WHERE ended=0')        # left over from a crash: ends when last seen
        self.watch_id = self.db.execute('INSERT INTO watching(start,seen) VALUES(?,?)', (now, now)).lastrowid; self.db.commit()

    def update(self, active, now):
        """Returns the uses that just started."""
        new = []
        for key in self.open.keys() - active.keys():
            self.db.execute('UPDATE uses SET seen=?, ended=1 WHERE id=?', (now, self.open.pop(key)))
        for key in active.keys() - self.open.keys():
            d = active[key]
            first = not self.db.execute('SELECT 1 FROM uses WHERE app=? AND kind=?', key).fetchone()
            self.open[key] = self.db.execute('INSERT INTO uses(app,kind,flatpak,source,start,seen) VALUES(?,?,?,?,?,?)', (*key, d['flatpak'], d['source'], now, now)).lastrowid
            new.append((*key, first))
        self.beat(now); return new

    def beat(self, now):
        self.db.executemany('UPDATE uses SET seen=? WHERE id=?', [(now, i) for i in self.open.values()])
        self.db.execute('UPDATE watching SET seen=? WHERE id=?', (now, self.watch_id)); self.db.commit()

    def close(self, now): self.update({}, now); self.db.close()

    def since(self, t):
        return self.db.execute('SELECT app,kind,flatpak,source,start,seen,ended FROM uses WHERE seen>=? ORDER BY start DESC', (t,)).fetchall()

    def running(self, now):
        row = self.db.execute('SELECT MAX(seen) FROM watching').fetchone()[0]
        return bool(row) and now - row < BEAT * 3


def read_changes(stream, handle):
    """pw-dump prints one JSON list after another; pass each complete one on."""
    buffer = []
    for line in stream:
        buffer.append(line)
        if line.rstrip('\n') == ']':
            try: data = json.loads(''.join(buffer))
            except ValueError: data = None
            buffer = []
            if data is not None: handle(data)


def snapshot():
    g = Graph()
    try: g.update(json.loads(subprocess.run(['pw-dump'], capture_output=True, text=True, timeout=10, check=True).stdout))
    except FileNotFoundError: sys.exit('This needs PipeWire (the pw-dump command).')
    except (subprocess.SubprocessError, ValueError): sys.exit('PipeWire is not answering.')
    return {**camera_users(), **g.active()}


def notify(app, kind):
    try: subprocess.run(['notify-send', '-a', "Who's Listening", f'{app} used your {KINDS[kind].lower()} for the first time'], timeout=5, check=False)
    except (OSError, subprocess.SubprocessError): pass


def watch(quiet=False):
    history, graph, lock, done = History(db_path()), Graph(), threading.RLock(), threading.Event()
    if history.running(time.time()): sys.exit("Who's Listening is already running.")
    history.db.close()
    history.db = sqlite3.connect(db_path(), timeout=5, check_same_thread=False)
    empty = not history.db.execute('SELECT 1 FROM uses').fetchone()
    history.begin(time.time()); cameras = {}
    try: feed = subprocess.Popen(['pw-dump', '--monitor', '--no-colors'], stdout=subprocess.PIPE, text=True)
    except FileNotFoundError: sys.exit('This needs PipeWire (the pw-dump command).')

    def save():
        nonlocal empty
        with lock:
            if done.is_set(): return
            new = history.update({**cameras, **graph.active()}, time.time())
        for app, kind, first in new:
            print(f'{app}: {KINDS[kind]}', flush=True)
            if first and not empty and not quiet and kind != 'sound': notify(app, kind)
        empty = False

    def changed(data):
        with lock: graph.update(data)
        save()

    def tick():
        nonlocal cameras
        n = 0
        while not done.wait(5):
            n += 1; now = camera_users()
            if now != cameras: cameras = now; save()
            if n % (BEAT // 5) == 0:
                with lock:
                    if not done.is_set(): history.beat(time.time())

    threading.Thread(target=tick, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: feed.terminate()); signal.signal(signal.SIGINT, lambda *_: feed.terminate())
    read_changes(feed.stdout, changed)
    with lock: done.set(); history.close(time.time())
    return 0 if feed.wait() in (0, -signal.SIGTERM, -signal.SIGINT) else 1


def length(s):
    s = int(s)
    if s < 60: return f'{s} s'
    return f'{s // 60} min' if s < 3600 else f'{s // 3600} h {s % 3600 // 60} min'


def show_history(days, kind=None):
    now = time.time(); h = History(db_path())
    rows = [r for r in h.since(now - days * 86400) if not kind or r[1] == kind]
    if not h.running(now): print("Not watching right now, so newer uses are missing. Start it with: whos-listening on\n")
    if not rows: print('Nothing recorded in this time.'); return 0
    total = {}
    for app, k, _, _, start, seen, _ in rows:
        t = total.setdefault((app, k), [0, 0]); t[0] += 1; t[1] += seen - max(start, now - days * 86400)
    print(f"Last {days} day{'s' * (days != 1)}\n")
    for (app, k), (n, s) in sorted(total.items(), key=lambda x: (list(KINDS).index(x[0][1]), -x[1][1])):
        print(f"  {KINDS[k]:<15} {app:<38} {length(s):>12}  {n} time{'s' * (n != 1)}")
    print('\nMost recent\n')
    for app, k, _, source, start, seen, ended in rows[:20]:
        end = f'for {length(seen - start)}' if ended else 'still using it'
        print(f"  {time.strftime('%a %d %b %H:%M', time.localtime(start))}  {app} used {KINDS[k].lower()} {end}")
    return 0


UNIT = '''[Unit]
Description=Who's Listening
PartOf=graphical-session.target
After=graphical-session.target pipewire.service

[Service]
ExecStart={python} "{script}" watch
Restart=on-failure
RestartSec=5
Environment="PATH={path}"

[Install]
WantedBy=graphical-session.target
'''


def service(on):
    unit = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'systemd/user/whos-listening.service'
    ctl = lambda *a: subprocess.run(['systemctl', '--user', *a], check=False).returncode
    if on:
        unit.parent.mkdir(parents=True, exist_ok=True)
        python = '/run/current-system/sw/bin/python3' if Path('/run/current-system/sw/bin/python3').exists() else sys.executable
        unit.write_text(UNIT.format(python=python, script=Path(__file__).resolve(), path=os.environ.get('PATH', '/usr/bin:/bin')))
        ctl('daemon-reload'); code = ctl('enable', '--now', unit.name)
        print('Watching, now and every time you log in.' if code == 0 else 'Could not start it.'); return code
    ctl('disable', '--now', unit.name); unit.unlink(missing_ok=True); ctl('daemon-reload')
    print('Stopped. Your history is kept in ' + str(db_path())); return 0


def main(argv=None):
    p = argparse.ArgumentParser(prog='whos-listening', description=__doc__)
    s = p.add_subparsers(dest='cmd')
    s.add_parser('now', help='what is being used right now (the default)')
    h = s.add_parser('history', help='what was used before'); h.add_argument('--days', type=int, default=7); h.add_argument('--only', choices=KINDS)
    s.add_parser('on', help='keep a history, starting now and at every login'); s.add_parser('off', help='stop keeping a history')
    w = s.add_parser('watch', help='keep a history in this terminal'); w.add_argument('--quiet', action='store_true', help='no notifications')
    a = p.parse_args(argv)
    if a.cmd == 'history': return show_history(max(1, a.days), a.only)
    if a.cmd == 'watch': return watch(a.quiet)
    if a.cmd in ('on', 'off'): return service(a.cmd == 'on')
    active = snapshot()
    if not active: print('Nothing is using your microphone, camera or screen.')
    for (app, kind), d in sorted(active.items(), key=lambda x: (list(KINDS).index(x[0][1]), x[0][0])):
        print(f"{KINDS[kind]:<15} {app}" + (f"  (from {d['source']})" if d['source'] else ''))
    return 0


if __name__ == '__main__': sys.exit(main())
