import json
import os
import re
import struct

from config import MAX_FRAME_SIZE

HEADER = struct.Struct(">I")


class ConnectionClosed(Exception):
    """Koneksi ditutup oleh pihak lawan."""


class FrameError(Exception):
    """Header/ukuran frame tidak valid, koneksi tidak bisa dilanjutkan."""


class BadMessage(Exception):
    """Isi frame bukan JSON yang valid, koneksi masih bisa dilanjutkan."""


def send_message(sock, message):
    payload = json.dumps(message, ensure_ascii=False).encode("utf-8")
    if len(payload) > MAX_FRAME_SIZE:
        raise FrameError("Pesan terlalu besar untuk dikirim")
    sock.sendall(HEADER.pack(len(payload)) + payload)


def recv_exact(sock, size):
    chunks = []
    remaining = size
    while remaining > 0:
        chunk = sock.recv(min(remaining, 65536))
        if not chunk:
            raise ConnectionClosed("Koneksi ditutup")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def recv_message(sock):
    header = recv_exact(sock, HEADER.size)
    (length,) = HEADER.unpack(header)
    if length == 0 or length > MAX_FRAME_SIZE:
        raise FrameError(f"Panjang frame tidak valid: {length}")
    payload = recv_exact(sock, length)
    try:
        message = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise BadMessage("Isi pesan bukan JSON yang valid")
    if not isinstance(message, dict) or "type" not in message:
        raise BadMessage("Pesan tidak memiliki field 'type'")
    return message


_RESERVED = {"CON", "PRN", "AUX", "NUL"}
_RESERVED |= {f"COM{i}" for i in range(1, 10)}
_RESERVED |= {f"LPT{i}" for i in range(1, 10)}
_DISALLOWED = re.compile(r"[^A-Za-z0-9._\-() ]")


def safe_filename(name):
    """Bersihkan nama file dari path dan karakter berbahaya. None jika tidak valid."""
    if not isinstance(name, str):
        return None
    name = name.replace("\\", "/").split("/")[-1].strip()
    name = _DISALLOWED.sub("_", name).strip(" .")
    if not name:
        return None
    if len(name) > 100:
        stem, ext = os.path.splitext(name)
        name = stem[: 100 - len(ext)] + ext
    if os.path.splitext(name)[0].upper() in _RESERVED:
        name = "_" + name
    return name


def save_unique(directory, name, data):
    """Simpan data tanpa menimpa file lama. Mengembalikan nama file akhir."""
    os.makedirs(directory, exist_ok=True)
    stem, ext = os.path.splitext(name)
    candidate = name
    counter = 0
    while True:
        path = os.path.join(directory, candidate)
        try:
            with open(path, "xb") as f:
                f.write(data)
            return candidate
        except FileExistsError:
            counter += 1
            candidate = f"{stem}_{counter}{ext}"
        except OSError:
            if os.path.exists(path):
                try:
                    os.remove(path)
                except OSError:
                    pass
            raise


def format_size(num_bytes):
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.2f} MB"
