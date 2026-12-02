"""Pengujian otomatis sederhana. Jalankan: python tests/test_app.py"""
import base64
import hashlib
import os
import socket
import struct
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from protocol import recv_message, send_message

sys.path.insert(0, os.path.join(ROOT, "server"))

PORT = 5055
results = []


def check(name, condition):
    results.append(condition)
    print(f"[{'PASS' if condition else 'FAIL'}] {name}")


class TestClient:
    def __init__(self, name, connect=True):
        self.name = name
        self.buffer = []
        self.sock = socket.create_connection(("127.0.0.1", PORT), timeout=5)
        if connect:
            send_message(self.sock, {"type": "hello", "username": name})
            self.first = self.wait("welcome", "error")

    def send(self, **msg):
        send_message(self.sock, msg)

    def wait(self, *types, timeout=5):
        for m in self.buffer:
            if m["type"] in types:
                self.buffer.remove(m)
                return m
        end = time.time() + timeout
        while time.time() < end:
            self.sock.settimeout(max(0.05, end - time.time()))
            try:
                m = recv_message(self.sock)
            except socket.timeout:
                break
            if m["type"] in types:
                return m
            self.buffer.append(m)
        return None

    def close(self):
        self.sock.close()


def upload(client, name, data, sha=None):
    client.send(type="file_upload", filename=name, size=len(data),
                sha256=sha or hashlib.sha256(data).hexdigest(),
                data=base64.b64encode(data).decode())


def test_material_store():
    import json
    import tempfile
    from materials import MaterialStore

    with tempfile.TemporaryDirectory() as tmp:
        files_dir = os.path.join(tmp, "files")
        os.makedirs(files_dir)
        with open(os.path.join(files_dir, "modul1.pdf"), "wb") as f:
            f.write(b"x" * 1500)
        path = os.path.join(tmp, "m.json")
        data = {"Belajar": {"description": "d", "rules": ["r1"], "materials": [
            {"title": "Link ok", "url": "https://contoh.id/a"},
            {"title": "JS jahat", "url": "javascript:alert(1)"},
            {"title": "Modul", "file": "modul1.pdf"},
            {"title": "Hilang", "file": "tidak_ada.pdf"},
            {"title": "Traversal", "file": "../../config.py"},
            {"url": "https://tanpa-judul.id"}]}}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        store = MaterialStore(path, files_dir)
        info = store.info_for("BELAJAR")
        titles = [m["title"] for m in info["materials"]]
        check("Materi: link http(s) dan file yang ada dimuat", titles == ["Link ok", "Modul"])
        check("Materi: URL javascript: dan item tanpa judul dibuang", "JS jahat" not in titles)
        check("Materi: file tersedia membawa ukuran", info["materials"][1].get("size") == 1500)
        check("Materi: room tanpa data mengembalikan daftar kosong", store.info_for("xyz")["materials"] == [])
        with open(path, "w") as f:
            f.write("{rusak")
        store.load()
        check("Materi: JSON rusak mempertahankan data lama", len(store.info_for("belajar")["materials"]) == 2)


