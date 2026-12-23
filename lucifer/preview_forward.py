"""Forward common preview ports (3000, 5173) to the dashboard on 5000.

Bolt's preview scans standard frontend ports; the dashboard binds 5000, so
this relays traffic so the preview can find it.
"""
import socket
import threading
import sys

TARGET = ("127.0.0.1", 5000)
PORTS = [3000, 5173]


def pump(src: socket.socket, dst: socket.socket) -> None:
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def handle(client: socket.socket) -> None:
    try:
        upstream = socket.create_connection(TARGET, timeout=5)
    except OSError:
        client.close()
        return
    t = threading.Thread(target=pump, args=(client, upstream), daemon=True)
    t.start()
    pump(upstream, client)
    t.join(timeout=1)
    client.close()
    upstream.close()


def serve(port: int) -> None:
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        server.bind(("0.0.0.0", port))
    except OSError as error:
        print(f"[forward] port {port} unavailable: {error}", flush=True)
        return
    server.listen(50)
    print(f"[forward] relaying port {port} -> 5000", flush=True)
    while True:
        client, _ = server.accept()
        threading.Thread(target=handle, args=(client,), daemon=True).start()


def main() -> None:
    threads = [threading.Thread(target=serve, args=(p,), daemon=True) for p in PORTS]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()


if __name__ == "__main__":
    main()
