# High-Performance Multi-Room Chat & File Sharing Server

Proyek Pemrograman Jaringan, Kelompok 1 (Zukovski Tangguh Dirgantara, Emiratdy Pangkuan, Azkafalah Cendikia Suryatmaja). Dosen pengampu: Heri Priyanto, ST., MT.

Aplikasi chat client-server berbasis Python, TCP Socket, dan Threading, dengan antarmuka **website lokal** (`http://localhost:8000`). Mendukung 2-5 pengguna, 3 room (`umum`, `belajar`, `santai`), berbagi file maksimal 2 MB, logging, dan monitoring CPU/RAM.

> Catatan: PRD awal menyebut antarmuka CLI. Antarmuka utama sekarang website; client CLI (`client/client.py`) tetap ada sebagai opsi. Sebaiknya PRD/laporan disesuaikan atau dikonfirmasi ke dosen.

## Arsitektur
```
Browser (HTML/JS) --HTTP + SSE--> Web Gateway --TCP Socket + JSON (length-prefixed)--> Chat Server
   (tab = 1 client)               web_gateway.py                                      server.py (thread per client)
```
Inti jaringan (TCP Socket, Threading, framing 4 byte, room, file, SHA-256) tetap di `server/server.py`. Web Gateway hanya menjadi "client TCP" untuk setiap tab browser, memakai `protocol.py` yang sama dengan client CLI. Setiap tab dihitung satu client (maksimal 5).

## Kebutuhan Sistem
- Windows 10/11 (juga jalan di Linux/macOS), Python 3.9+
- Browser modern (Chrome, Edge, Firefox)
- Library: `psutil` saja. Website memakai library bawaan Python (`http.server`), tanpa framework web.

## Instalasi
```
pip install -r requirements.txt
```
Konfigurasi default di `config.py` (port TCP 5000, 5 client, nama room, batas file 2 MB). Port website default 8000.

## Cara Menjalankan
Buka **dua terminal** (atau klik dua file `.bat`):

1. Server TCP: `python server\server.py` (atau `start_server.bat`)
2. Website: `python web\web_gateway.py` (atau `start_web.bat`)
3. Buka browser: **http://localhost:8000**, masukkan username, lalu pilih room.

Untuk uji 2-5 pengguna: buka beberapa tab/jendela browser (gunakan username berbeda; boleh juga sebagian lewat `python client\client.py`).

Opsi lanjutan:
```
python server\server.py --port 6000
python web\web_gateway.py --web-port 8080 --tcp-host 127.0.0.1 --tcp-port 6000
python web\web_gateway.py --bind 0.0.0.0        (agar komputer lain di LAN bisa membuka http://IP-SERVER:8000)
```
Jika diakses dari LAN, izinkan port 8000 di Windows Firewall. Perintah di terminal server: `help`, `status` (monitoring), `clients`, `files`, `reload` (muat ulang materi), `quit`.

## Konsep Komunitas: Materi Otomatis per Room
Setiap room berfungsi seperti channel komunitas. Begitu pengguna masuk ke sebuah room, server langsung mengirim **kartu sambutan** berisi deskripsi room, aturan, dan **materi belajar** (link atau file). Materi juga tetap tampil di panel "Materi room" selama pengguna berada di room tersebut.

Isi materi diatur di `materials.json` (tidak perlu mengubah kode):
```json
{
  "belajar": {
    "description": "Ruang belajar Pemrograman Jaringan.",
    "rules": ["Tulis pertanyaan dengan jelas."],
    "materials": [
      {"title": "Socket Programming HOWTO", "url": "https://docs.python.org/3/howto/sockets.html", "note": "Pengantar socket TCP."},
      {"title": "Modul 1 (PDF)", "file": "modul1.pdf", "note": "Salin file ke folder files/ lebih dulu."}
    ]
  }
}
```
- `url`: link materi (hanya `http://` atau `https://`; selain itu diabaikan).
- `file`: nama file yang ada di folder `files/` server; muncul dengan tombol Unduh. Jika file tidak ada, item otomatis tidak ditampilkan.
- Setelah mengedit `materials.json`, ketik `reload` di terminal server (tanpa restart). Jika JSON salah, data lama dipertahankan dan kesalahan dicatat di log.
- Link bawaan di `materials.json` hanyalah contoh referensi Pemrograman Jaringan; ganti sesuai materi dosen.

