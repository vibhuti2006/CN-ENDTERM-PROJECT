# Multi-threaded HTTP Server

Design and implement a multi-threaded HTTP/1.1 server using low-level TCP sockets with support for GET (static files) and POST (JSON → file creation) plus connection persistence, host validation, and path traversal protection.

## Features
- TCP sockets, binds to specified host/port, backlog ≥ 50.
- Thread pool with bounded queue; logs queuing and assignment; returns 503 with Retry-After when saturated.
- HTTP parsing for method/path/version/headers up to 8192 bytes.
- GET:
  - Serve HTML from resources/ with / → index.html.
  - Download .txt/.png/.jpg/.jpeg as application/octet-stream with Content-Disposition.
  - 415 for unsupported extensions.
- POST /upload:
  - Require Content-Type: application/json.
  - Validate JSON; 400 on invalid JSON, 415 on non-JSON.
  - Create resources/uploads/upload_<timestamp>_<id>.json and return 201 with JSON body.
- Security:
  - Canonicalize and enforce path within resources/.
  - Block .., ./, absolute paths; 403 Forbidden.
  - Validate Host header; accept only bound host:port, localhost:port, 127.0.0.1:port; 400 when missing; 403 on mismatch.
- Connection management:
  - HTTP/1.1 default keep-alive; HTTP/1.0 default close.
  - Respect Connection: keep-alive/close.
  - Keep-Alive: timeout=30, max=100.
  - Per-connection timeout 30s and max 100 requests.
- Logging: startup, requests, host validation, file transfers, responses, connection state, saturation warnings.

## Requirements
- Python 3.9+ recommended.

## Setup
