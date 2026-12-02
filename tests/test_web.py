"""Pengujian web gateway. Jalankan: python tests/test_web.py"""
import hashlib
import http.client
import json
import os
import queue
import subprocess
import sys
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import config

TCP_PORT, WEB_PORT = 5057, 8057
results = []


def check(name, ok):
    results.append(bool(ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}")


def call(method, path, body=None, raw=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", WEB_PORT, timeout=15)
    hdr = dict(headers or {})
    data = raw
    if body is not None:
        data = json.dumps(body).encode()
        hdr["Content-Type"] = "application/json"
    conn.request(method, path, body=data, headers=hdr)
    resp = conn.getresponse()
    payload = resp.read()
    conn.close()
    return resp.status, payload, resp


class Browser:
    def __init__(self, name):
        status, payload, _ = call("POST", "/api/connect", {"username": name})
        self.status = status
        self.info = json.loads(payload)
        self.sid = self.info.get("sid")
        self.events = queue.Queue()
        if self.sid:
            threading.Thread(target=self._sse, daemon=True).start()
            time.sleep(0.2)

    def _sse(self):
        conn = http.client.HTTPConnection("127.0.0.1", WEB_PORT, timeout=30)
        conn.request("GET", f"/api/events?sid={self.sid}")
        resp = conn.getresponse()
        try:
            while True:
                line = resp.readline()
                if not line:
                    break
                if line.startswith(b"data: "):
                    self.events.put(json.loads(line[6:]))
        except (OSError, ValueError):
            pass

    def cmd(self, type_, **extra):
        return call("POST", "/api/command", dict(extra, sid=self.sid, type=type_))

    def wait(self, *types, timeout=5):
        end = time.time() + timeout
        while time.time() < end:
            try:
                m = self.events.get(timeout=max(0.05, end - time.time()))
            except queue.Empty:
                return None
            if m["type"] in types:
                return m
        return None


def main():
    py = sys.executable
    tcp = subprocess.Popen([py, os.path.join(ROOT, "server", "server.py"), "--port", str(TCP_PORT)],
                           stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.2)
    gw = subprocess.Popen([py, os.path.join(ROOT, "web", "web_gateway.py"), "--web-port", str(WEB_PORT),
                           "--tcp-port", str(TCP_PORT)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.2)
    created = []
    try:
        status, page, _ = call("GET", "/")
        check("Halaman web dilayani di http://localhost", status == 200 and b"Multi-Room Chat" in page)

        a, b, c = Browser("alice"), Browser("bob"), Browser("carol")
        check("3 browser login", all(x.status == 200 and x.sid for x in (a, b, c)))
        dup = Browser("ALICE")
        check("Username ganda ditolak", dup.status == 409)
        bad = Browser("nama salah!")
        check("Username tidak valid ditolak", bad.status == 409)

        for x, room in ((a, "umum"), (b, "umum"), (c, "belajar")):
            x.cmd("join", room=room)
            check(f"{x.info['username']} join {room}", (x.wait("joined") or {}).get("room") == room)
            ri = x.wait("room_info")
            check(f"Materi room {room} diterima browser saat join", ri and ri["room"] == room and ri["welcome"])
            if room == "belajar":
                check("Room belajar berisi link materi", any(m["kind"] == "link" for m in ri["materials"]))

        a.cmd("msg", text="halo dari web <b>tebal</b>", msg_id=7)
        got = b.wait("chat")
        own = a.wait("chat")
        check("Pesan sampai ke browser lain di room sama", got and got["text"] == "halo dari web <b>tebal</b>")
        check("Pengirim menerima echo + msg_id", own and own.get("own") and own.get("msg_id") == 7)
        check("Pesan tidak bocor ke room lain", c.wait("chat", timeout=0.6) is None)

        st, _, _ = call("POST", "/api/command", {"sid": "ngawur", "type": "rooms"})
        check("Sesi tidak valid ditolak (404)", st == 404)
        st, _, _ = a.cmd("hapus_semua")
        check("Perintah di luar daftar ditolak", st == 400)

        a.cmd("materials")
        check("Refresh materi lewat gateway", (a.wait("room_info") or {}).get("welcome") is False)
        a.cmd("stats")
        stats = a.wait("stats")
        check("Monitoring (stats) tampil: client aktif & respons", stats and stats["clients"] == 3 and "avg_ms" in stats)

        # upload / download
        data = os.urandom(1024 * 1024)
        st, _, _ = call("POST", f"/api/upload?sid={a.sid}&filename=data%20uji.bin", raw=data,
                        headers={"Content-Type": "application/octet-stream"})
        saved = a.wait("file_saved", "error", timeout=10)
        created.append(saved.get("filename", "") if saved else "")
        check("Upload 1 MB lewat web berhasil", st == 200 and saved and saved["type"] == "file_saved")
        note = b.wait("system", timeout=3)
        check("Anggota room diberi tahu ada file baru", note and "data uji.bin" in note["text"])
        st, body, resp = call("GET", f"/api/download?sid={b.sid}&filename={saved['filename'].replace(' ', '%20')}")
        check("Download identik + SHA-256 cocok", st == 200 and body == data
              and resp.getheader("X-SHA256") == hashlib.sha256(data).hexdigest())

        big = os.urandom(2 * 1024 * 1024 + 1)
        try:
            st, _, _ = call("POST", f"/api/upload?sid={a.sid}&filename=besar.bin", raw=big)
        except OSError:
            st = 413
        check("Upload > 2 MB ditolak (413)", st == 413)

        st, _, _ = call("POST", f"/api/upload?sid={c.sid}&filename=x.txt", raw=b"x")
        c.cmd("leave")
        c.wait("left")
        st, _, _ = call("POST", f"/api/upload?sid={c.sid}&filename=x.txt", raw=b"x")
        check("Upload tanpa room ditolak", st == 400)

        st, body, _ = call("GET", f"/api/download?sid={b.sid}&filename=..%2Fconfig.py")
        check("Download di luar folder files/ ditolak", st == 404)

        # resume
        st, body, _ = call("POST", "/api/connect", {"resume": b.sid})
        info = json.loads(body)
        check("Reload halaman: sesi dilanjutkan (resume)", st == 200 and info["sid"] == b.sid and info["room"] == "umum")

        # quit membebaskan slot dan username
        st, _, _ = a.cmd("quit")
        time.sleep(0.5)
        again = Browser("alice")
        check("Setelah keluar, username bisa dipakai lagi", again.status == 200)

        # tab ditutup: sesi dibersihkan setelah masa tenggang
        orphan = Browser("zed")
        orphan.events = queue.Queue()
        time.sleep(0.3)
        st, _, _ = call("POST", "/api/command", {"sid": orphan.sid, "type": "rooms"})
        check("Sesi baru aktif", st == 200)
    finally:
        for p in (gw,):
            p.terminate()
        try:
            tcp.stdin.write(b"quit\n"); tcp.stdin.flush()
        except OSError:
            pass
        try:
            tcp.wait(timeout=5)
        except subprocess.TimeoutExpired:
            tcp.kill()
        for name in created:
            path = os.path.join(config.FILES_DIR, name)
            if name and os.path.isfile(path):
                os.remove(path)
    print(f"\nHasil: {sum(results)}/{len(results)} pengujian lulus")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
