"""Uplink single-node developer preview."""
import base64
import hashlib
import hmac
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path("data")
MIRROR = Path(os.getenv("UPLINK_MIRROR", "data/mirror"))


def connect():
    return sqlite3.connect(ROOT / "index.db", timeout=30)


def init():
    ROOT.mkdir(exist_ok=True)
    with closing(connect()) as db:
        db.executescript("""
        pragma journal_mode=wal;
        create table if not exists repos(name text primary key, enabled integer default 0);
        create table if not exists files(repo text, path text, digest text, metadata text,
            copied integer default 0, primary key(repo,path));
        create index if not exists pending on files(repo,copied);
        """)


def configure(names, action):
    if not names or any(not re.fullmatch('[a-z0-9][a-z0-9._-]{0,99}', n) for n in names):
        raise ValueError
    with closing(connect()) as db, db:
        if action == 'create':
            db.executemany('insert or ignore into repos(name) values (?)', [(n,) for n in names])
        else:
            if action not in ('enable', 'remove'):
                raise ValueError
            for name in names:
                if not db.execute('update repos set enabled=? where name=?',
                                  (action == 'enable', name)).rowcount:
                    raise ValueError


def store(repo, path, stream, length, metadata):
    if not isinstance(metadata, dict) or any(type(v) != str for v in metadata.values()):
        raise ValueError
    with closing(connect()) as db, db:
        if not db.execute('select 1 from repos where name=?', (repo,)).fetchone():
            raise LookupError
        sha = hashlib.sha256()
        with tempfile.NamedTemporaryFile(dir=ROOT) as tmp:
            while length:
                chunk = stream.read(min(length, 1048576))
                if not chunk:
                    raise ValueError
                tmp.write(chunk)
                sha.update(chunk)
                length -= len(chunk)
            tmp.flush()
            digest = sha.hexdigest()
            try:
                os.link(tmp.name, ROOT / digest)
            except FileExistsError:
                pass
        db.execute('replace into files values (?,?,?,?,0)', (repo, path, digest, json.dumps(metadata)))
        return digest


def replicate():
    with closing(connect()) as db:
        jobs = db.execute("""select repo,path,digest,metadata from repos join files
            on name=repo where enabled=1 and copied=0 limit 32""").fetchall()
        for repo, path, digest, metadata in jobs:
            dest = MIRROR / repo
            dest.mkdir(parents=True, exist_ok=True)
            if not (dest / digest).exists():
                with tempfile.NamedTemporaryFile(dir=dest, delete=False) as tmp:
                    with (ROOT / digest).open('rb') as src:
                        shutil.copyfileobj(src, tmp, 1048576)
                os.replace(tmp.name, dest / digest)
            with db:
                db.execute('begin immediate')
                if db.execute("""update files set copied=1 where repo=? and path=? and digest=?
                    and metadata=? and repo in (select name from repos where enabled=1)""",
                              (repo, path, digest, metadata)).rowcount:
                    key = hashlib.sha256(path.encode()).hexdigest()
                    manifest = dest / (key + '.tmp')
                    manifest.write_text(json.dumps(dict(path=path, sha256=digest, metadata=json.loads(metadata))))
                    manifest.replace(dest / (key + '.json'))
        return len(jobs)


def worker():
    while True:
        try:
            if replicate():
                continue
        except (OSError, sqlite3.Error) as error:
            print('Mirror error', error, flush=True)
        time.sleep(2)


def authorized(header):
    for name, prefix in [('TOKEN', 'Bearer '), ('PASSWORD', 'Basic ')]:
        file = os.getenv(name + '_FILE')
        secret = Path(file).read_text().strip() if file else os.getenv('UPLINK_' + name)
        if secret:
            if name == 'PASSWORD':
                secret = base64.b64encode(('admin:' + secret).encode()).decode()
            if hmac.compare_digest(header.encode(), (prefix + secret).encode()):
                return True
    return False


class Handler(BaseHTTPRequestHandler):
    def reply(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(data)

    def handle_request(self):
        if not authorized(self.headers.get('Authorization', '')):
            self.send_response(401)
            self.send_header('WWW-Authenticate', 'Basic realm="Uplink"')
            self.end_headers()
            return
        try:
            self.route()
        except (ValueError, TypeError):
            self.send_error(400)
        except LookupError:
            self.send_error(404)

    do_GET = do_POST = do_PUT = handle_request

    def route(self):
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        length = int(self.headers.get('Content-Length', -1))
        if self.command != 'GET' and (length < 0 or 'Transfer-Encoding' in self.headers):
            return self.send_error(411)
        if self.command == 'POST' and url.path == '/repos':
            if length > 65536 or self.headers.get('Content-Type') != 'application/json':
                raise ValueError
            body = json.loads(self.rfile.read(length))
            if not isinstance(body['names'], list):
                raise ValueError
            configure(body['names'], body['action'])
            return self.reply(True)
        if self.command == 'GET' and url.path == '/':
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('X-Frame-Options', 'DENY')
            self.end_headers()
            return self.wfile.write(Path(__file__).with_name('index.html').read_bytes())
        with closing(connect()) as db:
            if self.command == 'GET' and url.path == '/repos':
                rows = db.execute("""select name,enabled,
                    (select count(*) from files where repo=name and copied=0)
                    from repos where name>? and instr(name,?) order by name limit 101""",
                    (query.get('after',[''])[0], query.get('q',[''])[0]))
                return self.reply(rows.fetchall())
            match = re.fullmatch('/files/([^/]+)/(.+)', unquote(url.path))
            if not match:
                raise LookupError
            repo, path = match.groups()
            if self.command == 'PUT':
                return self.reply(store(repo, path, self.rfile, length,
                                        json.loads(self.headers.get('X-Metadata', '{}'))))
            if self.command != 'GET':
                raise LookupError
            row = db.execute('select digest,metadata from files where repo=? and path=?',
                             (repo,path)).fetchone()
            if not row:
                raise LookupError
            with (ROOT / row[0]).open('rb') as src:
                self.send_response(200)
                self.send_header('Content-Type', 'application/octet-stream')
                self.send_header('Content-Disposition', 'attachment')
                self.send_header('Content-Length', str(os.fstat(src.fileno()).st_size))
                self.send_header('X-Metadata', row[1])
                self.send_header('ETag', '"' + row[0] + '"')
                self.end_headers()
                shutil.copyfileobj(src, self.wfile, 1048576)


if __name__ == '__main__':
    init()
    server = ThreadingHTTPServer(('127.0.0.1', 8080), Handler)
    threading.Thread(target=worker, daemon=True).start()
    server.serve_forever()
