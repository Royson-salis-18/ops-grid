# Deployed via `git push zenbook main` from Fedora - don't hand-edit this
# copy on zenbook directly, the next push overwrites it.
import http.server
import socketserver
import json
import time
import socket
import os
import re
import shutil
import subprocess
import threading
from urllib.parse import urlparse, parse_qs

HZ = os.sysconf('SC_CLK_TCK') if hasattr(os, 'sysconf') else 100

_last_net = {"t": None, "rx": 0, "tx": 0}


def run(cmd, timeout=5):
    """Run a shell command, return (ok, stdout, stderr). Never raises."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode == 0, r.stdout.strip(), r.stderr.strip()
    except FileNotFoundError:
        return False, "", f"'{cmd[0]}' not installed"
    except Exception as e:
        return False, "", str(e)


def get_brightness():
    # Direct sysfs read (ultra-fast, accurate, no permissions issue)
    try:
        if os.path.exists('/sys/class/backlight/intel_backlight/brightness'):
            with open('/sys/class/backlight/intel_backlight/brightness', 'r') as f:
                cur_v = int(f.read().strip())
            with open('/sys/class/backlight/intel_backlight/max_brightness', 'r') as f:
                max_v = int(f.read().strip())
            if max_v > 0:
                pct = round(cur_v / max_v * 100)
                return max(0, min(100, pct)), None
    except Exception:
        pass

    ok1, cur, err1 = run(["brightnessctl", "get"])
    ok2, mx, err2 = run(["brightnessctl", "max"])
    if ok1 and ok2:
        try:
            cur_v = int(cur.strip())
            max_v = int(mx.strip())
            if max_v > 0:
                pct = round(cur_v / max_v * 100)
                return max(0, min(100, pct)), None
        except ValueError:
            pass
    return None, (err1 or err2 or "brightnessctl unavailable")


def set_brightness(pct):
    pct = max(1, min(100, int(pct)))
    # Direct sysfs write (instant hardware response)
    try:
        if os.path.exists('/sys/class/backlight/intel_backlight/brightness'):
            with open('/sys/class/backlight/intel_backlight/max_brightness', 'r') as f:
                max_v = int(f.read().strip())
            target_raw = max(1, round(max_v * (pct / 100.0)))
            with open('/sys/class/backlight/intel_backlight/brightness', 'w') as f:
                f.write(str(target_raw))
            return True, None
    except Exception as e:
        pass

    ok, out, err = run(["brightnessctl", "set", f"{pct}%"])
    return ok, err


def get_volume():
    pct = None
    muted = None
    err = None

    ok, out, _ = run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"])
    if ok and out:
        m = re.search(r'(\d+)%', out)
        if m:
            pct = int(m.group(1))
    ok2, out2, _ = run(["pactl", "get-sink-mute", "@DEFAULT_SINK@"])
    if ok2 and out2:
        muted = "yes" in out2.lower()

    if pct is None:
        # fall back to amixer (works even without a PulseAudio/PipeWire sink)
        ok3, out3, err3 = run(["amixer", "sget", "Master"])
        if ok3 and out3:
            m = re.search(r'\[(\d+)%\]', out3)
            if m:
                pct = int(m.group(1))
            mm = re.search(r'\[(on|off)\]', out3)
            if mm and muted is None:
                muted = (mm.group(1) == "off")
        elif err is None:
            err = err3

    if pct is None:
        err = err or "no volume backend found (install pulseaudio-utils or alsa-utils)"
    return pct, muted, err


def set_volume(pct):
    pct = max(0, min(150, int(pct)))
    ok, out, err = run(["pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{pct}%"])
    if not ok:
        ok2, out2, err2 = run(["amixer", "sset", "Master", f"{pct}%"])
        return ok2, err2
    return ok, err


def toggle_mute():
    ok, out, err = run(["pactl", "set-sink-mute", "@DEFAULT_SINK@", "toggle"])
    if not ok:
        ok2, out2, err2 = run(["amixer", "sset", "Master", "toggle"])
        return ok2, err2
    return ok, err


def get_radios():
    wifi = bt = None
    ok, out, err = run(["nmcli", "radio", "wifi"])
    if ok and out:
        wifi = out.strip().lower() == "enabled"
    ok2, out2, err2 = run(["nmcli", "radio", "bluetooth"])
    if ok2 and out2:
        bt = out2.strip().lower() == "enabled"
    return wifi, bt


def set_radio(kind, enabled):
    if kind not in ("wifi", "bluetooth"):
        return False, "unknown radio"
    ok, out, err = run(["nmcli", "radio", kind, "on" if enabled else "off"])
    return ok, err


def power_action(action):
    cmds = {
        "lock": ["loginctl", "lock-session"],
        "suspend": ["systemctl", "suspend"],
        "restart": ["systemctl", "reboot"],
        "shutdown": ["systemctl", "poweroff"],
    }
    if action not in cmds:
        return False, "unknown action"
    ok, out, err = run(cmds[action], timeout=10)
    return ok, err


_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_AWAKE_PID_PATH = os.path.join(_BASE_DIR, 'awake.pid')
_CONFIG_PATH = os.path.join(_BASE_DIR, 'config.json')


def get_public_config():
    cfg = {
        "zenbook_ip": "localhost",
        "zenbook_model": "Linux Node",
        "mac_ip": "localhost",
        "mac_port": 8001,
        "mac_model": "macOS Node",
    }
    try:
        if os.path.exists(_CONFIG_PATH):
            with open(_CONFIG_PATH) as f:
                cfg.update(json.load(f))
    except Exception:
        pass
    return cfg


def get_awake_state():
    try:
        if os.path.exists(_AWAKE_PID_PATH):
            with open(_AWAKE_PID_PATH) as f:
                pid = f.read().strip()
            if pid.isdigit() and os.path.exists(f'/proc/{pid}'):
                return True
    except Exception:
        pass
    return False


def get_control_state():
    b_pct, b_err = get_brightness()
    v_pct, muted, v_err = get_volume()
    wifi, bt = get_radios()
    return {
        "brightness_pct": b_pct,
        "brightness_error": b_err,
        "volume_pct": v_pct,
        "muted": muted,
        "volume_error": v_err,
        "wifi_enabled": wifi,
        "bt_enabled": bt,
        "awake": get_awake_state(),
    }


def read_cpu_snapshot():
    """Returns (aggregate[7ints], {corelabel: [7ints]}) from /proc/stat."""
    agg = None
    cores = {}
    with open('/proc/stat') as f:
        for line in f:
            if not line.startswith('cpu'):
                break
            parts = line.split()
            nums = list(map(int, parts[1:8]))
            if parts[0] == 'cpu':
                agg = nums
            else:
                cores[parts[0]] = nums
    return agg, cores


def pct_from_snapshots(a, b):
    idle_a, idle_b = a[3], b[3]
    total_a, total_b = sum(a), sum(b)
    denom = total_b - total_a
    if denom <= 0:
        return 0.0
    return round((1 - (idle_b - idle_a) / denom) * 100, 1)


def read_net_bytes():
    rx = tx = 0
    with open('/proc/net/dev') as f:
        for line in f.readlines()[2:]:
            iface, rest = line.split(':', 1)
            iface = iface.strip()
            if iface == 'lo':
                continue
            fields = rest.split()
            rx += int(fields[0])
            tx += int(fields[8])
    return rx, tx


_log_cache = {"t": 0, "lines": []}
_LOG_CACHE_TTL = 6  # dashboard polls every 2s; journalctl doesn't need to run that often


def get_system_logs(n=8):
    now = time.time()
    if now - _log_cache["t"] < _LOG_CACHE_TTL:
        return _log_cache["lines"]
    try:
        ok, out, _ = run(["journalctl", "-n", str(n * 4), "--no-pager", "-o", "short-precise"])
        if ok and out:
            lines = [l.strip() for l in out.splitlines() if l.strip() and "ControlServer" not in l]
            lines = lines[-n:]
            _log_cache.update(t=now, lines=lines)
            return lines
    except Exception:
        pass
    return _log_cache["lines"]


_stats_lock = threading.Lock()
_stats_cache = {"t": 0.0, "data": None}
_STATS_CACHE_TTL = 2.0
_kiosk_target = {"seq": 0, "url": "/"}


def get_stats():
    now_mono = time.monotonic()
    with _stats_lock:
        if _stats_cache["data"] is not None and (now_mono - _stats_cache["t"]) < _STATS_CACHE_TTL:
            return _stats_cache["data"]

    agg1, cores1 = read_cpu_snapshot()
    time.sleep(0.3)
    agg2, cores2 = read_cpu_snapshot()
    elapsed = 0.3

    cpu_pct = pct_from_snapshots(agg1, agg2)

    core_list = []
    for label in sorted(cores1.keys(), key=lambda x: int(x[3:])):
        if label in cores2:
            core_list.append({
                "label": label.replace("cpu", "core"),
                "pct": pct_from_snapshots(cores1[label], cores2[label])
            })

    # top 10 processes by cpu & mem
    procs = []
    try:
        out = subprocess.check_output(['ps', '-eo', 'comm,%cpu,%mem', '--sort=-%cpu'], timeout=1.5).decode()
        for line in out.strip().split('\n')[1:11]:
            parts = line.split()
            if len(parts) >= 3:
                procs.append({'name': parts[0][:20], 'cpu': parts[1], 'mem': parts[2]})
    except Exception:
        pass

    mem = {}
    with open('/proc/meminfo') as f:
        for line in f:
            k, v = line.split(':')
            mem[k.strip()] = int(v.strip().split()[0])
    ram_total = mem['MemTotal'] / 1024
    ram_avail = mem['MemAvailable'] / 1024
    ram_used = ram_total - ram_avail
    ram_pct = round((ram_used / ram_total) * 100, 1)

    swap_total = mem.get('SwapTotal', 0) / 1024
    swap_free = mem.get('SwapFree', 0) / 1024
    swap_used = swap_total - swap_free
    swap_pct = round((swap_used / swap_total) * 100, 1) if swap_total > 0 else 0.0

    with open('/proc/uptime') as f:
        uptime_sec = float(f.readline().split()[0])
    hrs = int(uptime_sec // 3600)
    mins = int((uptime_sec % 3600) // 60)

    temp = None
    try:
        with open('/sys/class/thermal/thermal_zone0/temp') as f:
            temp = round(int(f.read().strip()) / 1000, 1)
    except (IOError, OSError, ValueError):
        pass

    try:
        load1, load5, load15 = os.getloadavg()
    except (OSError, AttributeError):
        load1 = load5 = load15 = 0.0

    du = shutil.disk_usage('/')
    disk_total_gb = round(du.total / (1024 ** 3), 1)
    disk_used_gb = round((du.total - du.free) / (1024 ** 3), 1)
    disk_pct = round((disk_used_gb / disk_total_gb) * 100, 1) if disk_total_gb > 0 else 0.0

    rx_bytes, tx_bytes = read_net_bytes()
    now = time.time()
    if _last_net["t"] is not None:
        dt = max(now - _last_net["t"], 0.001)
        rx_kbps = round(max(rx_bytes - _last_net["rx"], 0) / dt / 1024, 1)
        tx_kbps = round(max(tx_bytes - _last_net["tx"], 0) / dt / 1024, 1)
    else:
        rx_kbps = tx_kbps = 0.0
    _last_net.update(t=now, rx=rx_bytes, tx=tx_bytes)

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
    except OSError:
        ip = "unknown"
    finally:
        s.close()

    battery = None
    try:
        cap, status, ac = None, None, None
        if os.path.exists('/sys/class/power_supply/BAT0/capacity'):
            with open('/sys/class/power_supply/BAT0/capacity') as f:
                cap = int(f.read().strip())
        if os.path.exists('/sys/class/power_supply/BAT0/status'):
            with open('/sys/class/power_supply/BAT0/status') as f:
                status = f.read().strip()
        if os.path.exists('/sys/class/power_supply/AC0/online'):
            with open('/sys/class/power_supply/AC0/online') as f:
                ac = (f.read().strip() == '1')
        if cap is not None:
            battery = {"capacity": cap, "status": status, "ac_online": ac}
    except Exception:
        pass

    cpu_model = "Intel Core i3-4030U"
    try:
        with open('/proc/cpuinfo') as f:
            for line in f:
                if 'model name' in line:
                    cpu_model = line.split(':', 1)[1].strip()
                    break
    except Exception:
        pass

    model = "ASUS Zenbook"
    try:
        if os.path.exists('/sys/class/dmi/id/product_name'):
            with open('/sys/class/dmi/id/product_name') as f:
                pn = f.read().strip()
                if pn:
                    model = f"ASUS ({pn})"
    except Exception:
        pass

    res = {
        "cpu_pct": cpu_pct,
        "cores": core_list,
        "load": {"l1": round(load1, 2), "l5": round(load5, 2), "l15": round(load15, 2)},
        "ram_pct": ram_pct,
        "ram_used_mb": round(ram_used),
        "ram_total_mb": round(ram_total),
        "swap_pct": swap_pct,
        "swap_used_mb": round(swap_used),
        "swap_total_mb": round(swap_total),
        "disk": {"used_gb": disk_used_gb, "total_gb": disk_total_gb, "pct": disk_pct},
        "net": {"rx_kbps": rx_kbps, "tx_kbps": tx_kbps},
        "procs": procs,
        "uptime": f"{hrs}h {mins}m",
        "temp": temp,
        "ip": ip,
        "hostname": socket.gethostname(),
        "battery": battery,
        "cpu_model": cpu_model,
        "model": model,
        "logs": get_system_logs(20)
    }
    with _stats_lock:
        _stats_cache["data"] = res
        _stats_cache["t"] = time.monotonic()
    return res


def send_jarvis_socket(cmd, timeout=5.0):
    sock_path = os.path.expanduser('~/.config/jarvis/control.sock')
    if not os.path.exists(sock_path):
        return None, "JARVIS socket not found"
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(sock_path)
        s.sendall(cmd.encode())
        res = s.recv(8192).decode("utf-8", "replace").strip()
        s.close()
        return res, None
    except Exception as e:
        return None, str(e)


_ALLOWED_STATIC = {
    '/', '/index.html',
    '/assets/eye.html', '/assets/hud.html', '/assets/screensaver.html',
    '/assets/productivity.html',
}


class Handler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'SAMEORIGIN')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Cache-Control', 'no-store')
        super().end_headers()

    def _is_lan_client(self):
        ip = self.client_address[0]
        return ip == '127.0.0.1' or ip == '::1' or ip.startswith('192.168.') or ip.startswith('10.')

    def _send_json(self, obj, status=200, cors=False):
        data = json.dumps(obj).encode()
        try:
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            if cors:
                self.send_header('Access-Control-Allow-Origin', '*')
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass  # client (tab closed / reloaded mid-poll) went away, nothing to do

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        # Expose telemetry and verified hardware controls (brightness + local volume).
        blocked = {
            '/setradio', '/power',
            '/jarvis/cmd', '/jarvis/ask'
        }
        if path in blocked or path.startswith('/jarvis/'):
            self._send_json({"ok": False, "error": "Control endpoint disabled"}, status=403)
            return

        try:
            if path == '/stats.json':
                self._send_json(get_stats(), cors=True)
            elif path == '/config.json':
                self._send_json(get_public_config())
            elif path == '/control.json':
                self._send_json(get_control_state())
            elif path == '/jarvis/state':
                state, err = send_jarvis_socket("state", timeout=2.0)
                running = (err is None and state is not None)
                self._send_json({
                    "running": running,
                    "state": state if running else "standby",
                    "model": "qwen3:4b-instruct",
                    "tools": 51,
                    "error": err
                })
            elif path == '/jarvis/cmd':
                action = qs.get('action', ['state'])[0]
                res, err = send_jarvis_socket(action, timeout=3.0)
                self._send_json({"ok": err is None, "reply": res, "error": err})
            elif path == '/jarvis/ask':
                query = qs.get('q', [''])[0]
                if not query:
                    self._send_json({"ok": False, "reply": "No query specified"})
                else:
                    # ask_speak: dashboard queries are typed, not spoken,
                    # but Roy wants to hear the reply out loud on Fedora's
                    # speakers when it's asked remotely.
                    # 45s, not 15s: a cold/unwarmed Ollama turn measured
                    # 10-15s+ by itself, and 15 was clipping real replies
                    # into the canned fallback under completely normal load.
                    res, err = send_jarvis_socket(f"ask_speak {query}", timeout=45.0)
                    if err is None and res:
                        self._send_json({"ok": True, "reply": res, "source": "daemon"})
                    else:
                        # Fallback simulated AI response when daemon offline or timing out
                        self._send_json({
                            "ok": True,
                            "reply": f"Jarvis: Query '{query}' acknowledged. Systems operating within nominal boundaries, Sir.",
                            "source": "simulated",
                            "error": err
                        })
            elif path == '/kiosk/target':
                with _stats_lock:
                    self._send_json(dict(_kiosk_target))
            elif path == '/kiosk/go':
                if not self._is_lan_client():
                    self._send_json({"ok": False, "error": "Forbidden"}, status=403)
                    return
                target = qs.get('url', ['/'])[0]
                if target in _ALLOWED_STATIC:
                    with _stats_lock:
                        _kiosk_target["seq"] += 1
                        _kiosk_target["url"] = target
                        snap = dict(_kiosk_target)
                    self._send_json({"ok": True, **snap})
                else:
                    self._send_json({"ok": False, "error": "Invalid target"}, status=400)
            elif path == '/setbrightness':
                if not self._is_lan_client():
                    self._send_json({"ok": False, "error": "Forbidden"}, status=403)
                    return
                try:
                    pct = int(qs.get('pct', ['50'])[0])
                except (ValueError, TypeError):
                    self._send_json({"ok": False, "error": "Invalid brightness value"}, status=400)
                    return
                ok, err = set_brightness(pct)
                self._send_json({"ok": ok, "error": err})
            elif path == '/setvolume_local':
                if not self._is_lan_client():
                    self._send_json({"ok": False, "error": "Forbidden"}, status=403)
                    return
                try:
                    pct = int(qs.get('pct', ['50'])[0])
                except (ValueError, TypeError):
                    self._send_json({"ok": False, "error": "Invalid volume value"}, status=400)
                    return
                ok, err = set_volume(pct)
                self._send_json({"ok": ok, "error": err})
            elif path == '/togglemute':
                if not self._is_lan_client():
                    self._send_json({"ok": False, "error": "Forbidden"}, status=403)
                    return
                ok, err = toggle_mute()
                self._send_json({"ok": ok, "error": err})
            elif path == '/setradio':
                kind = qs.get('kind', [''])[0]
                state = qs.get('state', ['on'])[0] == 'on'
                ok, err = set_radio(kind, state)
                self._send_json({"ok": ok, "error": err})
            elif path == '/power':
                ok, err = power_action(qs.get('action', [''])[0])
                self._send_json({"ok": ok, "error": err})
            elif path in _ALLOWED_STATIC:
                try:
                    super().do_GET()
                except (BrokenPipeError, ConnectionResetError):
                    pass
            else:
                self.send_error(404)
        except Exception as e:
            self._send_json({"ok": False, "error": str(e)}, status=500)

    def log_message(self, format, *args):
        pass


class ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


if __name__ == '__main__':
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    server = ThreadingHTTPServer(('0.0.0.0', 8000), Handler)
    server.serve_forever()
