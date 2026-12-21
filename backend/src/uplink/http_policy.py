"""Keep the HTTP method allowlist separate from object-level authorization."""

from http.server import ThreadingHTTPServer
from threading import BoundedSemaphore

ROUTES = {
    "/theme.js": "GET",
    "/registry-tags": "GET POST",
    "/tags.js": "GET",
    "/storage": "GET POST",
    "/storage.js": "GET",
    "/replication": "GET POST",
    "/replication.js": "GET",
    "/policy-editor.js": "GET",
    "/backups.js": "GET",
    "/monitoring.js": "GET",
    "/manage.js": "GET",
    "/backups": "GET POST",
    "/rules": "GET POST",
    "/metrics": "GET",
    "/": "GET",
    "/sign-in": "GET",
    "/console": "GET",
    "/index.css": "GET",
    "/signin.css": "GET",
    "/index.js": "GET",
    "/admin.js": "GET",
    "/signin.js": "GET",
    "/ready": "GET",
    "/session": "POST",
    "/logout": "POST",
    "/me": "GET",
    "/access": "GET",
    "/users": "GET POST",
    "/groups": "GET POST",
    "/integrations": "GET POST",
    "/repos": "GET POST",
    "/policies": "GET POST",
    "/sources": "GET",
    "/artifacts": "GET",
    "/inventory": "GET",
    "/registry-check": "GET HEAD",
}
PREFIXES = {
    "/deb/": "GET HEAD",
    "/maven/": "GET HEAD",
    "/files/": "GET HEAD PUT",
    "/pypi/": "GET HEAD",
    "/rpm/": "GET HEAD",
    "/receive/": "GET PUT",
}


def allowed(path):
    return ROUTES.get(path) or next(
        (methods for prefix, methods in PREFIXES.items() if path.startswith(prefix)),
        None,
    )


class LimitedServer(ThreadingHTTPServer):
    """Bound in-flight sockets per replica, including clients sending slow headers."""

    def __init__(self, address, handler, limit=32):
        if limit < 1:
            raise ValueError("Invalid connection limit")
        self.slots = BoundedSemaphore(limit)
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            try:
                request.settimeout(1)
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\nContent-Length: 0\r\n\r\n"
                )
            finally:
                self.shutdown_request(request)
            return
        try:
            request.settimeout(120)
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            if getattr(self, "tls", None):
                request = self.tls.wrap_socket(
                    request, server_side=True, do_handshake_on_connect=False
                )
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()
