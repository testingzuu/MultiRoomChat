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
