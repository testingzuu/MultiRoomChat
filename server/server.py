import argparse
import hmac
import logging
import os
import re
import socket
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from protocol import (BadMessage, ConnectionClosed, FrameError, format_size,
                      recv_message, send_message)
from file_handler import FileHandler
from materials import MaterialStore
from monitor import ServerMonitor
from room_manager import RoomManager

logger = logging.getLogger("chat_server")
USERNAME_RE = re.compile(r"^[A-Za-z0-9_\-]{1,20}$")
ROOM_RE = re.compile(r"^[a-z0-9_\-]{1,%d}$" % config.MAX_ROOM_NAME)
ADMIN_COMMANDS = {"admin_state", "admin_add_room", "admin_edit_room", "admin_delete_room", "admin_kick"}


def setup_logging():
    os.makedirs(config.LOGS_DIR, exist_ok=True)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    file_handler = logging.FileHandler(os.path.join(config.LOGS_DIR, "server.log"), encoding="utf-8")
    file_handler.setFormatter(fmt)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    logger.addHandler(file_handler)
    logger.addHandler(console)


class ClientSession:
    def __init__(self, sock, addr):
        self.sock = sock
        self.addr = addr
        self.username = None
        self.is_admin = False
        self.closed = False
        self.send_lock = threading.Lock()

    @property
    def label(self):
        return f"{self.username or '?'} ({self.addr[0]}:{self.addr[1]})"

    def send(self, message):
        try:
            with self.send_lock:
                send_message(self.sock, message)
            return True
        except (OSError, FrameError) as exc:
            logger.warning("Gagal mengirim ke %s: %s", self.label, exc)
            return False

    def close(self):
        for action in (lambda: self.sock.shutdown(socket.SHUT_RDWR), self.sock.close):
            try:
                action()
            except OSError:
                pass


