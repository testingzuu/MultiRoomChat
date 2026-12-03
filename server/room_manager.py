import threading


class RoomManager:
    def __init__(self, room_names):
        self._rooms = {name.lower(): set() for name in room_names}
        self._user_room = {}
        self._lock = threading.RLock()

    def list_rooms(self):
        with self._lock:
            return [{"name": n, "count": len(m)} for n, m in self._rooms.items()]

    def exists(self, room):
        return room in self._rooms

    def room_of(self, username):
        with self._lock:
            return self._user_room.get(username)

    def members(self, room):
        with self._lock:
            return sorted(self._rooms.get(room, ()))

    def join(self, username, room):
        """Return (error, room_lama). error None jika berhasil."""
        with self._lock:
            if room not in self._rooms:
                names = ", ".join(self._rooms)
                return f"Room '{room}' tidak ada. Pilihan: {names}", None
            old = self._user_room.get(username)
            if old == room:
                return f"Anda sudah berada di room '{room}'", None
            if old:
                self._rooms[old].discard(username)
            self._rooms[room].add(username)
            self._user_room[username] = room
            return None, old

    def leave(self, username):
        """Return nama room yang ditinggalkan, atau None."""
        with self._lock:
            room = self._user_room.pop(username, None)
            if room:
                self._rooms[room].discard(username)
            return room

    # ---------- pengelolaan room oleh admin ----------
    def names(self):
        with self._lock:
            return list(self._rooms)

    def add(self, name):
        """True jika room baru dibuat, False jika namanya sudah ada."""
        with self._lock:
            if name in self._rooms:
                return False
            self._rooms[name] = set()
            return True

    def rename(self, old, new):
        """Ganti nama room (anggota ikut pindah, urutan daftar dipertahankan)."""
        with self._lock:
            if old not in self._rooms or new in self._rooms:
                return False
            self._rooms = {(new if k == old else k): v for k, v in self._rooms.items()}
            for user in self._rooms[new]:
                self._user_room[user] = new
            return True

    def delete(self, name):
        """Hapus room. Mengembalikan daftar anggota yang ikut keluar, atau None jika tidak ada."""
        with self._lock:
            members = self._rooms.pop(name, None)
            if members is None:
                return None
            for user in members:
                self._user_room.pop(user, None)
            return sorted(members)
