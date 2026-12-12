"""A page server for the web import's tests, on loopback: a guide page, a redirect, a redirect loop, one to a
file, an error, a stall, a compressed body, an image, and any page a test sets in `pages`. Headless."""
import gzip
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GUIDE = '''<html><head><title>Vector guide</title></head><body><nav>Global navigation</nav>
<div class="layout"><main><h1>Search your documents</h1><nav>Table of contents</nav>
<p>Store each document as vectors. Use the same embedding model for the query and the indexed documents.
The search returns the most relevant passages, which are supplied to the model alongside your question.</p>
<pre><code>def search(query):
    return query + " result"
</code></pre><table><tr><th>Model</th><th>Dimensions</th></tr><tr><td>Qwen</td><td>1024</td></tr></table>
<div class="notes"><p>Keep this nested note.</p><div><p>Keep this detail too.</p></div></div>
<a href="../reference">Reference</a><div hidden>Hidden text</div><script>run_dangerous_code()</script>
<aside>Sidebar links</aside><section id="comments">User comments</section></main></div><footer>Footer links</footer></body></html>'''


class WebServer:
    def __init__(self):
        self.pages = {}
        self.started = threading.Event()
        self.release = threading.Event()
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path == '/redirect':
                    self.send_response(302)
                    self.send_header('Location', '/guide')
                    self.end_headers()
                    return
                if self.path in ('/loop', '/unsafe'):
                    self.send_response(302)
                    self.send_header('Location', '/loop' if self.path == '/loop' else 'file:///etc/passwd')
                    self.end_headers()
                    return
                if self.path == '/stall':
                    owner.started.set()
                    owner.release.wait(4)
                if self.path == '/error':
                    self.send_error(403)
                    return
                body = b'Plain text from a URL.' if self.path == '/text' else GUIDE.encode()
                mime = 'text/plain; charset=utf-8' if self.path == '/text' else 'text/html; charset=utf-8'
                if self.path == '/image':
                    body, mime = b'\x89PNG\x00', 'image/png'
                body, mime = owner.pages.get(self.path, (body, mime))
                if self.path == '/gzip':
                    body = gzip.compress(b'A' * 10000)
                self.send_response(200)
                self.send_header('Content-Type', mime)
                self.send_header('Content-Length', str(len(body)))
                if self.path == '/gzip':
                    self.send_header('Content-Encoding', 'gzip')
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.host = 'http://127.0.0.1:' + str(self.server.server_port)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
