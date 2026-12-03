"""Pengujian fitur admin. Jalankan: python tests/test_admin.py

Memakai salinan materials.json di folder sementara, jadi file asli tidak berubah.
"""
import http.client
import json
import os
import queue
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config
from protocol import recv_message, send_message

TCP_PORT, WEB_PORT = 5058, 8058
ADMIN_PW = "rahasia-tes"
results = []


def check(name, ok):
    results.append(bool(ok))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}")


class Client:
    def __init__(self, name, password=None):
        self.buffer = []
        self.sock = socket.create_connection(("127.0.0.1", TCP_PORT), timeout=5)
        hello = {"type": "hello", "username": name}
        if password is not None:
            hello["password"] = password
        send_message(self.sock, hello)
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
            except Exception:
                return None
            if m["type"] in types:
                return m
            self.buffer.append(m)
        return None

    def drain(self, wait=0.3):
        """Buang pesan yang menumpuk."""
        self.buffer.clear()
        end = time.time() + wait
        while time.time() < end:
            self.sock.settimeout(0.05)
            try:
                recv_message(self.sock)
            except Exception:
                pass

    def close(self):
        self.sock.close()


def call(method, path, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", WEB_PORT, timeout=15)
    data = json.dumps(body).encode() if body is not None else None
    conn.request(method, path, body=data, headers={"Content-Type": "application/json"} if body is not None else {})
    resp = conn.getresponse()
    payload = resp.read()
    conn.close()
    return resp.status, json.loads(payload or b"{}")


def start_server(env):
    return subprocess.Popen([sys.executable, os.path.join(ROOT, "server", "server.py"), "--port", str(TCP_PORT)],
                            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)


def stop(proc):
    try:
        proc.stdin.write(b"quit\n")
        proc.stdin.flush()
    except OSError:
        pass
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


def room_names(client):
    client.send(type="rooms")
    m = client.wait("rooms")
    return [r["name"] for r in m["rooms"]] if m else None


def main():
    tmp = tempfile.mkdtemp()
    mat = os.path.join(tmp, "materials.json")
    shutil.copy(os.path.join(ROOT, "materials.json"), mat)
    env = dict(os.environ, CHAT_MATERIALS_FILE=mat, CHAT_ADMIN_PASSWORD=ADMIN_PW)
    server = start_server(env)
    gateway = None
    time.sleep(1.5)
    try:
        # ---------- login ----------
        r = Client(config.ADMIN_USERNAME)
        check("Admin tanpa password ditolak (code auth)", r.first and r.first.get("code") == "auth")
        r.close()
        r = Client(config.ADMIN_USERNAME, "salah")
        check("Admin dengan password salah ditolak (code auth)", r.first and r.first.get("code") == "auth")
        r.close()
        r = Client(config.ADMIN_USERNAME.upper())
        check("Variasi huruf besar nama admin tetap butuh password", r.first and r.first.get("code") == "auth")
        r.close()

        admin = Client(config.ADMIN_USERNAME, ADMIN_PW)
        check("Admin login dengan password benar", admin.first["type"] == "welcome" and admin.first["admin"] is True)
        alice, bob, carol = Client("alice"), Client("bob"), Client("carol")
        check("User biasa bukan admin", alice.first["type"] == "welcome" and alice.first["admin"] is False)

        alice.send(type="admin_state")
        err = alice.wait("error")
        check("User biasa ditolak menjalankan perintah admin", err and "admin" in err["text"].lower())
        alice.send(type="admin_add_room", name="curang")
        alice.wait("error")
        check("User biasa tidak bisa menambah room", "curang" not in room_names(alice))

        # ---------- state ----------
        admin.send(type="admin_state")
        st = admin.wait("admin_state")
        names = [x["name"] for x in st["rooms"]]
        check("Admin melihat daftar room dan user online",
              names == ["umum", "belajar", "santai"] and len(st["users"]) == 4)

        # ---------- tambah room ----------
        admin.send(type="admin_add_room", name="diskusi", description="Ruang diskusi", rules="Aturan satu\nAturan dua")
        ok = admin.wait("admin_ok")
        st = admin.wait("admin_state")
        added = [x for x in st["rooms"] if x["name"] == "diskusi"]
        check("Admin menambah room", ok and added and added[0]["rules"] == ["Aturan satu", "Aturan dua"]
              and added[0]["description"] == "Ruang diskusi")
        push = alice.wait("rooms")
        check("User lain menerima daftar room terbaru", push and "diskusi" in [x["name"] for x in push["rooms"]])
        with open(mat, encoding="utf-8") as f:
            saved = json.load(f)
        check("Room baru tersimpan ke materials.json", "diskusi" in saved)
        admin.send(type="admin_add_room", name="diskusi")
        e1 = admin.wait("error")
        check("Room dengan nama sama ditolak", e1 and "sudah ada" in e1["text"])
        admin.send(type="admin_add_room", name="Nama Salah!")
        e2 = admin.wait("error")
        check("Nama room tidak valid ditolak", e2 is not None)

        # ---------- edit / rename ----------
        for cl in (alice, bob):
            cl.send(type="join", room="diskusi")
            cl.wait("joined")
        carol.send(type="join", room="umum")
        carol.wait("joined")
        for cl in (admin, alice, bob, carol):
            cl.drain(0.4)
        admin.send(type="admin_edit_room", room="diskusi", new_name="forum", description="Forum baru", rules="Satu")
        check("Admin mengedit room", admin.wait("admin_ok") is not None)
        ren = alice.wait("room_renamed")
        check("Anggota room diberi tahu nama room berubah", ren and ren["old"] == "diskusi" and ren["room"] == "forum")
        info = alice.wait("room_info")
        check("Anggota menerima deskripsi baru", info and info["description"] == "Forum baru" and info["rules"] == ["Satu"])
        alice.send(type="msg", text="halo forum")
        got = bob.wait("chat")
        check("Chat tetap jalan di room hasil ganti nama", got and got["room"] == "forum" and got["text"] == "halo forum")
        admin.send(type="admin_edit_room", room="forum", new_name="umum")
        e3 = admin.wait("error")
        check("Ganti nama ke nama yang sudah ada ditolak", e3 and "sudah ada" in e3["text"])
        admin.send(type="admin_edit_room", room="tidak_ada", new_name="x")
        check("Edit room yang tidak ada ditolak", admin.wait("error") is not None)

        # ---------- kick ----------
        for cl in (admin, alice, bob, carol):
            cl.drain(0.3)
        admin.send(type="admin_kick", username="bob")
        check("Admin mengeluarkan user", admin.wait("admin_ok") is not None)
        kicked = bob.wait("kicked")
        check("User yang di-kick diberi tahu", kicked is not None)
        note = alice.wait("system")
        check("Anggota room melihat pemberitahuan kick", note and "dikeluarkan oleh admin" in note["text"])
        check("Koneksi user yang di-kick ditutup", bob.wait("chat", timeout=1) is None)
        admin.send(type="admin_state")
        st = admin.wait("admin_state")
        check("User yang di-kick hilang dari daftar online", "bob" not in [u["username"] for u in st["users"]])
        admin.send(type="admin_kick", username=config.ADMIN_USERNAME)
        check("Admin tidak bisa meng-kick dirinya", admin.wait("error") is not None)
        admin.send(type="admin_kick", username="tidak_ada")
        check("Kick user yang tidak ada ditolak", admin.wait("error") is not None)
        bob2 = Client("bob")
        check("User yang di-kick bisa login lagi", bob2.first["type"] == "welcome")

        # ---------- hapus ----------
        for cl in (admin, alice, carol):
            cl.drain(0.3)
        admin.send(type="admin_delete_room", room="forum")
        check("Admin menghapus room", admin.wait("admin_ok") is not None)
        left = alice.wait("left")
        check("Anggota room yang dihapus dikeluarkan dari room", left and left.get("deleted") is True)
        alice.send(type="msg", text="masih ada?")
        e4 = alice.wait("error")
        check("User tidak bisa chat di room yang sudah dihapus", e4 and "room" in e4["text"].lower())
        admin.send(type="admin_delete_room", room="santai")
        admin.wait("admin_ok")
        carol.drain(0.3)
        check("Room terhapus dari daftar", room_names(carol) == ["umum", "belajar"])

        # ---------- persistensi ----------
        for cl in (admin, alice, bob2, carol):
            cl.close()
        stop(server)
        time.sleep(0.5)
        server = start_server(env)
        time.sleep(1.5)
        c = Client("carol")
        check("Daftar room hasil kelola admin bertahan setelah restart", room_names(c) == ["umum", "belajar"])
        c.close()

        # ---------- lewat web gateway ----------
        gateway = subprocess.Popen([sys.executable, os.path.join(ROOT, "web", "web_gateway.py"),
                                    "--web-port", str(WEB_PORT), "--tcp-port", str(TCP_PORT)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.2)
        st_, body = call("POST", "/api/connect", {"username": config.ADMIN_USERNAME})
        check("Gateway: login admin tanpa password ditolak (401, code auth)", st_ == 401 and body.get("code") == "auth")
        st_, body = call("POST", "/api/connect", {"username": config.ADMIN_USERNAME, "password": "salah"})
        check("Gateway: password salah ditolak (401)", st_ == 401)
        st_, body = call("POST", "/api/connect", {"username": config.ADMIN_USERNAME, "password": ADMIN_PW})
        check("Gateway: login admin berhasil dan ditandai admin", st_ == 200 and body.get("admin") is True)
        admin_sid = body["sid"]
        st_, ubody = call("POST", "/api/connect", {"username": "dina"})
        check("Gateway: user biasa tidak ditandai admin", st_ == 200 and ubody.get("admin") is False)
        st_, body = call("POST", "/api/command", {"sid": ubody["sid"], "type": "admin_kick", "username": "x"})
        check("Gateway: user biasa menjalankan perintah admin -> 403", st_ == 403)

        events = queue.Queue()

        def sse():
            conn = http.client.HTTPConnection("127.0.0.1", WEB_PORT, timeout=30)
            conn.request("GET", f"/api/events?sid={admin_sid}")
            resp = conn.getresponse()
            try:
                while True:
                    line = resp.readline()
                    if not line:
                        break
                    if line.startswith(b"data: "):
                        events.put(json.loads(line[6:]))
            except (OSError, ValueError):
                pass

        threading.Thread(target=sse, daemon=True).start()
        time.sleep(0.3)
        call("POST", "/api/command", {"sid": admin_sid, "type": "admin_add_room", "name": "web-room",
                                      "description": "dari web", "rules": "satu"})
        got = None
        end = time.time() + 5
        while time.time() < end and not got:
            try:
                m = events.get(timeout=0.5)
            except queue.Empty:
                continue
            if m["type"] == "admin_state" and "web-room" in [x["name"] for x in m["rooms"]]:
                got = m
        check("Gateway: admin menambah room dan menerima state terbaru", got is not None)
    finally:
        if gateway:
            gateway.terminate()
        stop(server)
        shutil.rmtree(tmp, ignore_errors=True)
    passed = sum(results)
    print(f"\nHasil: {passed}/{len(results)} pengujian lulus")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    main()
