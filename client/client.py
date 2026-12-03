import argparse
import base64
import hashlib
import os
import socket
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from protocol import (BadMessage, ConnectionClosed, FrameError, format_size,
                      recv_message, safe_filename, save_unique, send_message)

HELP_TEXT = """
Perintah yang tersedia:
  /rooms              Menampilkan daftar room
  /join nama_room     Bergabung (atau pindah) ke room
  /leave              Keluar dari room
  /msg isi_pesan      Mengirim pesan ke room aktif
  /send nama_file     Mengirim file (maks 2 MB), contoh: /send C:\\data\\laporan.pdf
  /files              Melihat daftar file di server
  /get nama_file      Mengunduh file ke folder downloads/
  /users              Melihat anggota room aktif
  /help               Menampilkan bantuan ini
  /quit               Keluar dari aplikasi
""".strip("\n")


def local_time(msg):
    """Jam dari timestamp server, ditampilkan sesuai zona waktu komputer ini."""
    ts = msg.get("ts")
    if isinstance(ts, (int, float)):
        return time.strftime("%H:%M:%S", time.localtime(ts))
    return msg.get("time", "")


class ChatClient:
    def __init__(self, host, port, username):
        self.host = host
        self.port = port
        self.username = username
        self.sock = None
        self.room = None
        self.running = False
        self.print_lock = threading.Lock()
        self.send_lock = threading.Lock()
        self.pending = {}
        self.msg_counter = 0

    # ---------- tampilan ----------
    def prompt_text(self):
        return f"[{self.room or '-'}] {self.username}> "

    def show(self, text):
        with self.print_lock:
            sys.stdout.write("\r" + " " * 70 + "\r" + text + "\n")
            if self.running:
                sys.stdout.write(self.prompt_text())
            sys.stdout.flush()

    def error(self, text):
        self.show(f"[!] {text}")

    def info(self, text):
        self.show(f"[i] {text}")

    # ---------- koneksi ----------
    def send(self, message):
        with self.send_lock:
            send_message(self.sock, message)

    def connect(self):
        self.sock = socket.create_connection((self.host, self.port), timeout=10)
        self.sock.settimeout(None)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)

    def login(self):
        while True:
            name = self.username or input("Username: ").strip()
            self.send({"type": "hello", "username": name})
            reply = recv_message(self.sock)
            if reply.get("type") == "welcome":
                self.username = reply["username"]
                self.max_file_size = reply.get("max_file_size", config.MAX_FILE_SIZE)
                return reply
            print(f"[!] {reply.get('text', 'Login ditolak')}")
            if reply.get("code") == "full":
                return None
            self.username = None

    def run(self):
        print("=" * 62)
        print(" HIGH-PERFORMANCE MULTI-ROOM CHAT & FILE SHARING")
        print("=" * 62)
        try:
            self.connect()
        except OSError as exc:
            print(f"[!] Tidak dapat terhubung ke {self.host}:{self.port} -> {exc}")
            return
        try:
            welcome = self.login()
        except (ConnectionClosed, FrameError, BadMessage, OSError) as exc:
            print(f"[!] Gagal login: {exc}")
            return
        if welcome is None:
            return
        print(f" Status  : TERHUBUNG ke {self.host}:{self.port}")
        print(f" Pengguna: {self.username}")
        print(" Room    : " + ", ".join(f"{r['name']} ({r['count']})" for r in welcome["rooms"]))
        print(" Ketik /help untuk bantuan, /join nama_room untuk mulai chat.")
        print("=" * 62)
        self.running = True
        threading.Thread(target=self.receive_loop, daemon=True).start()
        try:
            self.input_loop()
        except (KeyboardInterrupt, EOFError):
            print()
        self.quit()

    def quit(self):
        if not self.running:
            return
        self.running = False
        try:
            self.send({"type": "quit"})
        except (OSError, FrameError):
            pass
        try:
            self.sock.close()
        except OSError:
            pass
        print("Sampai jumpa!")

    # ---------- input ----------
    def input_loop(self):
        while self.running:
            line = input(self.prompt_text()).strip()
            if not line:
                continue
            if not line.startswith("/"):
                self.error("Perintah harus diawali '/'. Untuk mengirim pesan: /msg isi_pesan")
                continue
            cmd, _, arg = line.partition(" ")
            arg = arg.strip()
            try:
                if not self.execute(cmd.lower(), arg):
                    return
            except (OSError, FrameError) as exc:
                self.error(f"Gagal mengirim ke server: {exc}")

    def execute(self, cmd, arg):
        if cmd == "/quit":
            return False
        if cmd == "/help":
            self.show(HELP_TEXT)
        elif cmd == "/rooms":
            self.send({"type": "rooms"})
        elif cmd == "/join":
            if not arg:
                self.error("Contoh: /join umum")
            else:
                self.send({"type": "join", "room": arg})
        elif cmd == "/leave":
            self.send({"type": "leave"})
        elif cmd == "/msg":
            self.cmd_msg(arg)
        elif cmd == "/send":
            self.cmd_send(arg)
        elif cmd == "/files":
            self.send({"type": "files"})
        elif cmd == "/get":
            if not arg:
                self.error("Contoh: /get laporan.pdf")
            else:
                self.send({"type": "get_file", "filename": arg})
        elif cmd == "/users":
            self.send({"type": "users"})
        else:
            self.error(f"Perintah '{cmd}' tidak dikenal. Ketik /help.")
        return True

    def cmd_msg(self, text):
        if not text:
            self.error("Contoh: /msg Halo semua")
            return
        if not self.room:
            self.error("Anda belum berada di room. Gunakan /join nama_room")
            return
        self.msg_counter += 1
        self.pending[self.msg_counter] = time.perf_counter()
        self.send({"type": "msg", "text": text, "msg_id": self.msg_counter})

    def cmd_send(self, arg):
        path = arg.strip().strip('"').strip("'")
        if not path:
            self.error("Contoh: /send C:\\data\\laporan.pdf")
            return
        if not self.room:
            self.error("Gabung ke room dulu sebelum mengirim file.")
            return
        if not os.path.isfile(path):
            self.error(f"File tidak ditemukan: {path}")
            return
        size = os.path.getsize(path)
        if size == 0:
            self.error("File kosong tidak dapat dikirim.")
            return
        if size > self.max_file_size:
            self.error(f"File {format_size(size)} melebihi batas {format_size(self.max_file_size)}. Dibatalkan.")
            return
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError as exc:
            self.error(f"Gagal membaca file: {exc}")
            return
        digest = hashlib.sha256(data).hexdigest()
        self.info(f"Mengirim '{os.path.basename(path)}' ({format_size(size)})...")
        self.send({"type": "file_upload", "filename": os.path.basename(path), "size": size,
                   "sha256": digest, "data": base64.b64encode(data).decode("ascii")})

    # ---------- penerimaan ----------
    def receive_loop(self):
        reason = "Koneksi ke server terputus."
        try:
            while self.running:
                try:
                    msg = recv_message(self.sock)
                except BadMessage:
                    continue
                self.handle(msg)
        except ConnectionClosed:
            pass
        except (FrameError, OSError) as exc:
            reason = f"Koneksi ke server terputus: {exc}"
        if self.running:
            self.running = False
            self.show(f"[!] {reason} Aplikasi ditutup.")
            sys.stdout.flush()
            os._exit(1)

    def handle(self, msg):
        kind = msg.get("type")
        if kind == "chat":
            self.on_chat(msg)
        elif kind == "system":
            self.show(f"  * [{local_time(msg)}] {msg.get('text', '')}")
        elif kind == "joined":
            self.room = msg["room"]
            self.show(f"[i] Anda berada di room '{self.room}'. Anggota: {', '.join(msg['users'])}")
        elif kind == "left":
            self.room = None
            self.show(f"[i] Anda keluar dari room '{msg['room']}'.")
        elif kind == "rooms":
            lines = ["Daftar room:"]
            for r in msg["rooms"]:
                mark = "  <- aktif" if r["name"] == msg.get("current") else ""
                lines.append(f"  - {r['name']:<10} {r['count']} pengguna{mark}")
            self.show("\n".join(lines))
        elif kind == "users":
            self.show(f"[i] Anggota room '{msg['room']}' ({len(msg['users'])}): {', '.join(msg['users'])}")
        elif kind == "files":
            self.on_files(msg)
        elif kind == "file_saved":
            self.show(f"[i] File '{msg['filename']}' ({format_size(msg['size'])}) berhasil dikirim. "
                      f"SHA-256 terverifikasi: {msg['sha256'][:16]}...")
        elif kind == "file_data":
            self.on_file_data(msg)
        elif kind == "room_info":
            self.on_room_info(msg)
        elif kind == "error":
            self.error(msg.get("text", "Terjadi kesalahan."))
        elif kind == "info":
            self.info(msg.get("text", ""))

    def on_chat(self, msg):
        if msg.get("own"):
            started = self.pending.pop(msg.get("msg_id"), None)
            rtt = f"  ({(time.perf_counter() - started) * 1000:.1f} ms)" if started else ""
            self.show(f"[{local_time(msg)}] Anda: {msg['text']}{rtt}")
        else:
            self.show(f"[{local_time(msg)}] {msg['sender']}: {msg['text']}")

    def on_room_info(self, msg):
        lines = [f"=== Selamat datang di #{msg['room']} ==="]
        if msg.get("description"):
            lines.append(msg["description"])
        for rule in msg.get("rules", []):
            lines.append(f"  * {rule}")
        materials = msg.get("materials", [])
        lines.append("Materi:" if materials else "Belum ada materi di room ini.")
        for item in materials:
            if item.get("kind") == "file":
                lines.append(f"  - {item['title']} -> /get {item['filename']}")
            else:
                lines.append(f"  - {item['title']}: {item['url']}")
            if item.get("note"):
                lines.append(f"      {item['note']}")
        self.show("\n".join(lines))

    def on_files(self, msg):
        files = msg["files"]
        if not files:
            self.show("[i] Belum ada file di server.")
            return
        lines = [f"File di server ({len(files)}):"]
        lines += [f"  - {f['name']}  ({format_size(f['size'])})" for f in files]
        self.show("\n".join(lines))

    def on_file_data(self, msg):
        try:
            data = base64.b64decode(msg["data"], validate=True)
        except (ValueError, KeyError):
            self.error("Data file dari server rusak.")
            return
        if hashlib.sha256(data).hexdigest() != msg.get("sha256"):
            self.error(f"SHA-256 file '{msg.get('filename')}' tidak cocok. File dibuang.")
            return
        name = safe_filename(msg.get("filename")) or "file_unduhan"
        try:
            final = save_unique(config.DOWNLOADS_DIR, name, data)
        except OSError as exc:
            self.error(f"Gagal menyimpan file: {exc}")
            return
        self.show(f"[i] File diunduh: downloads/{final} ({format_size(len(data))}). SHA-256 cocok.")


def main():
    for stream in (sys.stdout, sys.stdin):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description="Client Multi-Room Chat & File Sharing")
    parser.add_argument("--host", help="IP server")
    parser.add_argument("--port", type=int, help="port server")
    parser.add_argument("--name", help="username")
    args = parser.parse_args()
    host = args.host or input(f"IP server [{config.CLIENT_DEFAULT_HOST}]: ").strip() or config.CLIENT_DEFAULT_HOST
    port = args.port or int(input(f"Port [{config.SERVER_PORT}]: ").strip() or config.SERVER_PORT)
    ChatClient(host, port, args.name).run()


if __name__ == "__main__":
    main()