## Cara Menggunakan (Website)
- **Login**: isi username (1-20 karakter: huruf, angka, `_`, `-`).
- **Room**: klik room di panel kiri untuk masuk/pindah; "Keluar dari room" untuk keluar. Jumlah orang per room tampil otomatis.
- **Chat**: ketik pesan, tekan Enter. Waktu respons (ms) tampil di tiap pesan Anda.
- **Sambutan & materi**: saat masuk room, kartu sambutan dan daftar materi muncul otomatis; klik link untuk membuka materi di tab baru.
- **Jam pesan**: server mengirim timestamp (epoch), lalu browser menampilkannya sesuai zona waktu perangkat (mis. WIB), bukan zona waktu server.
- **Riwayat chat**: riwayat tiap room tersimpan selama sesi, jadi pindah room lalu kembali tidak menghilangkan chat sebelumnya. Riwayat dihapus saat "Keluar aplikasi" (logout) atau sesi berakhir; reload halaman tetap mempertahankannya.
- **Anggota room**: panel kiri bawah.
- **Kirim file**: tombol "Kirim file..." atau seret file ke area chat (maks 2 MB; lebih dari itu ditolak).
- **Unduh file**: panel kanan, tombol "Unduh". SHA-256 diperiksa di server dan gateway.
- **Monitoring**: panel kanan bawah menampilkan client aktif, waktu respons server, CPU, dan RAM (diperbarui tiap 5 detik).
- Reload halaman tidak memutus sesi; "Keluar aplikasi" mengakhiri sesi.

Perintah CLI (`/rooms`, `/join`, `/msg`, `/send`, `/files`, `/get`, `/users`, `/help`, `/quit`) tetap tersedia di `client/client.py`.

## Admin
Admin login lewat halaman yang sama dengan pengguna biasa. Isi username `userpemjargacor`; kolom **Password admin** akan muncul otomatis, lalu isi password-nya. Setelah berhasil, admin masuk ke **Panel Admin** (bukan ruang obrolan):
- **Tambah room**: nama (huruf kecil, angka, `_`, `-`, maks. 20 karakter), deskripsi, dan tata tertib (satu aturan per baris). Maksimal 20 room.
- **Edit room**: ganti nama, deskripsi, dan aturan. Anggota yang sedang ada di room ikut berpindah ke nama baru dan melihat deskripsi terbaru. Materi (link/file) room tidak berubah.
- **Hapus room**: seluruh anggota dikeluarkan dari room tersebut (tetap terhubung ke server) dan menerima pemberitahuan.
- **Kick**: mengeluarkan pengguna biasa dari server. Anggota room lain diberi tahu. Pengguna yang di-kick boleh login kembali; akun admin tidak bisa di-kick.

Perubahan room disimpan ke `materials.json`, jadi tetap ada setelah server restart. Daftar room saat server start mengikuti isi file itu (`ROOMS` di `config.py` hanya dipakai bila `materials.json` tidak ada atau rusak).

**Password admin**: default `admin123` (`config.py`). Ganti sebelum dipakai di jaringan bersama:
```
set CHAT_ADMIN_PASSWORD=passwordkuat        (Windows)
export CHAT_ADMIN_PASSWORD=passwordkuat     (Linux/macOS)
```
Server menampilkan peringatan di terminal jika password masih default. Username `userpemjargacor` (huruf besar/kecil apa pun) selalu memerlukan password, dan semua perintah admin diperiksa di server, bukan hanya di tampilan. Login admin hanya tersedia lewat website; client CLI tidak mendukung password admin.

## Struktur Folder
```
chat_server/
├── config.py            konstanta (port, room, batas file)
├── materials.json       sambutan, aturan, dan materi tiap room
├── protocol.py          framing 4 byte + JSON, nama file aman
├── start_server.bat     start_web.bat
├── server/              server.py, room_manager.py, file_handler.py, monitor.py, materials.py
├── web/                 web_gateway.py (HTTP + SSE ke TCP), index.html (antarmuka)
├── client/client.py     client CLI (opsional)
├── tests/               test_app.py (TCP), test_web.py (gateway), test_admin.py (admin)
├── files/   logs/       file server dan log (server.log)
└── requirements.txt
```

