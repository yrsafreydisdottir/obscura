#!/usr/bin/env python3
"""Tiny one-file test server for the Obscura agent harness.

Binds 127.0.0.1 only. Routes:
  /set?v=<value>  -> Set-Cookie: abf_test=<value>; page JS sets localStorage abf_test=<value>; body echoes the Cookie header it received.
  /check          -> sets nothing; body echoes the Cookie header it received and the localStorage abf_test value read by inline script.
"""
import http.server
import sys
import urllib.parse

class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        seen = self.headers.get("Cookie", "")
        if u.path == "/set":
            v = q.get("v", ["unset"])[0]
            body = ("<html><head><title>abf-set</title></head><body>"
                    "<script>try{localStorage.setItem('abf_test','" + v + "');}catch(e){}</script>"
                    "COOKIESEEN:" + seen + "</body></html>").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Set-Cookie", "abf_test=" + v + "; Path=/")
        elif u.path == "/check":
            body = ("<html><head><title>abf-check</title></head><body>"
                    "COOKIESEEN:" + seen +
                    " LSVAL:<script>document.write(localStorage.getItem('abf_test')||'null')</script>"
                    "</body></html>").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
        else:
            body = b"not found"
            self.send_response(404)
            self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18741
    http.server.HTTPServer(("127.0.0.1", port), H).serve_forever()
