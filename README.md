# ⚡ Multi-Threaded HTTP/1.1 Server
> A low-level TCP socket-based web server supporting persistent connections, multithreading, static file delivery, and secure JSON uploads.

---

## 🚀 Overview
This project implements a **high-performance, multi-threaded HTTP/1.1 server** built entirely using **Python’s low-level socket API** — no frameworks, no shortcuts.  
It supports **GET** and **POST** requests, **connection persistence**, **thread pooling**, and **robust security** measures like path traversal protection and strict Host validation.

---

## 🧩 Features

### 🧠 Core Architecture
- Built using **raw TCP sockets**
- Configurable **host** and **port**
- Connection **backlog ≥ 50**
- Multi-threaded with a **bounded thread pool**
- Detailed **logging** of all server activity

---

### 🧵 Thread Pool
- Fixed-size thread pool for request handling  
- Queued requests when threads are busy  
- Returns **`503 Service Unavailable`** with `Retry-After` when saturated  
- Logs:
  - Request queued/dequeued  
  - Thread assignment  
  - Saturation warnings  

---

### 🌐 HTTP Handling
- Parses **method**, **path**, **version**, and **headers**
- Supports requests up to **8192 bytes**
- Handles **HTTP/1.0** and **HTTP/1.1**

---

### 📂 GET Requests
- Serves files from `resources/`  
- `/` → `index.html`
- Supported file types:
  - `.html` → `text/html`
  - `.txt`, `.png`, `.jpg`, `.jpeg` → `application/octet-stream`
    - Adds `Content-Disposition: attachment`
- Unsupported extensions → **415 Unsupported Media Type**

---

### 📨 POST `/upload`
- Requires header: `Content-Type: application/json`
- Validates JSON:
  - Invalid JSON → **400 Bad Request**
  - Non-JSON → **415 Unsupported Media Type**
- Creates files in `resources/uploads/`:



