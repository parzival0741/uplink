"""Certificate and protocol acceptance checks for the private k0s TLS fixture."""

import argparse
import socket
import ssl


def handshake(address, name, context):
    with socket.create_connection(address, timeout=10) as sock:
        with context.wrap_socket(sock, server_hostname=name) as stream:
            stream.sendall(
                b"GET /ready HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"
            )
            if b" 200 " not in stream.recv(512).split(b"\r\n")[0]:
                raise AssertionError("Readiness failed")
            print(stream.version(), stream.cipher()[0], "verified and ready")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("ca")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=19443)
    args = p.parse_args()
    address = (args.host, args.port)
    for version in [ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3]:
        ctx = ssl.create_default_context(cafile=args.ca)
        ctx.minimum_version = ctx.maximum_version = version
        handshake(address, args.host, ctx)
    for name, context in [
        (args.host, ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)),
        ("mismatch.invalid", ctx),
    ]:
        try:
            handshake(address, name, context)
        except ssl.SSLCertVerificationError as error:
            print("Expected rejection", error.verify_message)
        else:
            raise AssertionError("Invalid peer accepted")
