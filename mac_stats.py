#!/usr/bin/env python3
"""Ultra-lightweight read-only telemetry endpoint for the Mac mini dashboard panel."""
import json
import os
import re
import shutil
import socket
import subprocess
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

HOST = "0.0.0.0"
PORT = 8001
_CACHE_TTL = 3.0
_cache = {"t": 0.0, "body": b""}


def command(*args):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=2, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


_CPU_MODEL = command("sysctl", "-n", "machdep.cpu.brand_string").strip() or "Apple Silicon / Intel Mac"
_CPU_COUNT = os.cpu_count() or 1
_HOSTNAME = socket.gethostname()
try:
    _TOTAL_MB = int(command("sysctl", "-n", "hw.memsize").strip()) // (1024 * 1024)
except ValueError:
    _TOTAL_MB = 0

_BOOT_MATCH = re.search(r"sec = (\d+)", command("sysctl", "-n", "kern.boottime"))
_BOOT_SEC = int(_BOOT_MATCH.group(1)) if _BOOT_MATCH else None


def stats():
    rows = command("ps", "-A", "-o", "%cpu=,%mem=,comm=").splitlines()
    processes = []
    cpu_sum = 0.0
    for row in rows:
        fields = row.strip().split(None, 2)
        if len(fields) != 3:
            continue
        try:
            cpu, mem = float(fields[0]), float(fields[1])
        except ValueError:
            continue
        cpu_sum += cpu
        if cpu > 0.0 or mem > 0.1:
            processes.append({"name": fields[2].rsplit("/", 1)[-1][:24], "cpu": f"{cpu:.1f}", "mem": f"{mem:.1f}"})
    processes.sort(key=lambda p: float(p["cpu"]), reverse=True)
    cpu_pct = round(min(100.0, cpu_sum / _CPU_COUNT), 1)

    vm = command("vm_stat")
    page_size_match = re.search(r"page size of (\d+) bytes", vm)
    page_size = int(page_size_match.group(1)) if page_size_match else 4096
    free_pages = 0
    for key in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable"):
        match = re.search(rf"^{re.escape(key)}:\s*(\d+)", vm, re.M)
        if match:
            free_pages += int(match.group(1))
    avail_mb = min(_TOTAL_MB, free_pages * page_size // (1024 * 1024))
    used_mb = max(0, _TOTAL_MB - avail_mb)

    disk = shutil.disk_usage("/")
    disk_total = round(disk.total / (1024 ** 3), 1)
    disk_used = round((disk.total - disk.free) / (1024 ** 3), 1)

    uptime = "unknown"
    if _BOOT_SEC is not None:
        minutes = max(0, (int(time.time()) - _BOOT_SEC) // 60)
        uptime = f"{minutes // 60}h {minutes % 60}m"

    load = os.getloadavg()
    swap_info = command("sysctl", "vm.swapusage")
    swap_match = re.search(r"used = ([\d.]+)M.*total = ([\d.]+)M", swap_info)
    swap_used = round(float(swap_match.group(1))) if swap_match else 0
    swap_total = round(float(swap_match.group(2))) if swap_match else 0

    return {
        "cpu_pct": cpu_pct,
        "ram_pct": round(used_mb / _TOTAL_MB * 100, 1) if _TOTAL_MB else 0,
        "ram_used_mb": used_mb,
        "ram_total_mb": _TOTAL_MB,
        "cpu_model": _CPU_MODEL,
        "cpu_cores": _CPU_COUNT,
        "hostname": _HOSTNAME,
        "uptime": uptime,
        "load": {"l1": round(load[0], 2), "l5": round(load[1], 2), "l15": round(load[2], 2)},
        "swap_used_mb": swap_used,
        "swap_total_mb": swap_total,
        "swap_pct": round(swap_used / swap_total * 100, 1) if swap_total else 0,
        "disk": {"used_gb": disk_used, "total_gb": disk_total, "pct": round(disk_used / disk_total * 100, 1) if disk_total else 0},
        "procs": processes[:10],
    }


def cached_stats_json():
    now = time.monotonic()
    if now - _cache["t"] >= _CACHE_TTL or not _cache["body"]:
        _cache["body"] = json.dumps(stats()).encode()
        _cache["t"] = now
    return _cache["body"]


class ReusableHTTPServer(HTTPServer):
    allow_reuse_address = True


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?", 1)[0] != "/stats.json":
            self.send_error(404)
            return
        body = cached_stats_json()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    try:
        os.nice(15)
    except OSError:
        pass
    ReusableHTTPServer((HOST, PORT), Handler).serve_forever()
