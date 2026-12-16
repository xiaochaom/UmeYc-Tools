"""User-session Steam UI watchdog. All samples and heartbeats use boot time."""
import json
import os
from pathlib import Path
import signal
import tempfile
import time


HZ = os.sysconf('SC_CLK_TCK')
DEFAULT = dict(enabled=False, seconds=10, threshold=90, cooldown=5)


def valid_config(cfg):
    limits = {'seconds': (5, 30), 'threshold': (70, 100), 'cooldown': (1, 15)}
    return (cfg.keys() == DEFAULT.keys()
            and type(cfg['enabled']) is bool
            and all(type(cfg[k]) is int and low <= cfg[k] <= high
                    for k, (low, high) in limits.items()))


def clock():
    if hasattr(time, 'CLOCK_BOOTTIME'):
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    return time.monotonic()


def read_json(path, default):
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, type(default)) else default
    except (OSError, ValueError):
        return default


def save(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', delete=False) as f:
        try:
            json.dump(data, f)
            f.close()
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def renderer(pid):
    """Steam's Chromium children may retain their parent's zygote argv."""
    p = Path('/proc') / str(pid)
    try:
        if (p / 'comm').read_text().strip() != 'steamwebhelper' or p.stat().st_uid != os.getuid():
            return False
        if (p / 'exe').resolve(strict=True).name != 'steamwebhelper':
            return False
        args = (p / 'cmdline').read_bytes().split(b'\0')
        if not {b'--type=renderer', b'--type=zygote'}.intersection(args):
            return False
        names = set()
        for thread in (p / 'task').iterdir():
            try:
                names.add((thread / 'comm').read_text().strip())
            except FileNotFoundError:
                continue
        return {'Chrome_ChildIOT', 'Compositor'} <= names and 'VizCompositorTh' not in names
    except (OSError, UnicodeError):
        return False


def candidates():
    return [int(p.name) for p in Path('/proc').iterdir() if p.name.isdecimal() and renderer(p.name)]


def sample(pid):
    try:
        # Read the main thread, not the aggregate load of all CEF workers.
        fields = Path(f'/proc/{pid}/task/{pid}/stat').read_text().rsplit(') ', 1)[1].split()
        return (pid, int(fields[19])), (int(fields[11]) + int(fields[12])) / HZ
    except (OSError, IndexError, ValueError):
        return None


class Detector:
    def __init__(self, now):
        self.previous = {}
        self.until = now + 60
        self.last = now
        self.seen = False
        self.start = None
        self.reported = False

    def update(self, now, readings, pulse, cfg):
        elapsed = now - self.last
        old, self.previous = self.previous, readings
        self.last = now
        if elapsed > 6 or elapsed <= 0 or readings.keys() != old.keys():
            self.until = max(self.until, now + 30)
            self.seen = False
        if 0 <= now - pulse <= 3:
            self.seen = True
        reason = None
        if not readings:
            reason = '等待 Steam 界面'
        elif len(readings) != 1:
            reason = '多个渲染进程，暂停判定'
        elif now < self.until:
            reason = '启动或唤醒保护中'
        elif not self.seen or now - pulse > cfg['seconds'] + 15:
            self.seen = False
            reason = '等待界面心跳'
        elif now - pulse < 3:
            reason = '监测中'
        else:
            target, ticks = next(iter(readings.items()))
            if (ticks - old[target]) * 100 < cfg['threshold'] * elapsed:
                reason = '等待界面响应'
        if reason:
            self.start = None
            self.reported = False
            return reason, None
        if self.start is None:
            self.start = max(now - elapsed, pulse)
        if now - self.start < cfg['seconds'] or now - pulse < cfg['seconds']:
            return '正在确认异常', None
        if self.reported:
            return '已记录异常', None
        self.reported = True
        return '已记录异常', target


def eligible(events, now, minutes):
    attempts = [e['time'] for e in events if e.get('attempt') and now - e['time'] < 1800]
    return len(attempts) < 3 and all(now - t >= minutes * 60 for t in attempts)


def backend_alive(runtime):
    owner = read_json(runtime / 'backend', {})
    pid = owner.get('pid')
    return type(pid) is int and Path(f'/proc/{pid}').exists()


def recover(target, verify):
    pid = target[0]
    if not hasattr(os, 'pidfd_open') or not hasattr(signal, 'pidfd_send_signal'):
        return False
    try:
        fd = os.pidfd_open(pid)
        try:
            current = sample(pid)
            if not current or current[0] != target or candidates() != [pid] or not verify():
                return False
            signal.pidfd_send_signal(fd, signal.SIGKILL)
            return True
        finally:
            os.close(fd)
    except OSError:
        return False


def run():
    runtime = Path(f'/run/user/{os.getuid()}/umeyc-guard')
    directory = Path.home() / '.config/UmeYc-Tools'
    settings = directory / 'guard.json'
    history = directory / 'guard-events.json'
    paused = directory / 'guard-paused'
    beat = runtime / 'heartbeat'
    detector = Detector(clock())
    pids = []
    refresh = 0
    pending = None
    events = read_json(history, [])
    while True:
        cfg = read_json(settings, {})
        if not valid_config(cfg) or not cfg['enabled']:
            return
        now = clock()
        if now >= refresh:
            pids = candidates()
            refresh = now + 15
        readings = dict(value for pid in pids if (value := sample(pid)))
        if len(readings) != len(pids):
            refresh = 0
        heartbeat = read_json(beat, {})
        pulse = heartbeat.get('time', -1000) if heartbeat.get('visible') else -1000
        state, target = detector.update(now, readings, pulse, cfg)
        if pending:
            old, when = pending
            if old not in readings and readings and pulse > when:
                events[-1]['result'] = '界面已恢复响应'
                pending = None
            elif now - when >= 60:
                save(paused, True)
                events[-1]['result'] = '恢复未确认，已暂停自动恢复'
                pending = None
            if pending is None:
                save(history, events)
            else:
                state = '等待界面重新加载'
        if target and not pending:
            stamp = int(time.time())
            event = {'time': stamp, 'result': '检测到持续高占用和心跳中断'}
            if not paused.exists() and eligible(events, stamp, cfg['cooldown']):
                def verify():
                    return (read_json(settings, {}) == cfg and read_json(beat, {}) == heartbeat
                            and clock() - now < 2 and backend_alive(runtime) and not paused.exists())
                if recover(target, verify):
                    event.update(attempt=True, result='已请求重新加载界面')
                    pending = (target, now)
                    refresh = 0
                else:
                    event['result'] = '复核未通过，跳过恢复'
            events = [e for e in events if stamp - e['time'] < 1800 or e in events[-9:]] + [event]
            save(history, events)
        save(runtime / 'status', dict(state=state, count=len(readings), time=now))
        time.sleep(1 if detector.start is not None or pending else 3)


if __name__ == '__main__':
    run()