## Pengujian
**Otomatis**
```
python tests/test_app.py     # 36 skenario protokol TCP + materi
python tests/test_web.py     # 27 skenario website/gateway
python tests/test_admin.py   # 38 skenario admin (memakai salinan materials.json sementara)
```
Mencakup: materi otomatis saat masuk room (link http/https saja, file hilang disembunyikan, JSON rusak aman), 5 client bersamaan dan client ke-6 ditolak, username ganda, isolasi room, framing byte-per-byte, file 500 KB/1 MB/2 MB dengan SHA-256, file >2 MB ditolak, path traversal, client putus mendadak, JSON/frame rusak, waktu respons, isi log, login/chat/upload/download lewat HTTP, dan resume sesi.

**Manual (demo, Task Manager, Wireshark)**
1. Koneksi: buka 2, 3, lalu 5 tab; tab ke-6 menampilkan "Server penuh".
2. Komunitas: masuk room `belajar`; kartu sambutan dan link materi muncul otomatis. Coba juga `umum` dan `santai`.
3. Chat: dua tab di room `umum`, kirim pesan; muncul di keduanya.
4. Multi-room: tab ketiga di `belajar` tidak menerima pesan `umum`.
5. File: kirim file 500 KB, 1 MB, 2 MB; tab lain mengunduh dan membandingkan isinya. File >2 MB ditolak.
6. Logging: buka `logs/server.log`.
7. Monitoring: panel kanan di website dan perintah `status` di terminal server; bandingkan dengan Task Manager.
8. Kestabilan: tutup satu tab; server dan tab lain tetap berjalan.
9. Wireshark: capture dengan filter `tcp.port == 5000` untuk komunikasi gateway-server (JSON dengan 4 byte panjang di depan).

## Penjelasan Kode (untuk presentasi)
- **Framing (`protocol.py`)**: TCP adalah aliran byte. Tiap pesan diawali 4 byte panjang (big-endian), lalu `recv_exact()` mengulang `recv()` sampai semua byte terkumpul.
- **Threading (`server.py`)**: satu thread per client; client lambat atau putus tidak menghentikan yang lain. `Lock`/`RLock` melindungi data bersama (daftar sesi, room), dan `send_lock` per socket mencegah penulisan bersamaan.
- **Room**: `RoomManager` menyimpan anggota; `broadcast()` hanya ke anggota room itu.
- **File**: base64 dalam JSON + ukuran + SHA-256; server menolak >2 MB atau hash tidak cocok; nama file dibersihkan dan tidak menimpa file lama.
- **Materi room (`materials.py`)**: `MaterialStore` membaca `materials.json`, memvalidasi tiap item (judul wajib, URL hanya http/https, nama file dibersihkan), lalu server mengirim pesan `room_info` tepat setelah `joined`. Browser menampilkannya sebagai kartu sambutan dan panel materi.
- **Web Gateway (`web_gateway.py`)**: `ThreadingHTTPServer`. Tiap tab punya satu socket TCP ke server dan satu thread pembaca. Pesan dari server dikirim ke browser lewat Server-Sent Events (`/api/events`); aksi browser masuk lewat `POST /api/command` (hanya perintah dalam daftar putih), `/api/upload`, dan `GET /api/download`.
- **Antarmuka (`index.html`)**: satu file HTML/CSS/JS tanpa library luar. Teks pesan dipasang dengan `textContent`, sehingga HTML/skrip dalam pesan tidak dieksekusi.
- **Keamanan lokal**: gateway default hanya menerima koneksi dari komputer sendiri (127.0.0.1); setiap sesi memakai token acak.

## Batasan
Pengguna biasa tanpa password/registrasi (hanya akun admin yang memakai password), tanpa private chat, database, atau riwayat pesan permanen. Data tidak dienkripsi (HTTP/TCP biasa), hanya untuk jaringan lokal.
