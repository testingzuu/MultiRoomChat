
import os
import sys
import time
import signal
import subprocess

ROOT = os.path.dirname(os.path.abspath(__file__))

PORT = os.environ.get("PORT", "8000")
TCP_PORT = "5000"

processes = []


def stop_all(*args):
    print("Menghentikan seluruh server...")

    for process in processes:
        if process.poll() is None:
            process.terminate()

    for process in processes:
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()

    sys.exit(0)


signal.signal(signal.SIGTERM, stop_all)
signal.signal(signal.SIGINT, stop_all)

# 1. Jalankan TCP Chat Server
tcp_server = subprocess.Popen([
    sys.executable,
    os.path.join(ROOT, "server", "server.py"),
    "--host", "0.0.0.0",
    "--port", TCP_PORT
])

processes.append(tcp_server)

# 2. Jalankan Web Gateway
web_gateway = subprocess.Popen([
    sys.executable,
    os.path.join(ROOT, "web", "web_gateway.py"),
    "--bind", "0.0.0.0",
    "--web-port", PORT,
    "--tcp-host", "127.0.0.1",
    "--tcp-port", TCP_PORT
])

processes.append(web_gateway)

print("Multi-Room Chat berhasil dijalankan.")
print(f"Web Gateway : port {PORT}")
print(f"TCP Server  : port {TCP_PORT}")

# Pantau kedua proses
while True:
    for process in processes:
        if process.poll() is not None:
            print("Salah satu server berhenti. Menghentikan deployment.")
            stop_all()

    time.sleep(2)
