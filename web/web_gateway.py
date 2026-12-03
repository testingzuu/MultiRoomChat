import argparse
import base64
import hashlib
import json
import os
import queue
import secrets
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from protocol import (BadMessage, ConnectionClosed, FrameError, recv_message,
                      send_message)

WEB_DIR = os.path.dirname(os.path.abspath(__file__))
GRACE_SECONDS = 6
ALLOWED_COMMANDS = {
    "rooms": [], "join": ["room"], "leave": [], "msg": ["text", "msg_id"],
    "users": [], "files": [], "stats": [], "materials": [],
}
# Perintah admin: tetap divalidasi ulang di chat server, di sini hanya diteruskan untuk sesi admin.
ADMIN_COMMANDS = {
    "admin_state": [], "admin_add_room": ["name", "description", "rules"],
    "admin_edit_room": ["room", "new_name", "description", "rules"],
    "admin_delete_room": ["room"], "admin_kick": ["username"],
}

TCP_HOST = config.CLIENT_DEFAULT_HOST
TCP_PORT = config.SERVER_PORT
SESSIONS = {}
SESSIONS_LOCK = threading.Lock()


class WebSession:
    """Satu tab browser = satu koneksi TCP ke chat server."""

    def __init__(self, sid, sock, welcome):
        self.sid = sid
        self.sock = sock
        self.username = welcome["username"]
        self.is_admin = bool(welcome.get("admin"))
        self.max_file_size = welcome.get("max_file_size", config.MAX_FILE_SIZE)
        self.rooms = welcome.get("rooms", [])
        self.room = None
        self.events = queue.Queue()
        self.send_lock = threading.Lock()
        self.state_lock = threading.Lock()
        self.dl_lock = threading.Lock()
        self.dl_queue = queue.Queue()
        self.dl_waiting = False
        self.listeners = 0
        self.closed = False
        threading.Thread(target=self.reader, daemon=True).start()

    def send(self, message):
        try:
            with self.send_lock:
                send_message(self.sock, message)
        except (OSError, FrameError):
            self.close()
            raise

    def reader(self):
        try:
            while not self.closed:
                try:
                    msg = recv_message(self.sock)
                except BadMessage:
                    continue
                kind = msg.get("type")
                if kind == "joined":
                    self.room = msg.get("room")
                elif kind == "left":
                    self.room = None
                elif kind == "room_renamed" and self.room == msg.get("old"):
                    self.room = msg.get("room")
                if kind == "file_data" or (kind == "error" and self.dl_waiting):
                    self.dl_queue.put(msg)
                    continue
                self.events.put(msg)
        except (ConnectionClosed, FrameError, OSError):
            pass
        finally:
            self.events.put({"type": "disconnected", "text": "Koneksi ke chat server terputus."})
            self.close()

    def attach(self):
        with self.state_lock:
            self.listeners += 1

    def detach(self):
        with self.state_lock:
            self.listeners -= 1
            orphan = self.listeners <= 0
        if orphan:
            timer = threading.Timer(GRACE_SECONDS, self.close_if_orphan)
            timer.daemon = True
            timer.start()

    def close_if_orphan(self):
        with self.state_lock:
            orphan = self.listeners <= 0
        if orphan:
            self.close()

    def close(self):
        with self.state_lock:
            if self.closed:
                return
            self.closed = True
        try:
            with self.send_lock:
                send_message(self.sock, {"type": "quit"})
        except (OSError, FrameError):
            pass
        for action in (lambda: self.sock.shutdown(socket.SHUT_RDWR), self.sock.close):
            try:
                action()
            except OSError:
                pass
        with SESSIONS_LOCK:
            SESSIONS.pop(self.sid, None)


class ConnectError(Exception):
    def __init__(self, status, text, code=None):
        super().__init__(text)
        self.status = status
        self.text = text
        self.code = code


def open_session(username, password=None):
    try:
        sock = socket.create_connection((TCP_HOST, TCP_PORT), timeout=5)
    except OSError:
        raise ConnectError(502, f"Chat server TCP di {TCP_HOST}:{TCP_PORT} belum berjalan.")
    try:
        sock.settimeout(10)
        hello = {"type": "hello", "username": username}
        if password:
            hello["password"] = password
        send_message(sock, hello)
        reply = recv_message(sock)
        if reply.get("type") != "welcome":
            status = 401 if reply.get("code") == "auth" else 409
            raise ConnectError(status, reply.get("text", "Login ditolak."), reply.get("code"))
        sock.settimeout(None)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    except ConnectError:
        sock.close()
        raise
    except (OSError, ConnectionClosed, FrameError, BadMessage) as exc:
        sock.close()
        raise ConnectError(502, f"Gagal berkomunikasi dengan chat server: {exc}")
    sid = secrets.token_urlsafe(16)
    session = WebSession(sid, sock, reply)
    with SESSIONS_LOCK:
        SESSIONS[sid] = session
    return session


