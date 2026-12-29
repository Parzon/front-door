"""What Cloudflare does, on this machine: ends TLS for the public name and writes the visitor's address."""

import base64
import datetime
import hashlib
import socket
import ssl
import threading
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec


class Edge:
    """https://NAME for one Chrome, passed on to 127.0.0.1:`port`. `flags` tell Chrome where it is."""

    def __init__(self, names: list[str], port: int, folder: Path) -> None:
        self.port, self.address = port, "203.0.113.7"
        self.pages: dict[bytes, bytes] = {}
        """What other names answer by themselves: pages of somebody else."""
        key = ec.generate_private_key(ec.SECP256R1())
        now = datetime.datetime.now(datetime.UTC)
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, names[0])])
        certificate = (
            x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=30))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(one) for one in names]), critical=False).sign(key, hashes.SHA256())
        )  # fmt: skip
        file = folder / "edge.pem"
        plain = (serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        file.write_bytes(key.private_bytes(*plain) + certificate.public_bytes(serialization.Encoding.PEM))
        self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._context.load_cert_chain(file)
        self._socket = socket.create_server(("127.0.0.1", 0), backlog=100)
        public = key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        here = self._socket.getsockname()[1]
        self.flags = [
            f"--ignore-certificate-errors-spki-list={base64.b64encode(hashlib.sha256(public).digest()).decode()}",
            "--host-resolver-rules="
            + ",".join(f"MAP {one}:443 127.0.0.1:{here}" for one in names)
            + ",MAP * ~NOTFOUND,EXCLUDE 127.0.0.1",
        ]
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        while True:
            try:
                connection, _ = self._socket.accept()
            except OSError:
                return
            threading.Thread(target=self._one, args=(connection,), daemon=True).start()

    def _one(self, plain: socket.socket) -> None:
        """One request for each connection."""
        try:
            with (
                self._context.wrap_socket(plain, server_side=True) as visitor,
                socket.create_connection(("127.0.0.1", self.port)) as door,
            ):
                raw = b""
                while b"\r\n\r\n" not in raw:
                    if not (piece := visitor.recv(65536)):
                        return
                    raw += piece
                head, _, body = raw.partition(b"\r\n\r\n")
                lines = [
                    line
                    for line in head.split(b"\r\n")
                    if not line.lower().startswith((b"connection:", b"cf-connecting-ip:"))
                ]
                page = next(
                    (page for name, page in self.pages.items() if b"\r\nhost: " + name in head.lower()), None
                )
                if page is not None:
                    visitor.sendall(
                        b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\nContent-Length: %d\r\n\r\n%s"
                        % (len(page), page)
                    )
                    return
                length = next(
                    (
                        int(line.split(b":")[1])
                        for line in lines
                        if line.lower().startswith(b"content-length:")
                    ),
                    0,
                )
                door.sendall(
                    b"\r\n".join(
                        [*lines, b"CF-Connecting-IP: " + self.address.encode(), b"Connection: close"]
                    )
                    + b"\r\n\r\n"
                    + body
                )
                left = length - len(body)
                while left > 0 and (piece := visitor.recv(65536)):
                    door.sendall(piece)
                    left -= len(piece)
                first = True
                while piece := door.recv(65536):
                    if first:
                        piece = piece.replace(b"\r\n", b"\r\nConnection: close\r\n", 1)
                        first = False
                    visitor.sendall(piece)
        except OSError:
            return

    def close(self) -> None:
        self._socket.close()
