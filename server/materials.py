import json
import logging
import os
import threading

from protocol import safe_filename

logger = logging.getLogger("chat_server")


def _text(value, limit):
    return value.strip()[:limit] if isinstance(value, str) and value.strip() else ""


class MaterialStore:
    """Membaca materials.json: sambutan, aturan, dan materi (link/file) tiap room."""

    def __init__(self, path, files_dir):
        self.path = path
        self.files_dir = files_dir
        self._lock = threading.Lock()
        self._data = {}
        self._raw = {}
        self.persisted = False  # True jika file berhasil dibaca (daftar room mengikuti isi file)
        self.load()

    def load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                raw = json.load(f)
        except FileNotFoundError:
            msg = f"{os.path.basename(self.path)} tidak ditemukan, room tanpa materi"
            logger.warning(msg)
            return msg
        except (OSError, ValueError) as exc:
            msg = f"Gagal membaca materi ({exc}); data lama dipertahankan"
            logger.error(msg)
            return msg
        if not isinstance(raw, dict):
            msg = "Format materials.json tidak valid; data lama dipertahankan"
            logger.error(msg)
            return msg
        raw = {str(k).lower(): v for k, v in raw.items() if isinstance(v, dict)}
        data = {room: self._parse_room(room, entry) for room, entry in raw.items()}
        with self._lock:
            self._raw = raw
            self._data = data
            self.persisted = True
        total = sum(len(v["materials"]) for v in data.values())
        msg = f"Materi dimuat: {len(data)} room, {total} item"
        logger.info(msg)
        return msg

    @staticmethod
    def _parse_room(room, entry):
        rules = [_text(r, 200) for r in entry.get("rules", []) if _text(r, 200)] \
            if isinstance(entry.get("rules"), list) else []
        items = []
        raw_items = entry.get("materials") if isinstance(entry.get("materials"), list) else []
        for item in raw_items:
            if not isinstance(item, dict) or not _text(item.get("title"), 100):
                logger.warning("Materi room '%s' dilewati: butuh 'title'", room)
                continue
            parsed = {"title": _text(item["title"], 100), "note": _text(item.get("note"), 200)}
            url = _text(item.get("url"), 500)
            if url:
                if not url.lower().startswith(("http://", "https://")):
                    logger.warning("Materi '%s' dilewati: URL harus http/https", parsed["title"])
                    continue
                parsed.update(kind="link", url=url)
            elif safe_filename(item.get("file")):
                parsed.update(kind="file", filename=safe_filename(item.get("file")))
            else:
                logger.warning("Materi '%s' dilewati: butuh 'url' atau 'file'", parsed["title"])
                continue
            items.append(parsed)
        return {"description": _text(entry.get("description"), 400), "rules": rules, "materials": items}

    def info_for(self, room):
        with self._lock:
            entry = self._data.get(room.lower(), {"description": "", "rules": [], "materials": []})
        materials = []
        for item in entry["materials"]:
            if item["kind"] == "file":
                path = os.path.join(self.files_dir, item["filename"])
                if not os.path.isfile(path):
                    continue
                item = dict(item, size=os.path.getsize(path))
            materials.append(dict(item))
        return {"description": entry["description"], "rules": list(entry["rules"]), "materials": materials}

    # ---------- pengelolaan room oleh admin (disimpan ke materials.json) ----------
    def room_names(self):
        with self._lock:
            return list(self._raw)

    def set_room(self, room, description, rules):
        """Buat room baru atau ubah deskripsi/aturannya (materi lama dipertahankan)."""
        room = room.lower()
        with self._lock:
            entry = dict(self._raw.get(room, {}))
            entry["description"] = description
            entry["rules"] = list(rules)
            entry.setdefault("materials", [])
            self._raw[room] = entry
            self._data[room] = self._parse_room(room, entry)
        return self._save()

    def rename_room(self, old, new):
        old, new = old.lower(), new.lower()
        with self._lock:
            if old in self._raw:
                self._raw = {(new if k == old else k): v for k, v in self._raw.items()}
                self._data = {(new if k == old else k): v for k, v in self._data.items()}
        return self._save()

    def delete_room(self, room):
        room = room.lower()
        with self._lock:
            self._raw.pop(room, None)
            self._data.pop(room, None)
        return self._save()

    def _save(self):
        """Tulis materials.json secara atomik. Mengembalikan pesan error, atau None jika sukses."""
        with self._lock:
            snapshot = json.dumps(self._raw, ensure_ascii=False, indent=2)
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(snapshot + "\n")
            os.replace(tmp, self.path)
        except OSError as exc:
            msg = f"Gagal menyimpan {os.path.basename(self.path)}: {exc}"
            logger.error(msg)
            return msg
        self.persisted = True
        return None
