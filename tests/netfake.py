"""A fake urlopen for stage tests: maps URLs (exact, or a prefix ending in *) to (status, body, headers)."""
import email.message
import io
import urllib.error


class FakeResp:
    def __init__(self, url, status, body, headers):
        self.url, self.status, self._body = url, status, body
        self.headers = email.message.Message()
        for k, v in (headers or {}).items():
            self.headers[k] = v

    def read(self, n=-1):
        return self._body if n < 0 else self._body[:n]

    def geturl(self):
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeNet:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []

    def lookup(self, url):
        if url in self.routes:
            return self.routes[url]
        for k, v in self.routes.items():
            if k.endswith("*") and url.startswith(k[:-1]):
                return v
        return (404, b"not found", {"Content-Type": "text/plain"})

    def __call__(self, req, timeout=None):
        url = req.full_url
        self.calls.append(url)
        status, body, headers = self.lookup(url)
        if status >= 400:
            hdrs = email.message.Message()
            raise urllib.error.HTTPError(url, status, "err", hdrs, io.BytesIO(body))
        return FakeResp(url, status, body, headers)


def minimal_pdf(text: str) -> bytes:
    """A one-page PDF whose text layer is `text` (Helvetica), with a correct xref."""
    content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out = bytearray(b"%PDF-1.4\n")
    offs = []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    x = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for o in offs:
        out += f"{o:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode()
    return bytes(out)
