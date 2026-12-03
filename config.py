import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FILES_DIR = os.path.join(BASE_DIR, "files")
LOGS_DIR = os.path.join(BASE_DIR, "logs")
DOWNLOADS_DIR = os.path.join(BASE_DIR, "downloads")
MATERIALS_FILE = os.environ.get("CHAT_MATERIALS_FILE") or os.path.join(BASE_DIR, "materials.json")

SERVER_HOST = "0.0.0.0"
SERVER_PORT = 5000
CLIENT_DEFAULT_HOST = "127.0.0.1"

MAX_CLIENTS = 10
ROOMS = ["umum", "belajar", "santai"]

MAX_FILE_SIZE = 2 * 1024 * 1024
MAX_MESSAGE_LENGTH = 1000
MAX_FRAME_SIZE = 4 * 1024 * 1024

MONITOR_INTERVAL = 30

# Akun admin: login lewat website dengan username ini + password.
# Ganti password lewat environment variable CHAT_ADMIN_PASSWORD (disarankan) atau ubah nilai default di bawah.
ADMIN_USERNAME = "userpemjargacor"
DEFAULT_ADMIN_PASSWORD = "admin123"
ADMIN_PASSWORD = os.environ.get("CHAT_ADMIN_PASSWORD") or DEFAULT_ADMIN_PASSWORD
MAX_ROOMS = 20
MAX_ROOM_NAME = 20
MAX_RULES = 10
#hi