"""Bounded waits for test processes, including slow CI runners."""

import http.client
import time


def wait_until(process, description, check, timeout=30):
    deadline = time.monotonic() + timeout
    while True:
        code = process.poll()
        if code is not None:
            raise RuntimeError(
                f"Process exited with {code} while waiting for {description}"
            )
        if check():
            return
        if time.monotonic() >= deadline:
            raise TimeoutError(f"Timed out after {timeout}s waiting for {description}")
        time.sleep(0.1)


def wait_for_http(process, port):
    def ready():
        client = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
        try:
            client.request("GET", "/ready")
            response = client.getresponse()
            return response.status == 200 and response.read() == b"true"
        except (OSError, http.client.HTTPException):
            return False
        finally:
            client.close()

    wait_until(process, f"GET /ready on port {port}", ready)
