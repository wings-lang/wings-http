import json
import os
import resource
import select
import socket
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class Server(ThreadingHTTPServer):
    request_queue_size = 64
    connections = 0
    active = 0
    peak = 0
    lock = threading.Lock()
    waiting = threading.Event()

    def get_request(self):
        stream, address = super().get_request()
        stream.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.connections += 1
        return stream, address


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == '/fragments':
            for byte in b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n1\r\na\r\n02;x\r\nbc\r\n0\r\nX: 1\r\n\r\n':
                self.wfile.write(bytes([byte]))
                time.sleep(0.002)
            return
        if self.path == '/truncated':
            self.wfile.write(b'HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\nab')
            self.close_connection = True
            return
        if self.path == '/overflow':
            self.wfile.write(b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n' + b'1\r\nx\r\n' * 257 + b'0\r\n\r\n')
            return
        if self.path == '/chunk':
            self.wfile.write(b'HTTP/1.1 200 OK\r\ntRansFer-EnCoding: chunked\r\n\r\n2\r\na')
            time.sleep(0.02)
            self.wfile.write(b'b\r\n1;ext=x\r\nc\r\n0\r\nX-End: ok\r\n\r\n')
            return
        if self.path == '/bad':
            self.wfile.write(b'HTTP/1.1 200 OK\r\nContent-Length: 1\r\nContent-Length: 2\r\n\r\na')
            return
        if self.path == '/eof':
            self.wfile.write(b'HTTP/1.0 200 OK\r\n\r\nend')
            self.close_connection = True
            return
        if self.path == '/wait':
            self.server.waiting.set()
            time.sleep(0.5)
            self.close_connection = True
            return
        if self.path == '/burst':
            with self.server.lock:
                self.server.active += 1
                self.server.peak = max(self.server.peak, self.server.active)
            time.sleep(0.1)
            with self.server.lock:
                self.server.active -= 1
        body = b'\xff' * 49152 if self.path == '/binary' else b'ok'
        self.wfile.write(b'HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n' % len(body) + body)

    def do_HEAD(self):
        self.wfile.write(b'HTTP/1.1 200 OK\r\nContent-Length: 12\r\n\r\n')

    def do_POST(self):
        body = self.rfile.read(int(self.headers['Content-Length']))
        self.wfile.write(b'HTTP/1.1 201 Created\r\nContent-Length: %d\r\n\r\n' % len(body) + body)


def limits():
    resource.setrlimit(resource.RLIMIT_CPU, (20, 20))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def verify(child, server):
    url = f'http://127.0.0.1:{server.server_port}'

    def rpc(message, *args):
        print(json.dumps(dict(message=message, args=args)), file=child.stdin, flush=True)
        if not select.select([child.stdout], [], [], 5)[0]:
            raise TimeoutError(message)
        reply = json.loads(child.stdout.readline())
        if message == 'cancel':
            assert reply == {'accepted': True}
            return
        if 'reply' not in reply:
            raise RuntimeError(reply)
        value = reply['reply']
        return value['string'] if isinstance(value, dict) else value

    def wait(message, expected):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            value = rpc(message)
            if value == expected:
                return
            if value < 0 or (message == 'status' and value != 0):
                raise AssertionError((message, value, expected))
            time.sleep(0.003)
        raise TimeoutError((message, expected))

    def request(path, status=200, method='GET', body='', budget=2000):
        assert rpc('start', method, url + path, body, budget)
        wait('status', status)

    request('/')
    request('/chunk')
    assert rpc('text') == 'abc'
    request('/fragments')
    assert rpc('text') == 'abc'
    request('/', 201, 'POST', 'hello \u4e16\u754c')
    assert rpc('text') == 'hello \u4e16\u754c'
    request('/', 200, 'HEAD')
    assert rpc('size') == 0
    request('/binary')
    assert rpc('size') == 49152 and rpc('byte', 49151) == 255
    assert server.connections == 1, server.connections
    request('/eof')
    assert rpc('text') == 'end'
    request('/bad', -1)
    request('/truncated', -1)
    request('/overflow', -1)
    request('/wait', -2, budget=60)
    server.waiting.clear()
    assert rpc('start', 'GET', url + '/wait', '', 2000)
    assert server.waiting.wait(2)
    rpc('cancel')
    wait('status', -3)
    request('/')
    print('reuse, chunked, UTF-8, HEAD, binary, EOF, malformed, timeout, cancel, recovery passed')
    assert rpc('burst', url + '/burst')
    wait('completed', 16)
    before = server.connections
    start = time.monotonic()
    for _ in range(5):
        assert rpc('burst', url + '/burst')
        wait('completed', 16)
    elapsed = time.monotonic() - start
    assert server.connections == before and server.peak > 2
    print(f'80 requests; 100 ms per response; peak {server.peak}; {elapsed:.3f}s; {80 / elapsed:.1f} requests/s; no new connections')


def main():
    source = Path(__file__).resolve().parent / 'examples/client'
    with tempfile.TemporaryDirectory() as directory, Server(('127.0.0.1', 0), Handler) as server:
        binary = Path(directory) / 'client'
        subprocess.run([os.environ.get('WINGS', 'wings'), 'build-exe', source, '-o', binary],
                       check=True, timeout=45, preexec_fn=limits)
        denied = subprocess.run([binary, '--host-io', 'clock.now_ms'], stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=5, preexec_fn=limits)
        assert denied.returncode != 0 and b'io.tcp' in denied.stderr
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with subprocess.Popen([binary, '--host-io', 'io.tcp,clock.now_ms'], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True, preexec_fn=limits) as child:
            try:
                verify(child, server)
                child.stdin.close()
                assert child.wait(timeout=5) == 0
            finally:
                if child.poll() is None:
                    child.kill()
                server.shutdown()


if __name__ == '__main__':
    main()
