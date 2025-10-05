#!/usr/bin/env python3
import os
import sys
import socket
import threading
import queue
import time
import json
import logging
import traceback
from datetime import datetime, timezone
from email.utils import formatdate
from urllib.parse import unquote


# Configuration defaults

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080
DEFAULT_THREADS = 10
LISTEN_BACKLOG = 50
REQUEST_MAX_BYTES = 8192
PERSISTENT_TIMEOUT_SECS = 30
PERSISTENT_MAX_REQUESTS = 100
SEND_CHUNK_SIZE = 8192
SERVER_NAME = "Multi-threaded HTTP Server"

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RESOURCES_DIR = os.path.join(BASE_DIR, "resources")
UPLOADS_DIR = os.path.join(RESOURCES_DIR, "uploads")

# Allowed static types
BINARY_EXTS = {".txt", ".png", ".jpg", ".jpeg"}
HTML_EXT = ".html"


# Logging

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(threadName)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

def main_log(msg: str):
    logging.getLogger().info(msg)

def worker_log(msg: str):
    logging.getLogger().info(msg)

def warn_log(msg: str):
    logging.getLogger().warning(msg)

def err_log(msg: str):
    logging.getLogger().error(msg)


# Utilities

def http_date_now() -> str:
    # IMF-fixdate per RFC 7231
    return formatdate(timeval=None, usegmt=True)

def normalize_path(path: str) -> str:
    # Decode percent-encoding and strip query/fragment if any remained
    path = path.split("?", 1)[0].split("#", 1)[0]
    # Unquote percent-encoded
    path = unquote(path)
    # Disallow suspicious sequences early
    if path.startswith("//") or path.startswith("\\\\"):
        raise PermissionError("Forbidden path")
    if ".." in path or "/./" in path or "\\.." in path or "\\./" in path:
        raise PermissionError("Forbidden path")
    # Root default
    if path == "/":
        return os.path.join(RESOURCES_DIR, "index.html")
    # Ensure starts with single /
    if not path.startswith("/"):
        raise PermissionError("Forbidden path")
    candidate = os.path.join(RESOURCES_DIR, path.lstrip("/"))
    # Canonicalize and ensure within resources
    real = os.path.realpath(candidate)
    resources_real = os.path.realpath(RESOURCES_DIR)
    if not real.startswith(resources_real + os.sep) and real != resources_real:
        raise PermissionError("Forbidden path")
    return real

def detect_type_and_disposition(path: str):
    _, ext = os.path.splitext(path.lower())
    if ext == HTML_EXT:
        return ("text/html; charset=utf-8", None)
    if ext in BINARY_EXTS:
        # Force download as per spec
        filename = os.path.basename(path)
        disposition = f'attachment; filename="{filename}"'
        return ("application/octet-stream", disposition)
    # Unsupported
    return (None, None)

def parse_request_headers(raw: bytes):
    try:
        head = raw.decode("iso-8859-1", errors="replace")
    except Exception:
        return None
    lines = head.split("\r\n")
    if len(lines) < 1:
        return None
    request_line = lines[0]
    parts = request_line.split(" ")
    if len(parts) != 3:
        return None
    method, target, version = parts[0], parts[1], parts[2]
    headers = {}
    for line in lines[1:]:
        if not line:
            continue
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        headers[k.strip().lower()] = v.strip()
    return method, target, version, headers

def recv_until_double_crlf(conn: socket.socket, limit: int) -> bytes:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = conn.recv(1024)
        if not chunk:
            break
        data += chunk
        if len(data) > limit:
            break
    return data

def send_all(conn: socket.socket, data: bytes):
    conn.sendall(data)

def build_response(status_code: int, reason: str, headers: dict, body: bytes = b""):
    lines = [f"HTTP/1.1 {status_code} {reason}\r\n"]
    # Ensure required headers
    if "Date" not in headers:
        headers["Date"] = http_date_now()
    if "Server" not in headers:
        headers["Server"] = SERVER_NAME
    if "Content-Length" not in headers:
        headers["Content-Length"] = str(len(body))
    # Serialize headers
    for k, v in headers.items():
        lines.append(f"{k}: {v}\r\n")
    lines.append("\r\n")
    head = "".join(lines).encode("iso-8859-1")
    return head + body

