"""Keep-alive check: static files share one connection; error replies and unread POST bodies close it. Exit 0/1, --quiet."""
import http.client, os, socket, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
quiet = "--quiet" in sys.argv
fails = []


def check(ok, what):
    if not ok:
        fails.append(what)
    elif not quiet:
        print("  PASS", what)


def closed(c):
    """True when the server has closed this connection (EOF on the raw socket)."""
    if c.sock is None:   # http.client already dropped it on "Connection: close"
        return True
    c.sock.settimeout(2)
    try:
        return c.sock.recv(1) == b""
    except (ConnectionResetError, OSError):
        return True


s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
data, roots = tempfile.mkdtemp(), tempfile.mkdtemp()
srv = subprocess.Popen([sys.executable, "-X", "utf8", os.path.join(HERE, "serve.py"), roots, str(port)],
                       env={**os.environ, "HITL_DATA": data}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close(); break
        except OSError:
            time.sleep(0.1)
    c = http.client.HTTPConnection("localhost", port, timeout=5)
    c.request("GET", "/"); r = c.getresponse(); r.read(); first = c.sock
    check(r.status == 200 and r.version == 11, "index over HTTP/1.1")
    for path in ("/js/main.js", "/css/views.css", "/i18n/en.json"):
        c.request("GET", path); r = c.getresponse(); r.read()
        check(r.status == 200 and c.sock is first, f"{path} on the same connection")
    lm = r.getheader("Last-Modified")
    c.request("GET", "/i18n/en.json", headers={"If-Modified-Since": lm}); r = c.getresponse(); r.read()
    check(r.status == 304 and c.sock is first, "revalidation is a 304 on the same connection")
    c.request("GET", "/api/me"); r = c.getresponse(); r.read()
    check(r.status == 200 and c.sock is first, "API GET keeps the connection")

    c.request("POST", "/api/jobs/forget", body=b'{"name":"x"}', headers={"Content-Type": "application/json"})
    r = c.getresponse(); r.read()
    check(r.status == 401 and r.getheader("Connection") == "close" and closed(c), "401 before the body is read closes the connection")

    c = http.client.HTTPConnection("localhost", port, timeout=5)
    c.request("POST", "/api/logout", body=b'{"pad":"' + b"x" * 200 + b'"}', headers={"Content-Type": "application/json"})
    r = c.getresponse(); r.read()
    check(r.status == 200 and closed(c), "200 with an unread POST body closes the connection")

    c = http.client.HTTPConnection("localhost", port, timeout=5)
    c.request("POST", "/api/logout", headers={"Content-Type": "application/json", "Content-Length": "0"})
    r = c.getresponse(); r.read(); s1 = c.sock
    c.request("GET", "/api/me"); r = c.getresponse(); r.read()
    check(r.status == 200 and c.sock is s1, "bodiless POST keeps the connection")
finally:
    srv.terminate(); srv.wait(5)

for f in fails:
    print("FAIL", f)
if not quiet or fails:
    print("keepalive:", "FAIL" if fails else "ok")
sys.exit(1 if fails else 0)
