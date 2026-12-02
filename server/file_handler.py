import base64
import binascii
import hashlib
import os
import threading

from protocol import safe_filename, save_unique


class FileHandler:
    def __init__(self, files_dir, max_size):
        self.files_dir = files_dir
        self.max_size = max_size
        self._lock = threading.Lock()
        os.makedirs(self.files_dir, exist_ok=True)

    def save(self, filename, declared_size, sha256_hex, data_b64):
        """Return (error, info). error None jika berhasil."""
        name = safe_filename(filename)
        if name is None:
            return "Nama file tidak valid", None
        if not isinstance(declared_size, int) or declared_size <= 0:
            return "Ukuran file tidak valid", None
        if declared_size > self.max_size:
            return f"File melebihi batas {self.max_size // (1024 * 1024)} MB", None
        if not isinstance(sha256_hex, str) or len(sha256_hex) != 64:
            return "Checksum SHA-256 tidak valid", None
        if not isinstance(data_b64, str) or len(data_b64) > ((self.max_size + 2) // 3) * 4 + 4:
            return "Data file tidak valid atau terlalu besar", None
        try:
            data = base64.b64decode(data_b64, validate=True)
        except (binascii.Error, ValueError):
            return "Data file rusak (base64 tidak valid)", None
        if len(data) != declared_size:
            return "Ukuran data tidak sesuai dengan yang dideklarasikan", None
        if len(data) > self.max_size:
            return f"File melebihi batas {self.max_size // (1024 * 1024)} MB", None
        actual = hashlib.sha256(data).hexdigest()
        if actual != sha256_hex.lower():
            return "Pemeriksaan SHA-256 gagal, file rusak saat transfer", None
        try:
            with self._lock:
                final_name = save_unique(self.files_dir, name, data)
        except OSError as exc:
            return f"Gagal menyimpan file di server: {exc}", None
        return None, {"name": final_name, "size": len(data), "sha256": actual}

    def list_files(self):
        with self._lock:
            result = []
            for entry in sorted(os.listdir(self.files_dir)):
                path = os.path.join(self.files_dir, entry)
                if not entry.startswith(".") and os.path.isfile(path):
                    result.append({"name": entry, "size": os.path.getsize(path)})
            return result

    def load(self, filename):
        """Return (error, info) dengan info berisi data base64 dan sha256."""
        name = safe_filename(filename)
        if name is None:
            return "Nama file tidak valid", None
        path = os.path.join(self.files_dir, name)
        with self._lock:
            if not os.path.isfile(path):
                return f"File '{name}' tidak ditemukan. Gunakan /files", None
            try:
                with open(path, "rb") as f:
                    data = f.read()
            except OSError as exc:
                return f"Gagal membaca file: {exc}", None
        return None, {
            "name": name,
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "data": base64.b64encode(data).decode("ascii"),
        }
