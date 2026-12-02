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
        data = {}
        for room, entry in raw.items():
            if isinstance(entry, dict):
                data[str(room).lower()] = self._parse_room(str(room), entry)
        with self._lock:
            self._data = data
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