def error_response(code: int, reason: str, keep_alive: bool, extra_headers: dict = None):
    headers = {
        "Content-Type": "text/plain; charset=utf-8",
        "Connection": "keep-alive" if keep_alive else "close",
    }
    if keep_alive:
        headers["Keep-Alive"] = f"timeout={PERSISTENT_TIMEOUT_SECS}, max={PERSISTENT_MAX_REQUESTS}"
    if extra_headers:
        headers.update(extra_headers)
    body = f"{code} {reason}\n".encode("utf-8")
    return build_response(code, reason, headers, body)

def ok_response_html(body_text: str, keep_alive: bool):
    body = body_text.encode("utf-8")
    headers = {
        "Content-Type": "text/html; charset=utf-8",
        "Connection": "keep-alive" if keep_alive else "close",
    }
    if keep_alive:
        headers["Keep-Alive"] = f"timeout={PERSISTENT_TIMEOUT_SECS}, max={PERSISTENT_MAX_REQUESTS}"
    return build_response(200, "OK", headers, body)

def ok_response_json(obj: dict, keep_alive: bool):
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Connection": "keep-alive" if keep_alive else "close",
    }
    if keep_alive:
        headers["Keep-Alive"] = f"timeout={PERSISTENT_TIMEOUT_SECS}, max={PERSISTENT_MAX_REQUESTS}"
    return build_response(201, "Created", headers, body)

def ok_response_binary_headers(content_len: int, disp: str, keep_alive: bool):
    headers = {
        "Content-Type": "application/octet-stream",
        "Content-Length": str(content_len),
        "Connection": "keep-alive" if keep_alive else "close",
    }
    if disp:
        headers["Content-Disposition"] = disp
    if keep_alive:
        headers["Keep-Alive"] = f"timeout={PERSISTENT_TIMEOUT_SECS}, max={PERSISTENT_MAX_REQUESTS}"
    head_lines = [f"HTTP/1.1 200 OK\r\n"]
    for k, v in headers.items():
        head_lines.append(f"{k}: {v}\r\n")
    # Required headers
    head_lines.append(f"Date: {http_date_now()}\r\n")
    head_lines.append(f"Server: {SERVER_NAME}\r\n")
    head_lines.append("\r\n")
    return "".join(head_lines).encode("iso-8859-1")

def ensure_directories():
    os.makedirs(RESOURCES_DIR, exist_ok=True)
    os.makedirs(UPLOADS_DIR, exist_ok=True)


# Connection handling

