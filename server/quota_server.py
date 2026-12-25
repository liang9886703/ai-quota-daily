"""One in-memory snapshot, a private writer and an optional GET-only gateway."""
import argparse
import hmac
import json
import re
import time
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from selectors import DefaultSelector, EVENT_READ
from socketserver import UnixStreamServer

from quota_wire import PATH, PORT, UPLOAD_SOCKET, tail_ip, valid_costs, valid_snapshot


class Relay(HTTPServer):
    def __init__(self, address, writer, reader, *, key=None, state=None):
        self.writer, self.reader, self.key = writer, reader, key
        self.state = state if state is not None else {'snapshot': b'{"collectedAt":null,"items":[]}'}
        super().__init__(address, Handler)

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(5)
        return sock, addr


class LocalWriter(UnixStreamServer):
    """Only accessible inside the private systemd runtime directory."""
    key = reader = None
    writer = 'local'

    def __init__(self, path, state):
        self.state = state
        super().__init__(path, Handler)

    def get_request(self):
        sock, _ = super().get_request()
        sock.settimeout(5)
        return sock, (self.writer, 0)


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, body=b''):
        self.send_response(status)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def parse_request(self):
        if not super().parse_request():
            return False
        if self.server.key is not None and self.command != 'GET':
            self.reply(405)
            return False
        return True

    def do_GET(self):
        if self.path != PATH:
            return self.reply(404)
        if self.client_address[0] != self.server.reader:
            return self.reply(403)
        if self.server.key is not None:
            auth = self.headers.get('Authorization', '').encode('latin-1')
            if not hmac.compare_digest(auth, b'Bearer ' + self.server.key):
                return self.reply(403)
        raw = self.server.state['snapshot']
        data = json.loads(raw)
        if 'costs' in data and not valid_costs(data['costs'], int(time.time())):
            del data['costs']
            raw = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode()
        self.reply(200, raw)

    def do_PUT(self):
        if self.path != PATH:
            return self.reply(404)
        if self.client_address[0] != self.server.writer:
            return self.reply(403)
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 8192 or 'Transfer-Encoding' in self.headers:
                return self.reply(400)
            raw = self.rfile.read(length)
            data = json.loads(raw.decode('utf-8'))
            if len(raw) != length or not valid_snapshot(data):
                return self.reply(400)
        except (ValueError, RecursionError):
            return self.reply(400)
        self.server.state['snapshot'] = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode()
        self.reply(204)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ('--bind', '--mac', '--iphone'):
        parser.add_argument(flag, type=tail_ip)
    parser.add_argument('--port', type=int, default=PORT)
    parser.add_argument('--ssh-upload', action='store_true', help='Accept PUT on ' + UPLOAD_SOCKET)
    parser.add_argument('--read-key-file', type=Path, help='Enable GET only on 127.0.0.1:2588 behind TLS')
    args = parser.parse_args()
    private = [ip for ip in (args.bind, args.mac, args.iphone) if ip]
    if (bool(args.bind) != bool(args.mac) or (args.iphone and not args.bind)
            or len(set(private)) != len(private) or not 1 <= args.port <= 65535):
        parser.error('Private upload requires distinct --bind and --mac Tailscale IPs')
    if not (args.read_key_file or args.iphone):
        parser.error('Choose --read-key-file or a private --iphone address')
    with ExitStack() as stack:
        selector = stack.enter_context(DefaultSelector())
        state = {'snapshot': b'{"collectedAt":null,"items":[]}'}
        if args.ssh_upload:
            writer = stack.enter_context(LocalWriter(UPLOAD_SOCKET, state))
            selector.register(writer, EVENT_READ)
        if args.read_key_file:
            key = args.read_key_file.read_bytes().strip()
            if not re.fullmatch(rb'[0-9a-f]{64}', key):
                parser.error('Expected a 32-byte lowercase hex read key')
            reader = stack.enter_context(Relay(('127.0.0.1', 2588), None, '127.0.0.1', key=key, state=state))
            selector.register(reader, EVENT_READ)
        if args.bind:
            private_server = stack.enter_context(Relay((args.bind, args.port), args.mac, args.iphone, state=state))
            selector.register(private_server, EVENT_READ)
        while True:
            for ready, _ in selector.select():
                ready.fileobj.handle_request()


if __name__ == '__main__':
    main()