class ChatServer:
    def __init__(self, host, port):
        self.host = host
        self.port = port
        self.materials = MaterialStore(config.MATERIALS_FILE, config.FILES_DIR)
        # Jika materials.json terbaca, daftar room mengikuti isinya (hasil kelola admin tersimpan di sana).
        initial_rooms = self.materials.room_names() if self.materials.persisted else config.ROOMS
        self.rooms = RoomManager(initial_rooms)
        self.files = FileHandler(config.FILES_DIR, config.MAX_FILE_SIZE)
        self.monitor = ServerMonitor(self.active_count)
        self.lock = threading.Lock()
        self.admin_lock = threading.Lock()
        self.connections = set()
        self.sessions = {}
        self.stop_event = threading.Event()
        self.server_socket = None
        self.handlers = {
            "rooms": self.on_rooms,
            "join": self.on_join,
            "leave": self.on_leave,
            "msg": self.on_msg,
            "users": self.on_users,
            "file_upload": self.on_file_upload,
            "files": self.on_files,
            "get_file": self.on_get_file,
            "stats": self.on_stats,
            "materials": self.on_materials,
            "admin_state": self.on_admin_state,
            "admin_add_room": self.on_admin_add_room,
            "admin_edit_room": self.on_admin_edit_room,
            "admin_delete_room": self.on_admin_delete_room,
            "admin_kick": self.on_admin_kick,
        }

    def active_count(self):
        with self.lock:
            return len(self.sessions)

    # ---------- siklus server ----------
    def start(self):
        self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self.server_socket.bind((self.host, self.port))
        except OSError as exc:
            logger.error("Tidak bisa memakai %s:%s -> %s", self.host, self.port, exc)
            return
        self.server_socket.listen(10)
        self.server_socket.settimeout(1.0)
        self.print_banner()
        threading.Thread(target=self.monitor_loop, daemon=True).start()
        threading.Thread(target=self.console_loop, daemon=True).start()
        try:
            while not self.stop_event.is_set():
                try:
                    conn, addr = self.server_socket.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                self.accept_client(conn, addr)
        except KeyboardInterrupt:
            print()
        finally:
            self.shutdown()

    def print_banner(self):
        try:
            local_ip = socket.gethostbyname(socket.gethostname())
        except OSError:
            local_ip = "tidak diketahui"
        print("=" * 62)
        print(" HIGH-PERFORMANCE MULTI-ROOM CHAT & FILE SHARING SERVER")
        print("=" * 62)
        print(f" Status        : BERJALAN")
        print(f" Alamat bind   : {self.host}:{self.port}")
        print(f" IP komputer   : {local_ip} (dipakai client di jaringan lokal)")
        print(f" Kapasitas     : {config.MAX_CLIENTS} client | Room: {', '.join(self.rooms.names()) or '-'}")
        print(f" Akun admin    : {config.ADMIN_USERNAME}")
        if config.ADMIN_PASSWORD == config.DEFAULT_ADMIN_PASSWORD:
            print(" [!] Password admin masih default. Set environment variable CHAT_ADMIN_PASSWORD.")
        print(f" Batas file    : {format_size(config.MAX_FILE_SIZE)} | Folder: {config.FILES_DIR}")
        print(" Perintah server: help, status, clients, files, reload, quit")
        print("=" * 62)
        logger.info("Server dimulai di %s:%s", self.host, self.port)

    def shutdown(self):
        self.stop_event.set()
        try:
            self.server_socket.close()
        except OSError:
            pass
        with self.lock:
            sessions = list(self.connections)
        for session in sessions:
            session.send({"type": "system", "text": "Server dimatikan.", "time": now(), "ts": time.time()})
            session.close()
        logger.info("Server dihentikan")

    def monitor_loop(self):
        while not self.stop_event.wait(config.MONITOR_INTERVAL):
            logger.info("MONITOR | %s", self.monitor.summary())

    def console_loop(self):
        while not self.stop_event.is_set():
            try:
                line = input()
            except (EOFError, OSError):
                return
            cmd = line.strip().lower()
            if cmd == "quit":
                print("Menghentikan server...")
                self.stop_event.set()
                return
            elif cmd == "status":
                print(self.monitor.report())
            elif cmd == "clients":
                self.print_clients()
            elif cmd == "files":
                files = self.files.list_files()
                print("Tidak ada file." if not files else "\n".join(
                    f"  {f['name']} ({format_size(f['size'])})" for f in files))
            elif cmd == "reload":
                print(self.materials.load())
            elif cmd == "help":
                print("Perintah: status (monitoring), clients (daftar client), files, reload (muat ulang materials.json), quit")
            elif cmd:
                print("Perintah tidak dikenal. Ketik 'help'.")

    def print_clients(self):
        with self.lock:
            sessions = list(self.sessions.values())
        if not sessions:
            print("Tidak ada client aktif.")
            return
        print(f"Client aktif ({len(sessions)}):")
        for s in sessions:
            print(f"  {s.username:<20} {s.addr[0]}:{s.addr[1]:<6} room: {self.rooms.room_of(s.username) or '-'}")

    # ---------- koneksi client ----------
    def accept_client(self, conn, addr):
        session = ClientSession(conn, addr)
        with self.lock:
            full = len(self.connections) >= config.MAX_CLIENTS
            if not full:
                self.connections.add(session)
        if full:
            logger.warning("Koneksi dari %s:%s ditolak, server penuh", addr[0], addr[1])
            session.send({"type": "error", "code": "full",
                          "text": f"Server penuh (maksimal {config.MAX_CLIENTS} client)."})
            session.close()
            return
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        threading.Thread(target=self.serve_client, args=(session,), daemon=True).start()

    def serve_client(self, session):
        try:
            if self.handshake(session):
                self.message_loop(session)
        except ConnectionClosed:
            logger.info("Koneksi %s ditutup oleh client", session.label)
        except FrameError as exc:
            logger.error("Kesalahan komunikasi dengan %s: %s", session.label, exc)
        except OSError as exc:
            logger.error("Kesalahan koneksi dengan %s: %s", session.label, exc)
        except Exception:
            logger.exception("Kesalahan tak terduga pada %s", session.label)
        finally:
            self.disconnect(session)

    def handshake(self, session):
        session.sock.settimeout(60)
        attempts = 0
        while attempts < 3:
            try:
                msg = recv_message(session.sock)
            except BadMessage:
                msg = {}
            attempts += 1
            if msg.get("type") != "hello":
                session.send({"type": "error", "text": "Kirim 'hello' dengan username terlebih dahulu."})
                continue
            error = self.register(session, str(msg.get("username", "")).strip(), msg.get("password"))
            if error:
                code, text = error
                session.send({"type": "error", "code": code, "text": text})
                continue
            session.sock.settimeout(None)
            session.send({
                "type": "welcome",
                "username": session.username,
                "admin": session.is_admin,
                "text": "Terhubung ke server.",
                "rooms": self.rooms.list_rooms(),
                "max_file_size": config.MAX_FILE_SIZE,
            })
            with self.lock:
                names = ", ".join(s.username for s in self.sessions.values())
                total = len(self.sessions)
            logger.info("%s terhubung: %s | aktif (%d): %s",
                        "ADMIN" if session.is_admin else "Client", session.label, total, names)
            return True
        logger.warning("Handshake gagal dari %s:%s", session.addr[0], session.addr[1])
        return False

    def register(self, session, name, password=None):
        """Daftarkan username. Mengembalikan None jika sukses, atau (kode, teks) jika gagal."""
        if not USERNAME_RE.match(name):
            return "username", "Username harus 1-20 karakter: huruf, angka, '_' atau '-'."
        is_admin = name.lower() == config.ADMIN_USERNAME.lower()
        if is_admin:
            if not isinstance(password, str) or not password:
                return "auth", "Akun admin memerlukan password."
            if not hmac.compare_digest(password.encode("utf-8"), config.ADMIN_PASSWORD.encode("utf-8")):
                logger.warning("Login admin gagal dari %s:%s (password salah)", session.addr[0], session.addr[1])
                time.sleep(1)  # memperlambat tebak-tebakan password
                return "auth", "Password admin salah."
            name = config.ADMIN_USERNAME  # nama baku, mencegah variasi huruf besar/kecil
        with self.lock:
            if name.lower() in self.sessions:
                return "username", f"Username '{name}' sudah dipakai."
            self.sessions[name.lower()] = session
            session.username = name
            session.is_admin = is_admin
        return None

    def message_loop(self, session):
        while True:
            try:
                msg = recv_message(session.sock)
            except BadMessage as exc:
                logger.warning("Pesan tidak valid dari %s: %s", session.label, exc)
                session.send({"type": "error", "text": "Format pesan tidak valid."})
                continue
            msg_type = msg.get("type")
            if msg_type == "quit":
                return
            handler = self.handlers.get(msg_type)
            if handler is None:
                session.send({"type": "error", "text": f"Tipe pesan '{msg_type}' tidak dikenal."})
                continue
            if msg_type in ADMIN_COMMANDS and not session.is_admin:
                logger.warning("%s mencoba perintah admin '%s' tanpa hak akses", session.label, msg_type)
                session.send({"type": "error", "text": "Perintah ini hanya untuk admin."})
                continue
            try:
                handler(session, msg)
            except Exception:
                logger.exception("Gagal memproses '%s' dari %s", msg_type, session.label)
                session.send({"type": "error", "text": "Terjadi kesalahan di server."})

    def disconnect(self, session):
        with self.lock:
            if session.closed:
                return
            session.closed = True
            self.connections.discard(session)
            if session.username and self.sessions.get(session.username.lower()) is session:
                del self.sessions[session.username.lower()]
            total = len(self.sessions)
        if session.username:
            room = self.rooms.leave(session.username)
            if room:
                self.broadcast(room, {"type": "system", "room": room, "time": now(), "ts": time.time(),
                                      "text": f"{session.username} terputus dari room."})
            logger.info("Client terputus: %s | aktif: %d", session.label, total)
        session.close()

    # ---------- pengiriman ----------
    def broadcast(self, room, payload, exclude=None):
        for name in self.rooms.members(room):
            if name == exclude:
                continue
            with self.lock:
                target = self.sessions.get(name.lower())
            if target:
                target.send(payload)

    # ---------- handler perintah ----------
    def on_rooms(self, session, msg):
        session.send({"type": "rooms", "rooms": self.rooms.list_rooms(),
                      "current": self.rooms.room_of(session.username)})

    def on_join(self, session, msg):
        room = str(msg.get("room", "")).strip().lower()
        error, old = self.rooms.join(session.username, room)
        if error:
            session.send({"type": "error", "text": error})
            return
        if old:
            self.broadcast(old, {"type": "system", "room": old, "time": now(), "ts": time.time(),
                                 "text": f"{session.username} pindah ke room '{room}'."})
        self.broadcast(room, {"type": "system", "room": room, "time": now(), "ts": time.time(),
                              "text": f"{session.username} bergabung ke room."}, exclude=session.username)
        session.send({"type": "joined", "room": room, "users": self.rooms.members(room)})
        session.send(self.room_info(room, welcome=True))
        logger.info("%s bergabung ke room '%s'%s", session.username, room, f" (dari '{old}')" if old else "")

    def on_leave(self, session, msg):
        room = self.rooms.leave(session.username)
        if not room:
            session.send({"type": "error", "text": "Anda tidak sedang berada di room."})
            return
        self.broadcast(room, {"type": "system", "room": room, "time": now(), "ts": time.time(),
                              "text": f"{session.username} keluar dari room."})
        session.send({"type": "left", "room": room})
        logger.info("%s keluar dari room '%s'", session.username, room)

    def on_msg(self, session, msg):
        start = time.perf_counter()
        text = str(msg.get("text", "")).strip()
        room = self.rooms.room_of(session.username)
        if not room:
            session.send({"type": "error", "text": "Gabung ke room dulu: /join nama_room"})
            return
        if not text:
            session.send({"type": "error", "text": "Pesan tidak boleh kosong."})
            return
        if len(text) > config.MAX_MESSAGE_LENGTH:
            session.send({"type": "error",
                          "text": f"Pesan terlalu panjang (maksimal {config.MAX_MESSAGE_LENGTH} karakter)."})
            return
        payload = {"type": "chat", "room": room, "sender": session.username, "text": text, "time": now(), "ts": time.time()}
        self.broadcast(room, payload, exclude=session.username)
        session.send(dict(payload, own=True, msg_id=msg.get("msg_id")))
        elapsed = (time.perf_counter() - start) * 1000
        self.monitor.record_response(elapsed)
        preview = text if len(text) <= 80 else text[:77] + "..."
        logger.info("Pesan [%s] %s: %s (%.2f ms)", room, session.username, preview, elapsed)

    def on_users(self, session, msg):
        room = self.rooms.room_of(session.username)
        if not room:
            session.send({"type": "error", "text": "Anda belum berada di room."})
            return
        session.send({"type": "users", "room": room, "users": self.rooms.members(room)})

    def room_info(self, room, welcome):
        return dict(self.materials.info_for(room), type="room_info", room=room, welcome=welcome)

    def on_materials(self, session, msg):
        room = self.rooms.room_of(session.username)
        if not room:
            session.send({"type": "error", "text": "Gabung ke room dulu untuk melihat materi."})
            return
        session.send(self.room_info(room, welcome=False))

    def on_stats(self, session, msg):
        session.send(dict(self.monitor.snapshot(), type="stats"))

    def on_files(self, session, msg):
        session.send({"type": "files", "files": self.files.list_files()})

    def on_file_upload(self, session, msg):
        room = self.rooms.room_of(session.username)
        if not room:
            session.send({"type": "error", "text": "Gabung ke room dulu sebelum mengirim file."})
            return
        error, info = self.files.save(msg.get("filename"), msg.get("size"), msg.get("sha256"), msg.get("data"))
        if error:
            logger.warning("File ditolak dari %s (%s): %s", session.username, msg.get("filename"), error)
            session.send({"type": "error", "text": error})
            return
        session.send({"type": "file_saved", "filename": info["name"], "size": info["size"],
                      "sha256": info["sha256"]})
        self.broadcast(room, {"type": "system", "room": room, "time": now(), "ts": time.time(),
                              "text": f"{session.username} mengirim file '{info['name']}' "
                                      f"({format_size(info['size'])}). Unduh dengan /get {info['name']}"},
                       exclude=session.username)
        logger.info("File dikirim: '%s' (%s) oleh %s di room '%s' | SHA-256 %s",
                    info["name"], format_size(info["size"]), session.username, room, info["sha256"][:16])

    def on_get_file(self, session, msg):
        error, info = self.files.load(msg.get("filename"))
        if error:
            logger.warning("Unduhan gagal oleh %s: %s", session.username, error)
            session.send({"type": "error", "text": error})
            return
        session.send({"type": "file_data", "filename": info["name"], "size": info["size"],
                      "sha256": info["sha256"], "data": info["data"]})
        logger.info("File diunduh: '%s' (%s) oleh %s", info["name"], format_size(info["size"]), session.username)


    # ---------- perintah admin ----------
    @staticmethod
    def parse_rules(value):
        """Terima list atau teks bertingkat baris; kembalikan maksimal MAX_RULES aturan (<= 200 karakter)."""
        if isinstance(value, str):
            value = value.splitlines()
        if not isinstance(value, list):
            return []
        rules = [str(r).strip()[:200] for r in value if isinstance(r, str) and r.strip()]
        return rules[:config.MAX_RULES]

    def push_rooms(self):
        """Kirim daftar room terbaru ke semua pengguna biasa."""
        with self.lock:
            targets = [s for s in self.sessions.values() if not s.is_admin]
        rooms = self.rooms.list_rooms()
        for target in targets:
            target.send({"type": "rooms", "rooms": rooms, "current": self.rooms.room_of(target.username)})

    def admin_snapshot(self):
        rooms = []
        for entry in self.rooms.list_rooms():
            info = self.materials.info_for(entry["name"])
            rooms.append({"name": entry["name"], "count": entry["count"],
                          "members": self.rooms.members(entry["name"]),
                          "description": info["description"], "rules": info["rules"]})
        with self.lock:
            sessions = list(self.sessions.values())
        users = [{"username": s.username, "room": self.rooms.room_of(s.username), "admin": s.is_admin}
                 for s in sorted(sessions, key=lambda x: x.username.lower())]
        return {"type": "admin_state", "rooms": rooms, "users": users,
                "max_rooms": config.MAX_ROOMS, "max_name": config.MAX_ROOM_NAME}

    def admin_done(self, session, text, save_error=None):
        if save_error:
            text += " (peringatan: perubahan belum tersimpan ke file, hanya berlaku sampai server restart)"
        session.send({"type": "admin_ok", "text": text})
        session.send(self.admin_snapshot())

    def on_admin_state(self, session, msg):
        session.send(self.admin_snapshot())

    def on_admin_add_room(self, session, msg):
        name = str(msg.get("name", "")).strip().lower()
        if not ROOM_RE.match(name):
            session.send({"type": "error",
                          "text": f"Nama room 1-{config.MAX_ROOM_NAME} karakter: huruf kecil, angka, '_' atau '-'."})
            return
        description = str(msg.get("description", "")).strip()[:400]
        with self.admin_lock:
            if len(self.rooms.names()) >= config.MAX_ROOMS:
                session.send({"type": "error", "text": f"Jumlah room maksimal {config.MAX_ROOMS}."})
                return
            if not self.rooms.add(name):
                session.send({"type": "error", "text": f"Room '{name}' sudah ada."})
                return
            save_error = self.materials.set_room(name, description, self.parse_rules(msg.get("rules")))
        logger.info("ADMIN %s menambah room '%s'", session.username, name)
        self.push_rooms()
        self.admin_done(session, f"Room '{name}' dibuat.", save_error)

    def on_admin_edit_room(self, session, msg):
        room = str(msg.get("room", "")).strip().lower()
        new_name = str(msg.get("new_name") or room).strip().lower()
        if not ROOM_RE.match(new_name):
            session.send({"type": "error",
                          "text": f"Nama room 1-{config.MAX_ROOM_NAME} karakter: huruf kecil, angka, '_' atau '-'."})
            return
        with self.admin_lock:
            if not self.rooms.exists(room):
                session.send({"type": "error", "text": f"Room '{room}' tidak ditemukan."})
                return
            renamed = new_name != room
            if renamed and not self.rooms.rename(room, new_name):
                session.send({"type": "error", "text": f"Room '{new_name}' sudah ada."})
                return
            if renamed:
                self.materials.rename_room(room, new_name)
            current = self.materials.info_for(new_name)
            description = str(msg["description"]).strip()[:400] if "description" in msg else current["description"]
            rules = self.parse_rules(msg["rules"]) if "rules" in msg else current["rules"]
            save_error = self.materials.set_room(new_name, description, rules)
        if renamed:
            self.broadcast(new_name, {"type": "room_renamed", "old": room, "room": new_name})
            self.broadcast(new_name, {"type": "system", "room": new_name, "time": now(), "ts": time.time(),
                                      "text": f"Admin mengganti nama room '{room}' menjadi '{new_name}'."})
        self.broadcast(new_name, self.room_info(new_name, welcome=False))
        logger.info("ADMIN %s mengedit room '%s'%s", session.username, room, f" -> '{new_name}'" if renamed else "")
        self.push_rooms()
        self.admin_done(session, f"Room '{new_name}' diperbarui.", save_error)

    def on_admin_delete_room(self, session, msg):
        room = str(msg.get("room", "")).strip().lower()
        with self.admin_lock:
            members = self.rooms.delete(room)
            if members is None:
                session.send({"type": "error", "text": f"Room '{room}' tidak ditemukan."})
                return
            save_error = self.materials.delete_room(room)
        for name in members:
            with self.lock:
                target = self.sessions.get(name.lower())
            if target:
                target.send({"type": "left", "room": room, "deleted": True,
                             "text": f"Room '{room}' dihapus oleh admin."})
        logger.info("ADMIN %s menghapus room '%s' (%d anggota dikeluarkan dari room)",
                    session.username, room, len(members))
        self.push_rooms()
        self.admin_done(session, f"Room '{room}' dihapus.", save_error)

    def on_admin_kick(self, session, msg):
        name = str(msg.get("username", "")).strip()
        with self.lock:
            target = self.sessions.get(name.lower())
        if target is None:
            session.send({"type": "error", "text": f"User '{name}' tidak ditemukan."})
            return
        if target.is_admin:
            session.send({"type": "error", "text": "Akun admin tidak bisa dikeluarkan."})
            return
        room = self.rooms.leave(target.username)
        if room:
            self.broadcast(room, {"type": "system", "room": room, "time": now(), "ts": time.time(),
                                  "text": f"{target.username} dikeluarkan oleh admin."})
        target.send({"type": "kicked", "text": "Anda dikeluarkan dari server oleh admin."})
        logger.info("ADMIN %s mengeluarkan %s", session.username, target.label)
        self.disconnect(target)
        self.push_rooms()
        self.admin_done(session, f"User '{target.username}' dikeluarkan.")


def now():
    return time.strftime("%H:%M:%S")


def main():
    parser = argparse.ArgumentParser(description="Multi-Room Chat & File Sharing Server")
    parser.add_argument("--host", default=config.SERVER_HOST, help="alamat bind (default 0.0.0.0)")
    parser.add_argument("--port", type=int, default=config.SERVER_PORT, help="port (default 5000)")
    args = parser.parse_args()
    setup_logging()
    ChatServer(args.host, args.port).start()


if __name__ == "__main__":
    main()