def get_session(sid):
    with SESSIONS_LOCK:
        session = SESSIONS.get(sid)
    return session if session and not session.closed else None


class Handler(BaseHTTPRequestHandler):
    server_version = "ChatGateway/1.0"

    def log_message(self, fmt, *args):
        pass

    # ---------- util ----------
    def reply_json(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > 65536:
            return None
        try:
            data = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    def session_or_404(self, sid):
        session = get_session(sid or "")
        if not session:
            self.reply_json(404, {"error": "Sesi tidak ditemukan atau sudah berakhir."})
        return session

    # ---------- GET ----------
    def do_GET(self):
        url = urlparse(self.path)
        query = parse_qs(url.query)
        first = lambda k: (query.get(k) or [""])[0]
        try:
            if url.path in ("/", "/index.html"):
                self.serve_index()
            elif url.path == "/api/events":
                self.serve_events(first("sid"))
            elif url.path == "/api/download":
                self.serve_download(first("sid"), first("filename"))
            elif url.path.startswith("/fonts/"):
                self.serve_font(url.path[len("/fonts/"):])
            elif url.path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
            else:
                self.reply_json(404, {"error": "Halaman tidak ditemukan."})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def serve_index(self):
        with open(os.path.join(WEB_DIR, "index.html"), "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    FONT_TYPES = {".ttf": "font/ttf", ".otf": "font/otf", ".woff": "font/woff", ".woff2": "font/woff2"}

    def serve_font(self, name):
        """Layani file font dari web/fonts/ (nama file saja, tanpa subfolder)."""
        name = os.path.basename(name)
        ext = os.path.splitext(name)[1].lower()
        path = os.path.join(WEB_DIR, "fonts", name)
        if ext not in self.FONT_TYPES or not os.path.isfile(path):
            self.reply_json(404, {"error": "Font tidak ditemukan."})
            return
        with open(path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", self.FONT_TYPES[ext])
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "public, max-age=86400")
        self.end_headers()
        self.wfile.write(body)

    def serve_events(self, sid):
        session = self.session_or_404(sid)
        if not session:
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        session.attach()
        try:
            self.wfile.write(b"retry: 2000\n\n")
            self.wfile.flush()
            while True:
                try:
                    msg = session.events.get(timeout=15)
                except queue.Empty:
                    if session.closed:
                        break
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                self.wfile.write(b"data: " + json.dumps(msg, ensure_ascii=False).encode("utf-8") + b"\n\n")
                self.wfile.flush()
                if msg.get("type") == "disconnected":
                    break
        except OSError:
            pass
        finally:
            session.detach()

    def serve_download(self, sid, filename):
        session = self.session_or_404(sid)
        if not session:
            return
        if not filename:
            self.reply_json(400, {"error": "Nama file kosong."})
            return
        with session.dl_lock:
            while not session.dl_queue.empty():
                session.dl_queue.get_nowait()
            session.dl_waiting = True
            try:
                session.send({"type": "get_file", "filename": filename})
                msg = session.dl_queue.get(timeout=20)
            except queue.Empty:
                self.reply_json(504, {"error": "Server tidak merespons unduhan."})
                return
            except (OSError, FrameError):
                self.reply_json(502, {"error": "Koneksi ke chat server terputus."})
                return
            finally:
                session.dl_waiting = False
        if msg.get("type") == "error":
            self.reply_json(404, {"error": msg.get("text", "File tidak dapat diunduh.")})
            return
        try:
            data = base64.b64decode(msg["data"], validate=True)
        except (ValueError, KeyError):
            self.reply_json(502, {"error": "Data file dari server rusak."})
            return
        digest = hashlib.sha256(data).hexdigest()
        if digest != msg.get("sha256"):
            self.reply_json(502, {"error": "Pemeriksaan SHA-256 gagal, file dibuang."})
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(msg['filename'])}")
        self.send_header("X-SHA256", digest)
        self.send_header("Access-Control-Expose-Headers", "X-SHA256")
        self.end_headers()
        self.wfile.write(data)

    # ---------- POST ----------
    def do_POST(self):
        url = urlparse(self.path)
        try:
            if url.path == "/api/connect":
                self.api_connect()
            elif url.path == "/api/command":
                self.api_command()
            elif url.path == "/api/upload":
                self.api_upload(parse_qs(url.query))
            else:
                self.reply_json(404, {"error": "Endpoint tidak ditemukan."})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def api_connect(self):
        body = self.read_json()
        if body is None:
            self.reply_json(400, {"error": "Permintaan tidak valid."})
            return
        resumed = get_session(str(body.get("resume", "")))
        if resumed:
            session = resumed
        else:
            try:
                password = body.get("password")
                session = open_session(str(body.get("username", "")).strip(),
                                       password if isinstance(password, str) else None)
            except ConnectError as exc:
                self.reply_json(exc.status, {"error": exc.text, "code": exc.code})
                return
        self.reply_json(200, {"sid": session.sid, "username": session.username, "admin": session.is_admin,
                              "room": session.room,
                              "rooms": session.rooms, "max_file_size": session.max_file_size})

    def api_command(self):
        body = self.read_json()
        if body is None:
            self.reply_json(400, {"error": "Permintaan tidak valid."})
            return
        session = self.session_or_404(str(body.get("sid", "")))
        if not session:
            return
        kind = body.get("type")
        if kind == "quit":
            session.close()
            self.reply_json(200, {"ok": True})
            return
        fields = ALLOWED_COMMANDS.get(kind)
        if fields is None and kind in ADMIN_COMMANDS:
            if not session.is_admin:
                self.reply_json(403, {"error": "Perintah ini hanya untuk admin."})
                return
            fields = ADMIN_COMMANDS[kind]
        if fields is None:
            self.reply_json(400, {"error": "Perintah tidak dikenal."})
            return
        message = {"type": kind}
        for key in fields:
            if key in body:
                message[key] = body[key]
        try:
            session.send(message)
        except (OSError, FrameError):
            self.reply_json(502, {"error": "Koneksi ke chat server terputus."})
            return
        self.reply_json(200, {"ok": True})

    def api_upload(self, query):
        session = self.session_or_404((query.get("sid") or [""])[0])
        if not session:
            return
        filename = (query.get("filename") or [""])[0]
        length = int(self.headers.get("Content-Length") or 0)
        if not session.room:
            self.reply_json(400, {"error": "Gabung ke room dulu sebelum mengirim file."})
            return
        if length <= 0:
            self.reply_json(400, {"error": "File kosong tidak dapat dikirim."})
            return
        if length > session.max_file_size:
            self.reply_json(413, {"error": "File melebihi batas 2 MB."})
            return
        data = self.rfile.read(length)
        if len(data) != length:
            self.reply_json(400, {"error": "Data file tidak lengkap."})
            return
        try:
            session.send({"type": "file_upload", "filename": filename, "size": len(data),
                          "sha256": hashlib.sha256(data).hexdigest(),
                          "data": base64.b64encode(data).decode("ascii")})
        except (OSError, FrameError):
            self.reply_json(502, {"error": "Koneksi ke chat server terputus."})
            return
        self.reply_json(200, {"ok": True})


def main():
    global TCP_HOST, TCP_PORT
    parser = argparse.ArgumentParser(description="Web gateway untuk Multi-Room Chat & File Sharing")
    parser.add_argument("--bind", default="127.0.0.1", help="alamat web (default 127.0.0.1; 0.0.0.0 untuk LAN)")
    parser.add_argument("--web-port", type=int, default=8000, help="port website (default 8000)")
    parser.add_argument("--tcp-host", default=config.CLIENT_DEFAULT_HOST, help="IP chat server TCP")
    parser.add_argument("--tcp-port", type=int, default=config.SERVER_PORT, help="port chat server TCP")
    args = parser.parse_args()
    TCP_HOST, TCP_PORT = args.tcp_host, args.tcp_port
    try:
        httpd = ThreadingHTTPServer((args.bind, args.web_port), Handler)
    except OSError as exc:
        print(f"[!] Tidak bisa membuka {args.bind}:{args.web_port} -> {exc}")
        return
    httpd.daemon_threads = True
    print("=" * 62)
    print(" WEB GATEWAY - MULTI-ROOM CHAT & FILE SHARING")
    print("=" * 62)
    print(f" Buka di browser : http://localhost:{args.web_port}")
    print(f" Chat server TCP : {TCP_HOST}:{TCP_PORT} (jalankan server.py lebih dulu)")
    print(" Tekan Ctrl+C untuk berhenti")
    print("=" * 62)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nGateway dihentikan.")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
