import threading
import time
from collections import deque

try:
    import psutil
except ImportError:
    psutil = None


class ServerMonitor:
    def __init__(self, active_clients_func):
        self._active_clients = active_clients_func
        self._lock = threading.Lock()
        self._recent = deque(maxlen=200)
        self._max_ms = 0.0
        self._last_ms = 0.0
        self._total_messages = 0
        self.start_time = time.time()
        self._process = None
        if psutil:
            self._process = psutil.Process()
            psutil.cpu_percent(None)
            self._process.cpu_percent(None)

    def record_response(self, ms):
        with self._lock:
            self._recent.append(ms)
            self._last_ms = ms
            self._max_ms = max(self._max_ms, ms)
            self._total_messages += 1

    def snapshot(self):
        with self._lock:
            avg = sum(self._recent) / len(self._recent) if self._recent else 0.0
            data = {
                "clients": self._active_clients(),
                "avg_ms": avg,
                "last_ms": self._last_ms,
                "max_ms": self._max_ms,
                "messages": self._total_messages,
                "uptime": int(time.time() - self.start_time),
                "cpu": None,
                "ram_percent": None,
                "proc_cpu": None,
                "proc_ram_mb": None,
            }
        if psutil:
            data["cpu"] = psutil.cpu_percent(None)
            data["ram_percent"] = psutil.virtual_memory().percent
            data["proc_cpu"] = self._process.cpu_percent(None)
            data["proc_ram_mb"] = self._process.memory_info().rss / (1024 * 1024)
        return data

    @staticmethod
    def _fmt(value, suffix=""):
        return "N/A" if value is None else f"{value:.1f}{suffix}"

    def summary(self):
        s = self.snapshot()
        return (
            f"Client aktif: {s['clients']} | CPU: {self._fmt(s['cpu'], '%')} | "
            f"RAM: {self._fmt(s['ram_percent'], '%')} | "
            f"Respons rata-rata: {s['avg_ms']:.2f} ms | Pesan: {s['messages']}"
        )

    def report(self):
        s = self.snapshot()
        lines = [
            "=== MONITORING SERVER ===",
            f"Uptime              : {s['uptime']} detik",
            f"Client aktif        : {s['clients']}",
            f"CPU sistem          : {self._fmt(s['cpu'], '%')}",
            f"RAM sistem          : {self._fmt(s['ram_percent'], '%')}",
            f"CPU proses server   : {self._fmt(s['proc_cpu'], '%')}",
            f"RAM proses server   : {self._fmt(s['proc_ram_mb'], ' MB')}",
            f"Total pesan         : {s['messages']}",
            f"Waktu respons pesan : rata-rata {s['avg_ms']:.2f} ms, "
            f"terakhir {s['last_ms']:.2f} ms, maksimum {s['max_ms']:.2f} ms",
        ]
        if psutil is None:
            lines.append("(psutil belum terpasang: pip install psutil)")
        return "\n".join(lines)
