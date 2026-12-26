"""Тестовая БД на loopback. Реализует замену значения ключа без CAS."""

import gzip
import json
import re
import sqlite3
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from urllib.parse import parse_qsl, urlsplit

from transport import NS, PATH, Moon


def initialize(directory, vault, *, empty=False):
    path = directory / (vault + ".db")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE items (id TEXT PRIMARY KEY, body TEXT NOT NULL)")
        if not empty:
            db.execute("INSERT INTO items VALUES('meta', ?)", (json.dumps(dict(schema=2, vault=vault)),))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def missing(self, key):
        namespace = self.server.namespace
        label = f"Namespace {namespace}" if key is None else f"Key '{key}' in namespace '{namespace}'"
        body = json.dumps({"error": {"code": 404, "message": label + " not found"}}).encode()
        self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_item(self):
        server = self.server
        if server.offline:
            return self.send_error(503)
        if server.denied:
            return self.send_error(403)
        if server.auth and self.headers.get(server.auth[0]) != server.auth[1]:
            return self.send_error(401)
        url = urlsplit(self.path)
        if url.path != PATH:
            return self.send_error(404)
        params = dict(parse_qsl(url.query))
        try:
            if self.command == "POST":
                size = int(self.headers["Content-Length"])
                if not 0 < size <= 4 * 1024 * 1024:
                    return self.send_error(413)
                params = json.loads(self.rfile.read(size))
            if params.get("namespace") != server.namespace:
                return self.send_error(403)
            key = params.get("key")
            if key is None and self.command != "GET":
                return self.send_error(400)
            if key is not None and not re.fullmatch("[a-z0-9_]{1,80}", key):
                return self.send_error(400)
            with closing(sqlite3.connect(server.path)) as db, db:
                if (
                    key == "meta"
                    and self.command != "GET"
                    and not (
                        self.command == "POST"
                        and server.namespace == "orcavault"
                        and db.execute("SELECT id FROM items LIMIT 1").fetchone() is None
                    )
                ):
                    return self.send_error(403)
                if self.command == "POST":
                    db.execute(
                        "INSERT OR REPLACE INTO items VALUES(?,?)", (key, json.dumps(params["value"]))
                    )
                    server.posts.append(key)
                if key is None:
                    value = {k: json.loads(v) for k, v in db.execute("SELECT id,body FROM items")}
                    if not value:
                        return self.missing(key)
                else:
                    row = db.execute("SELECT body FROM items WHERE id=?", (key,)).fetchone()
                    if not row:
                        return self.missing(key)
                    value = json.loads(row[0])
                if self.command == "DELETE":
                    db.execute("DELETE FROM items WHERE id=?", (key,))
            if self.command == "POST" and server.lose_reply:
                server.lose_reply = False
                self.close_connection = True
                return
            body = json.dumps(dict(result=dict(namespace=server.namespace, key=key, value=value))).encode()
            if self.command == "GET" and key is None:
                if server.compress and "gzip" in self.headers.get("Accept-Encoding", ""):
                    body = gzip.compress(body)
                    encoding = "gzip"
                else:
                    encoding = "identity"
                server.inventories.append((encoding, len(body)))
            else:
                encoding = "identity"
            self.send_response(200)
            self.send_header("Content-Encoding", encoding)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (ValueError, KeyError, TypeError, sqlite3.Error):
            self.send_error(500)

    do_GET = do_POST = do_DELETE = handle_item


@contextmanager
def stand(directory, vault, port=0, *, namespace=NS, auth=None, server_class=HTTPServer):
    path = directory / (vault + ".db")
    if not path.is_file():
        raise FileNotFoundError("Нет БД стенда")
    with server_class(("127.0.0.1", port), Handler) as server:
        server.path = path
        server.namespace, server.auth = namespace, auth
        server.posts, server.inventories = [], []
        server.compress = False
        server.offline = server.lose_reply = server.denied = False
        worker = Thread(target=server.serve_forever, args=(0.04,), daemon=True)
        worker.start()
        try:
            yield Moon(directory, vault, server.server_port), server
        finally:
            server.shutdown()
            worker.join()