def handle_client_connection(conn: socket.socket, addr, allowed_hosts: set):
    thread_name = threading.current_thread().name
    worker_log(f"Connection from {addr[0]}:{addr[1]}")
    try:
        conn.settimeout(PERSISTENT_TIMEOUT_SECS)
        requests_handled = 0
        alive = True
        while alive:
            # Read request headers
            raw = recv_until_double_crlf(conn, REQUEST_MAX_BYTES)
            if not raw:
                break
            header_end = raw.find(b"\r\n\r\n")
            if header_end == -1:
                send_all(conn, error_response(400, "Bad Request", keep_alive=False))
                break
            head = raw[:header_end+4]
            parsed = parse_request_headers(head)
            if not parsed:
                send_all(conn, error_response(400, "Bad Request", keep_alive=False))
                break
            method, target, version, headers = parsed
            worker_log(f"Request: {method} {target} {version}")

            # Host header validation
            host_header = headers.get("host")
            if not host_header:
                worker_log("Host validation: missing Host ✗")
                send_all(conn, error_response(400, "Bad Request", keep_alive=False))
                break
            if host_header not in allowed_hosts:
                worker_log(f"Host validation: {host_header} mismatch ✗")
                send_all(conn, error_response(403, "Forbidden", keep_alive=False))
                break
            worker_log(f"Host validation: {host_header} ✓")

            # Keep-Alive logic per request/version
            http_major_minor = version.strip().upper()
            default_keep = True if http_major_minor == "HTTP/1.1" else False
            conn_header = headers.get("connection", "").lower()
            if conn_header == "close":
                keep = False
            elif conn_header == "keep-alive":
                keep = True
            else:
                keep = default_keep

            # Read request body if any
            body = b""
            content_length = int(headers.get("content-length", "0") or "0")
            # Enforce total size limits
            if content_length > REQUEST_MAX_BYTES:
                send_all(conn, error_response(400, "Bad Request", keep_alive=keep))
                if not keep:
                    break
                else:
                    continue
            remaining = content_length
            # If there are any extra bytes past header in 'raw', append them
            extra = raw[header_end+4:]
            if extra:
                body += extra
                remaining -= len(extra)
            while remaining > 0:
                chunk = conn.recv(min(4096, remaining))
                if not chunk:
                    break
                body += chunk
                remaining -= len(chunk)

            # Route by method
            if method == "GET":
                try:
                    fs_path = normalize_path(target)
                except PermissionError:
                    send_all(conn, error_response(403, "Forbidden", keep_alive=keep))
                    if not keep:
                        break
                    else:
                        continue

                if not os.path.exists(fs_path) or not os.path.isfile(fs_path):
                    send_all(conn, error_response(404, "Not Found", keep_alive=keep))
                    if not keep:
                        break
                    else:
                        continue

                ctype, disp = detect_type_and_disposition(fs_path)
                if not ctype:
                    send_all(conn, error_response(415, "Unsupported Media Type", keep_alive=keep))
                    if not keep:
                        break
                    else:
                        continue

                if ctype.startswith("text/html"):
                    try:
                        with open(fs_path, "r", encoding="utf-8") as f:
                            html = f.read()
                        resp = ok_response_html(html, keep_alive=keep)
                        send_all(conn, resp)
                        worker_log(f"Response: 200 OK ({len(resp)} bytes transferred)")
                    except Exception:
                        err_log(traceback.format_exc())
                        send_all(conn, error_response(500, "Internal Server Error", keep_alive=keep))
                else:
                    try:
                        size = os.path.getsize(fs_path)
                        head = ok_response_binary_headers(size, disp, keep_alive=keep)
                        send_all(conn, head)
                        sent_bytes = 0
                        with open(fs_path, "rb") as f:
                            while True:
                                chunk = f.read(SEND_CHUNK_SIZE)
                                if not chunk:
                                    break
                                send_all(conn, chunk)
                                sent_bytes += len(chunk)
                        worker_log(f"Sending binary file: {os.path.basename(fs_path)} ({size} bytes)")
                        worker_log(f"Response: 200 OK ({sent_bytes} bytes transferred)")
                    except Exception:
                        err_log(traceback.format_exc())
                        send_all(conn, error_response(500, "Internal Server Error", keep_alive=keep))

            elif method == "POST":
                # Only accept JSON and only at /upload
                if target != "/upload":
                    send_all(conn, error_response(404, "Not Found", keep_alive=keep))
                    if not keep:
                        break
                    else:
                        continue

                ctype = headers.get("content-type", "")
                if ctype.split(";")[0].strip().lower() != "application/json":
                    send_all(conn, error_response(415, "Unsupported Media Type", keep_alive=keep))
                    if not keep:
                        break
                    else:
                        continue

                try:
                    data = body.decode("utf-8")
                    parsed_json = json.loads(data)
                except Exception:
                    send_all(conn, error_response(400, "Bad Request", keep_alive=keep))
                    if not keep:
                        break
                    else:
                        continue

                # Ensure uploads dir
                ensure_directories()
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                rand = f"{os.urandom(2).hex()}"
                fname = f"upload_{timestamp}_{rand}.json"
                fpath = os.path.join(UPLOADS_DIR, fname)
                relpath = f"/uploads/{fname}"
                try:
                    with open(fpath, "w", encoding="utf-8") as f:
                        json.dump(parsed_json, f, ensure_ascii=False, indent=2)
                    payload = {
                        "status": "success",
                        "message": "File created successfully",
                        "filepath": relpath,
                    }
                    resp = ok_response_json(payload, keep_alive=keep)
                    send_all(conn, resp)
                    worker_log(f"Response: 201 Created ({len(resp)} bytes transferred)")
                except Exception:
                    err_log(traceback.format_exc())
                    send_all(conn, error_response(500, "Internal Server Error", keep_alive=keep))

            else:
                send_all(conn, error_response(405, "Method Not Allowed", keep_alive=keep))

            requests_handled += 1
            # Connection lifetime management
            if not keep:
                worker_log("Connection: close")
                break
            else:
                worker_log("Connection: keep-alive")
                if requests_handled >= PERSISTENT_MAX_REQUESTS:
                    # On next response, we already told keep-alive; we will close here after limit
                    break

    except socket.timeout:
        worker_log("Idle timeout, closing connection")
    except Exception:
        err_log(traceback.format_exc())
    finally:
        try:
            conn.close()
        except Exception:
            pass


# Server and thread pool

class ThreadPool:
    def __init__(self, size: int, queue_capacity: int = 100):
        self.size = size
        self.q = queue.Queue(maxsize=queue_capacity)
        self.workers = []
        self._stop = threading.Event()

    def start(self, handler_fn, allowed_hosts):
        for i in range(self.size):
            t = threading.Thread(
                target=self._worker_loop,
                args=(handler_fn, allowed_hosts),
                name=f"Thread-{i+1}",
                daemon=True,
            )
            t.start()
            self.workers.append(t)

    def _worker_loop(self, handler_fn, allowed_hosts):
        while not self._stop.is_set():
            item = self.q.get()
            if item is None:
                self.q.task_done()
                break
            conn, addr = item
            worker_log("Connection dequeued, assigned to " + threading.current_thread().name)
            try:
                handler_fn(conn, addr, allowed_hosts)
            finally:
                self.q.task_done()

    def submit(self, conn, addr) -> bool:
        try:
            self.q.put_nowait((conn, addr))
            return True
        except queue.Full:
            return False

    def shutdown(self):
        self._stop.set()
        # Drain with sentinels
        for _ in self.workers:
            try:
                self.q.put_nowait(None)
            except queue.Full:
                # If full, consume one and retry
                try:
                    self.q.get_nowait()
                    self.q.task_done()
                    self.q.put_nowait(None)
                except Exception:
                    pass
        for t in self.workers:
            t.join(timeout=1.0)

def respond_503_then_close(conn: socket.socket):
    try:
        headers = {"Retry-After": "5", "Connection": "close"}
        resp = error_response(503, "Service Unavailable", keep_alive=False, extra_headers=headers)
        conn.sendall(resp)
    except Exception:
        pass
    finally:
        try:
            conn.close()
        except Exception:
            pass

def compute_allowed_hosts(bind_host: str, port: int) -> set:
    # Accept exact Host header of bound host:port, plus localhost and 127.0.0.1 where applicable
    allowed = {f"{bind_host}:{port}"}
    allowed.add(f"127.0.0.1:{port}")
    allowed.add(f"localhost:{port}")
    # If bound to 0.0.0.0, still accept localhost and 127.0.0.1
    return allowed

def serve(bind_host: str, port: int, max_threads: int):
    ensure_directories()
    allowed_hosts = compute_allowed_hosts(bind_host, port)

    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind((bind_host, port))
    s.listen(LISTEN_BACKLOG)

    main_log(f"HTTP Server started on http://{bind_host}:{port}")
    main_log(f"Thread pool size: {max_threads}")
    main_log(f"Serving files from '{os.path.relpath(RESOURCES_DIR, BASE_DIR)}' directory")
    main_log("Press Ctrl+C to stop the server")

    pool = ThreadPool(size=max_threads, queue_capacity=100)
    pool.start(handle_client_connection, allowed_hosts)

    try:
        while True:
            try:
                conn, addr = s.accept()
            except KeyboardInterrupt:
                break
            except Exception:
                err_log(traceback.format_exc())
                continue

            # Attempt to queue; if full, 503 and close
            if not pool.submit(conn, addr):
                warn_log("Thread pool saturated, queuing unavailable → responding 503")
                respond_503_then_close(conn)
            else:
                # Log queued event
                main_log("Client queued for service")
    except KeyboardInterrupt:
        pass
    finally:
        try:
            s.close()
        except Exception:
            pass
        pool.shutdown()
        main_log("Server stopped")

if __name__ == "__main__":
    # CLI: port host max_threads
    port = DEFAULT_PORT
    host = DEFAULT_HOST
    threads = DEFAULT_THREADS

    args = sys.argv[1:]
    if len(args) >= 1:
        try:
            port = int(args[0])
        except ValueError:
            print("Invalid port, using default 8080", file=sys.stderr)
    if len(args) >= 2:
        host = args[1]
    if len(args) >= 3:
        try:
            threads = int(args[2])
        except ValueError:
            print("Invalid thread count, using default 10", file=sys.stderr)

    serve(host, port, threads)