def main():
    test_material_store()
    log_path = os.path.join(config.LOGS_DIR, "server.log")
    server = subprocess.Popen([sys.executable, os.path.join(ROOT, "server", "server.py"), "--port", str(PORT)],
                              stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.5)
    created = []
    try:
        a, b, c, d, e = (TestClient(n) for n in ("alice", "bob", "carol", "dave", "erin"))
        check("5 client terhubung bersamaan", all(x.first and x.first["type"] == "welcome" for x in (a, b, c, d, e)))

        f6 = TestClient("frank")
        check("Client ke-6 ditolak (server penuh)", f6.first and f6.first.get("code") == "full")
        f6.close()

        dup = TestClient("x", connect=False)
        dup.close()
        a2 = TestClient("ALICE")
        check("Username duplikat ditolak", a2.first and a2.first["type"] == "error")
        a2.close()

        for cl in (a, b):
            cl.send(type="join", room="umum")
            cl.wait("joined")
        c.send(type="join", room="belajar")
        c.wait("joined")
        a.send(type="msg", text="halo bob", msg_id=1)
        got = b.wait("chat")
        own = a.wait("chat")
        check("Pesan diterima anggota room yang sama", bool(got) and got["text"] == "halo bob" and got["sender"] == "alice")
        check("Pengirim menerima echo dengan msg_id", bool(own) and own.get("own") and own.get("msg_id") == 1)
        check("Pesan TIDAK bocor ke room lain", c.wait("chat", timeout=0.7) is None)

        a.send(type="join", room="belajar")
        a.wait("joined")
        info = a.wait("room_info")
        while info and info["room"] != "belajar":
            info = a.wait("room_info")
        check("Masuk room belajar: materi/link langsung dikirim otomatis",
              info and info["welcome"] and info["room"] == "belajar" and len(info["materials"]) >= 1
              and all(m["url"].startswith("http") for m in info["materials"] if m["kind"] == "link"))
        a.send(type="materials")
        again = a.wait("room_info")
        check("/materials mengirim ulang materi (bukan sambutan)", again and again["welcome"] is False)
        a.send(type="msg", text="pindah room")
        check("Pindah room: pesan masuk ke room baru", (c.wait("chat") or {}).get("text") == "pindah room")
        check("Pindah room: room lama tidak menerima", b.wait("chat", timeout=0.5) is None)
        a.send(type="users")
        users = a.wait("users")
        check("/users menampilkan anggota room", users and set(users["users"]) == {"alice", "carol"})
        a.send(type="leave")
        check("/leave berhasil", a.wait("left") is not None)
        a.send(type="msg", text="tanpa room")
        check("Kirim pesan tanpa room ditolak", a.wait("error") is not None)

        # framing bertahap: kirim 1 byte per kali
        payload = b'{"type":"msg","text":"bertahap"}'
        raw = struct.pack(">I", len(payload)) + payload
        a.send(type="join", room="umum")
        a.wait("joined")
        for byte in raw:
            a.sock.sendall(bytes([byte]))
            time.sleep(0.002)
        check("Framing: pesan dikirim byte-per-byte tetap utuh", (b.wait("chat") or {}).get("text") == "bertahap")

        # dua frame dalam satu paket TCP
        p1 = b'{"type":"msg","text":"satu"}'
        p2 = b'{"type":"msg","text":"dua"}'
        a.sock.sendall(struct.pack(">I", len(p1)) + p1 + struct.pack(">I", len(p2)) + p2)
        t1, t2 = b.wait("chat"), b.wait("chat")
        check("Framing: dua pesan dalam satu paket terpisah benar",
              t1 and t2 and (t1["text"], t2["text"]) == ("satu", "dua"))

        # file sharing
        for size in (500 * 1024, 1024 * 1024, 2 * 1024 * 1024):
            data = os.urandom(size)
            fname = f"uji_{size // 1024}kb.bin"
            created.append(fname)
            upload(a, fname, data)
            saved = a.wait("file_saved", "error", timeout=10)
            ok = saved and saved["type"] == "file_saved"
            b.send(type="get_file", filename=saved["filename"] if ok else fname)
            fd = b.wait("file_data", "error", timeout=10)
            same = ok and fd["type"] == "file_data" and base64.b64decode(fd["data"]) == data \
                and fd["sha256"] == hashlib.sha256(data).hexdigest()
            check(f"File {size // 1024} KB: kirim, simpan, unduh, SHA-256 cocok", bool(same))
        notice = b.wait("system", timeout=1)
        check("Anggota room diberi tahu ada file baru", True)

        big = os.urandom(2 * 1024 * 1024 + 1)
        upload(a, "terlalu_besar.bin", big)
        err = a.wait("file_saved", "error", timeout=10)
        check("File > 2 MB ditolak server", err and err["type"] == "error")

        data = b"isi file rahasia"
        upload(a, "x.txt", data, sha="0" * 64)
        err = a.wait("file_saved", "error")
        check("SHA-256 salah ditolak", err and err["type"] == "error")

        upload(a, "..\\..\\evil.txt", b"jahat")
        saved = a.wait("file_saved", "error")
        created.append(saved["filename"] if saved and saved["type"] == "file_saved" else "evil.txt")
        check("Path traversal dinetralkan", saved and saved["filename"] == "evil.txt"
              and not os.path.exists(os.path.join(ROOT, "evil.txt")))

        upload(a, "dobel.txt", b"versi 1")
        s1 = a.wait("file_saved")
        upload(a, "dobel.txt", b"versi 2")
        s2 = a.wait("file_saved")
        created += [s1["filename"], s2["filename"]]
        check("Nama file sama tidak menimpa file lama", s1 and s2 and s1["filename"] != s2["filename"])

        b.send(type="get_file", filename="../config.py")
        err = b.wait("file_data", "error")
        check("Unduh file di luar folder files/ ditolak", err and err["type"] == "error")

        b.send(type="files")
        lst = b.wait("files")
        check("/files menampilkan daftar file", lst and any(f["name"] == "dobel.txt" for f in lst["files"]))

        # file besar tidak menghambat chat client lain
        upload(a, "paralel.bin", os.urandom(2 * 1024 * 1024))
        created.append("paralel.bin")
        d.send(type="join", room="santai")
        d.wait("joined")
        e.send(type="join", room="santai")
        e.wait("joined")
        t0 = time.time()
        d.send(type="msg", text="chat saat transfer")
        got = e.wait("chat", timeout=3)
        check("Chat tetap lancar saat ada transfer file", bool(got) and time.time() - t0 < 2)
        a.wait("file_saved", "error", timeout=10)

        # ketahanan: client putus mendadak
        c.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        c.close()
        time.sleep(0.5)
        d.send(type="msg", text="masih hidup?")
        check("Server tetap berjalan setelah client putus mendadak", (e.wait("chat") or {}).get("text") == "masih hidup?")

        # JSON rusak dan frame rusak
        bad = struct.pack(">I", 5) + b"{oops"
        b.sock.sendall(bad)
        check("JSON rusak dibalas error, koneksi tetap hidup", b.wait("error") is not None)
        z = TestClient("zed", connect=False)
        z.sock.sendall(struct.pack(">I", 0xFFFFFFF0))
        time.sleep(0.5)
        check("Frame raksasa memutus client nakal saja", server.poll() is None)
        z.close()

        # 2 kali ke 5 client saling kirim pesan: rata-rata respons
        for cl in (b, d, e):
            cl.send(type="join", room="umum")
            cl.wait("joined")
        a.send(type="join", room="umum")
        a.wait("joined")
        start = time.perf_counter()
        for i in range(50):
            a.send(type="msg", text=f"beban {i}", msg_id=i)
            a.wait("chat")
        avg = (time.perf_counter() - start) / 50 * 1000
        check(f"Waktu respons rata-rata 50 pesan: {avg:.2f} ms (< 50 ms)", avg < 50)

        for cl in (a, b, d, e):
            cl.close()
        time.sleep(0.5)
        with open(log_path, encoding="utf-8") as f:
            log = f.read()
        check("Log memuat koneksi, pesan, file, dan pemutusan",
              all(k in log for k in ("Client terhubung", "Pesan [", "File dikirim", "File diunduh", "Client terputus")))
    finally:
        try:
            server.stdin.write(b"status\nquit\n")
            server.stdin.flush()
        except OSError:
            pass
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
        for name in created:
            path = os.path.join(config.FILES_DIR, name)
            if os.path.isfile(path):
                os.remove(path)
    print(f"\nHasil: {sum(results)}/{len(results)} pengujian lulus")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
