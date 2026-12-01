#!/usr/bin/env python3
"""cartapi.py: the HTTP interface of the emulated SidecarTridge running md-devops v1.1.0 (docs/reference/
md-devops-protocol.md section 7, "P" below), served on 127.0.0.1 so the workers that drive the real cartridge
(sidecart.py, card.py) drive the emulator unchanged, given SIDECART_HOST=127.0.0.1:<port>.

serve(cart, lock, port=0) starts a ThreadingHTTPServer on 127.0.0.1 (port 0: a free one) on its own thread and
returns it with its port. cart is the cartemu.Cartridge that emu.py serve's loop owns; lock is the lock that loop takes
around every use of the cartridge and its Hatari link. Here the lock is held only around a call into the cartridge
(runner_post, runner_result, runner_idle, debug_info, debug_log, uptime_ms, open_on_st): never while a socket is read
or written, never while a file or folder of the card is read, written, listed, renamed or deleted, and never while a
handler waits for the ST.

What is served, in P's terms (every endpoint the two workers call): GET /api/v1/ping, /system/health,
/gemdrive/volume, /gemdrive/files (the listing), GET, HEAD, PUT and DELETE /gemdrive/files/<rel>, POST
/gemdrive/files/<rel>/rename, POST and DELETE /gemdrive/folders/<rel>, POST /gemdrive/folders/<rel>/rename, GET
/debug and /debug/log, and the runner: GET /runner, POST run, load, exec, unload, cd, res, reset, adv/meminfo,
adv/jump, adv/load, GET meminfo and adv. /debug/test/* (no worker calls it; debug builds only) answers 404 as an
unknown path does. The runner's checks, records and waits are the Cartridge's (runner_post); this layer adds what P
7.3.0, 7.3.2 and 7.4 give the HTTP side:
- the request path cut to 191 bytes, silently; then the request-level checks, whatever the path: no Host header 400
  bad_request, a chunked body 411 length_required; then a PUT under /api/v1/gemdrive/files/ goes to its own handler
  (P 7.4.5: no card test, no 256-byte cap); then a POST or PUT whose Content-Length is above 256 413
  payload_too_large (the streaming adv/load is exempt);
- then the router: 503 no_sd_card for a path under /api/v1/gemdrive, or starting /api/v1/runner/load or
  /api/v1/runner/run, when the card folder is missing; 404 not_found for an unknown path or runner action; 405 with
  Allow for a wrong method on a known one (P 7.4.0's strings: "GET, HEAD" on the exact routes, "GET, HEAD, DELETE"
  on a file, "POST, DELETE" on a folder, "POST" on a rename and the runner's POST actions, "GET" on meminfo and adv);
- the JSON body of run, load, cd, res, adv/jump and the renames is read key by key when the handler reaches it
  (cartemu RequestBody), so 411 (Content-Length 0), 415 (Content-Type not starting application/json, any case) and
  422 bad_json (P 7.3.2's scanner: JsonBody) answer in P 7.3.3's and 7.4.7's order;
- adv/load's query (address, size; percent-decoded) and its raw body (read before the request is posted, at most
  4 MiB and one byte, so the cartridge's own 411 and 413 apply);
- the card routes as P 7.4.0 to 7.4.8 give them, each path through P 7.4.0's pipeline (cartemu.percent_decode and
  normal_path, the same functions the runner's paths use) and its 8.3 rule where P applies it, then to the host
  through cartfs.host_path (the one resolver GEMDRIVE uses: components matched by short name or, ignoring case, host
  name; a path that leads outside the card folder through a link is refused there and answered as an entry the card
  does not have, 404 not_found, nothing read or written outside); listings name each entry by its cartfs short name;
  uploads open with O_NOFOLLOW; a file the ST holds open (a GEMDRIVE handle) or a read-only one is not deleted (409);
- one shared body flag (Server.take_transfer): a download or an upload while another download or upload is in flight
  is 503 busy with a JSON body and Retry-After: 1; a download's or upload's flag is freed in the same step as its slot
  (P 7.4.0, df68072: evaluated with the slot, so a client that has seen the end of the answer finds it free), or at
  once when it is refused before its bytes start; adv/load holds the flag while its body comes in;
- at most two connections (P 7.4.0): a third is aborted at accept (a reset, no answer); whether a slot is still held
  is decided at each accept from the socket's own state (Server.held), never from whether a handler thread has
  ended, by P 7.4.0's release rules: an ordinary answer (and an upload's, adv/load's, an empty download's, the
  listing's) holds its slot until its last byte is acknowledged (Linux tcp_info bytes_acked) or the peer has closed;
  a download with a body until its last byte is queued with the socket (acknowledged plus TIOCOUTQ); a HEAD of a
  download or a listing is free at once; /debug/log until the client closes or a write fails; a connection that gets
  no answer is free as the server closes it; a request or upload body with no traffic for IDLE_S (20 s) is closed;
- every response: the status line, then Server: md-devops/<version>, Connection: close, any extra header
  (Retry-After, Allow, Location, Content-Range), Content-Type, Content-Length (the chunked listing and debug stream:
  Transfer-Encoding: chunked instead); every JSON body ends with a line feed; errors are {"ok":false,"code","message"};
  HEAD is GET with the body suppressed;
- the RP's defects that a client can see, copied (QUIRKS).
As on the RP (P 7.3.4: one handler at a time), a request that is not the runner's waits while a runner handler waits
or runner requests are queued; the runner's own requests queue inside the Cartridge. A handler waiting for its answer
polls for it every WAIT_STEP_S without the lock. A client that has gone keeps its handler waiting until the answer is
there (so the Cartridge never keeps an answer nobody takes); the failed write is recorded in Server.notes.
ping answers exactly the device's {"ok", "version", "uptime_s"} (P 7.4.1: version "v" + the ROM's, as the real
cartridge says "v1.1.0"; ruling 37); system/health P 7.4.2's keys (the same version), the
hardware-bound ones and build null (HEALTH_NULL) and "emulated": true; volume the host volume the card folder is on, fs_type
UNKNOWN. The debug window is not emulated (Cartridge.debug_info, debug_log): /debug/log is a chunked stream that
carries what debug_log gives and, as on the RP, never sends its last chunk.

Gaps / not covered: the HTTP status line, the reason phrases and the 405 and parse-failure error codes are this
module's (P gives the codes of 400, 404, 411, 413, 415, 416, 422 and 503 only); a Content-Length that is not a decimal
number is answered 400 bad_request here (P Gaps item 11: not analysed); how the real scanner treats a body that ends
before the sought key is found, a nested value, and a key holding an escape is P's description read literally
(JsonBody); adv/load reads its whole body before the first chunk goes to the ST, where the RP streams it as it
arrives; P Gaps item 11 leaves open whether the real RP can serve two requests while one waits, so the one-handler
rule here follows the firmware's comment, as the Cartridge does; the non-runner gate polls (a request already past it
can overlap a runner handler that starts later), and the request-level checks answer at once even while a runner
handler waits, where the RP would not read the request until the wait ends. The card routes: "the files prefix" of
P 7.4.5 is taken as /api/v1/gemdrive/files/ (with its slash); the 191-byte cut is applied to the whole request target,
query included; the busy flag is tested and taken in one step at the handler's first check, where the RP tests there
and takes it later (a request in that window answers 503 here); a host folder has no hidden or system attribute, so
names starting with "." and links leading out are left out of listings (cartfs.entries), and the order is host-name
order (a FAT card gives directory order); listing chunks split at 1,024-byte boundaries of the whole body, not where the
RP's staging buffer fills; the 48-byte drop sends nothing, not even the queued headers (P 7.4.4 step 7: whether they
reach the client is not determined; this is the simplest reading, lead ruling);
a Range header whose numbers are not decimal digits is 416 here (P: "a plain integer conversion", not traced
further); a write error mid-upload deletes the file, as P's "error" in the partial-upload rule is read here; a folder
delete does not test for a search the ST holds open in it (only file handles are tracked); a link inside the card
folder that is replaced between the resolver's check and the call that follows is not guarded (the card folder is the
owner's); free_b is the space this process may use (statvfs f_bavail); a card folder that disappears mid-transfer is
answered by the host's own errors (500 disk_error or 503 no_sd_card when the folder is gone by the time it is mapped).
The idle rule (P 7.4.0) is a socket timeout on the request and an upload body: it closes after exactly IDLE_S, where
the RP's 4-second sweeper closes between 20 and 24 s, and it does not run while a handler waits for the ST or while an
answer waits to be acknowledged (P counts no traffic in either direction; here such a connection is held until the
peer acknowledges or closes, or the kernel gives up). lwIP's retransmission give-up is not modelled (P: its timing not
determined); the host kernel's own give-up applies instead. The idle-limit test
(test_a_silent_connection_is_closed_after_the_idle_limit) failed once during task 5 and passed 5 of 5 when rerun; that
failure's output was not kept and its cause was never traced (lead ruling 37 (d)).
"""
import collections
import errno
import fcntl
import http.server
import json
import os
import select
import socket
import stat
import struct
import sys
import termios
import threading
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cartemu  # noqa: E402
import cartfs  # noqa: E402

API = "/api/v1"
BODY_LIMIT = 256                   # P 7.3.0: a POST or PUT body above this is 413, the streaming routes excepted
STREAM_MAX = cartemu.BODY_MAX      # P 7.3.6: adv/load takes at most 4 MiB
WAIT_STEP_S = 0.005                # how often a waiting handler looks for its answer (never holding the lock)
DEBUG_STEP_S = 0.2                 # how often the debug stream looks for bytes and for its client
DRAIN_S, DRAIN_MAX = 2.0, 8 * 1024 * 1024   # after an answer: unread request bytes taken, so the close is no reset
MAX_CONNECTIONS = 2                # P 7.4.0: a third connection is aborted at accept
TARGET_MAX = 191                   # P 7.4.0: the request path is cut to this many bytes, silently
PATH_BUFFER = 192                  # P 7.4.0: a normalised path and its terminator must fit this
PUT_MAX = 4 * 1024 * 1024          # P 7.4.5: exactly 4 MiB is accepted
IDLE_S = 20.0                      # P 7.4.0: a connection with no traffic this long is closed (debug log exempt)
TCPI_BYTES_ACKED = 120             # Linux struct tcp_info: tcpi_bytes_acked (u64) at this offset
PEER_GONE = (6, 7, 8, 9, 11)       # Linux TCP states after the peer's FIN or a reset: TIME_WAIT, CLOSE, CLOSE_WAIT,
                                   # LAST_ACK, CLOSING (tcpi_state, the first byte of struct tcp_info)
COPY_STEP = 64 * 1024              # bytes per read or write of a transfer (never under the lock)
LISTING_MAX = 1000                 # P 7.4.4 step 11
LISTING_OPEN_MAX = 80              # P 7.4.4 step 7: the opening text must fit below this
LISTING_CHUNK = 1024               # P 7.4.4 step 8: the staging buffer
FILES, FOLDERS = API + "/gemdrive/files", API + "/gemdrive/folders"
EXACT_ROUTES = ("ping", "system/health", "gemdrive/volume", "gemdrive/files", "debug", "debug/log")
NAME_BAD = frozenset(b'"*/:<>?\\|+,;=[]')        # P 7.4.0's 8.3 rule

# P 7.3.0: the runner's actions and the method each allows ("" is GET /api/v1/runner, the state)
RUNNER_METHODS = {"": "GET, HEAD", "run": "POST", "load": "POST", "exec": "POST", "unload": "POST", "cd": "POST",
                  "res": "POST", "reset": "POST", "meminfo": "GET", "adv": "GET", "adv/meminfo": "POST",
                  "adv/jump": "POST", "adv/load": "POST"}
JSON_ACTIONS = ("run", "load", "cd", "res", "adv/jump")      # the actions that read a JSON body (P 7.3.3)
NO_CARD_PREFIXES = (API + "/runner/load", API + "/runner/run")   # P 7.3.0: 503 no_sd_card before the handler

# The RP's HTTP side defects this layer copies (P Gaps item 3): key -> (P section, what is copied)
QUIRKS = {
    "state_unescaped": ("7.3.1", "GET /api/v1/runner writes cwd and last_path into the JSON without escaping, so a "
                                 "path holding a double quote or a backslash makes the body invalid JSON"),
    "listing_48_drop": ("7.4.4", "a listing whose normalised path is 48 bytes or more ends with the connection "
                                 "closed and no answer"),
    "listing_1000_truncated": ("7.4.4", "a folder of exactly 1,000 entries is listed with truncated true"),
    "put_partial_deleted": ("7.4.5", "an upload whose body ends early leaves no file, not even the one it replaced"),
    "folder_rename_same_unchecked": ("7.4.7", "a folder renamed to itself answers 200 before the source is looked "
                                              "for, so it succeeds for a folder that does not exist"),
}

# P 7.4.2's hardware-bound keys (lead ruling, task 5): the emulator has no RP2040, so each is JSON null, never an
# invented number; "emulated": true marks the answer. build is null too: the ST-side image does not carry the RP's
# build text.
HEALTH_NULL = ("heap", "stack", "code_in_ram", "reset", "watchdog", "rom3_overruns", "debugcap_dropped",
               "usbcdc_dropped", "wifi")

ERROR_CODES = {400: "bad_request", 404: "not_found", 405: "method_not_allowed", 408: "request_timeout",
               411: "length_required", 413: "payload_too_large", 414: "uri_too_long",
               431: "header_fields_too_large", 501: "not_implemented", 505: "http_version_not_supported"}


def refusal(status, code, message, headers=None):
    """P 7.1: an error answer as the Cartridge gives one: {"status", "body", "headers"}"""
    return {"status": status, "body": {"ok": False, "code": code, "message": message}, "headers": dict(headers or {})}


def encode(body):
    """a JSON body as the RP writes it: compact, then a line feed (P 7.3.0)"""
    return json.dumps(body, separators=(",", ":")).encode() + b"\n"


def encode_state(body):
    """P 7.3.1's state body, in its key order, cwd and last_path written as they are (QUIRKS state_unescaped)"""
    parts = []
    for k, v in body.items():
        if k in ("cwd", "last_path") and isinstance(v, str):
            parts.append(b'"' + k.encode() + b'":"' + v.encode("latin-1") + b'"')
        else:
            parts.append(json.dumps(k).encode() + b":" + json.dumps(v).encode())
    return b"{" + b",".join(parts) + b"}\n"


# ---- P 7.3.2's JSON scanner

class BadJson(ValueError):
    pass


WS = b" \t\r\n"
ESCAPES = {ord('"'): b'"', ord("\\"): b"\\", ord("/"): b"/", ord("n"): b"\n", ord("t"): b"\t", ord("r"): b"\r"}


def _ws(raw, i):
    while i < len(raw) and raw[i] in WS:
        i += 1
    return i


def _string(raw, i):
    """the string starting at raw[i] (a double quote) -> (its decoded bytes, the index after it). The six escapes of
    P 7.3.2 are decoded; any other escape, and a body that ends inside the string, is BadJson"""
    i += 1
    out = bytearray()
    while i < len(raw):
        c = raw[i]
        if c == 0x22:
            return bytes(out), i + 1
        if c == 0x5C:
            esc = ESCAPES.get(raw[i + 1]) if i + 1 < len(raw) else None
            if esc is None:
                raise BadJson("an escape other than \\\" \\\\ \\/ \\n \\t \\r")
            out += esc
            i += 2
            continue
        out.append(c)
        i += 1
    raise BadJson("the body ends inside a string")


def _skip_value(raw, i):
    """past a value that is not a string (number, literal, object, array; the strings inside it scanned as above) ->
    the index of the comma or closing brace after it"""
    depth = 0
    while i < len(raw):
        c = raw[i]
        if c == 0x22:
            _, i = _string(raw, i)
            continue
        if c in b"{[":
            depth += 1
        elif c in b"}]":
            if depth == 0:
                return i
            depth -= 1
        elif c == 0x2C and depth == 0:
            return i
        i += 1
    raise BadJson("the body ends inside a value")


def scan(raw, key):
    """P 7.3.2: the decoded bytes of the string value of key in a flat JSON object, None when the key is missing or its
    value is not a string. BadJson when the body does not start with "{" (after white space), ends before the sought
    value is complete, or holds an escape the scanner does not know in any string it passes over. The first match
    ends the scan: nothing after it is looked at."""
    i = _ws(raw, 0)
    if i >= len(raw) or raw[i] != 0x7B:
        raise BadJson("the body is not a JSON object")
    i += 1
    while True:
        i = _ws(raw, i)
        if i >= len(raw):
            raise BadJson("the body ends inside the object")
        if raw[i] == 0x7D:
            return None
        if raw[i] != 0x22:
            raise BadJson("a key is not a string")
        name, i = _string(raw, i)
        i = _ws(raw, i)
        if i >= len(raw) or raw[i] != 0x3A:
            raise BadJson("a key without a colon")
        i = _ws(raw, i + 1)
        if i >= len(raw):
            raise BadJson("the body ends before a value")
        if raw[i] == 0x22:
            value, i = _string(raw, i)
            if name == key:
                return value
        else:
            i = _skip_value(raw, i)
            if name == key:
                return None
        i = _ws(raw, i)
        if i >= len(raw):
            raise BadJson("the body ends inside the object")
        if raw[i] == 0x7D:
            return None
        if raw[i] != 0x2C:
            raise BadJson("neither a comma nor a closing brace after a value")
        i += 1


class JsonBody(cartemu.RequestBody):
    """the body of run, load, cd, res and adv/jump (P 7.3.3), read when the handler reaches it: 411 length_required for
    Content-Length 0 (or none), 415 unsupported_media unless Content-Type starts with application/json (any case), 422
    bad_json from the scanner; the value decoded as the Cartridge reads it (UTF-8 with surrogate escapes, so its bytes
    come back unchanged)"""

    def __init__(self, raw, content_type, length):
        self.raw, self.content_type, self.length = raw, content_type or "", length

    def get(self, key):
        if not self.length:
            raise cartemu.BodyRefused(refusal(411, "length_required", "the request needs a body"))
        if not self.content_type.lower().startswith("application/json"):
            raise cartemu.BodyRefused(refusal(415, "unsupported_media", "the body must be application/json"))
        try:
            v = scan(self.raw, key.encode("ascii"))
        except BadJson as e:
            raise cartemu.BodyRefused(refusal(422, "bad_json", str(e))) from None
        return None if v is None else v.decode("utf-8", "surrogateescape")


# ---- the server

class Server(http.server.ThreadingHTTPServer):
    """one emulated cartridge's HTTP interface on 127.0.0.1"""
    daemon_threads = True

    def __init__(self, cart, lock, port, notify):
        self.cart, self.lock, self.notify = cart, lock, notify
        self.closing = threading.Event()
        self.notes = collections.deque(maxlen=500)      # request lines and anything that went wrong on a connection
        self.server_header = f"md-devops/{cart.info.version}"
        self.slots = threading.Lock()                   # guards conns and their slots (never the cartridge's lock)
        self.conns = {}                                 # id(socket) -> Slot: every connection not yet closed here
        self.idle_s = IDLE_S
        super().__init__(("127.0.0.1", port), Handler)

    def held(self, slot):
        """P 7.4.0 "When a connection slot is released", evaluated now from the socket's own state (never from
        whether a handler thread has run or ended): False once the device would have released the slot"""
        if slot.kind == "now":
            return False
        if slot.kind is None:                       # the request is still being handled (or waits for the ST)
            return True
        sock = slot.sock
        try:
            if slot.kind in ("acked", "queued"):
                acked = struct.unpack_from("Q", sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_INFO, 256),
                                           TCPI_BYTES_ACKED)[0]
                if slot.kind == "queued":           # written to the socket: acknowledged plus still in its queue
                    acked += struct.unpack("i", fcntl.ioctl(sock.fileno(), termios.TIOCOUTQ, b"\0" * 4))[0]
                if acked >= slot.total:
                    return False
            return not peer_closed(sock)            # the peer closed first: released at once
        except OSError:                             # the socket is dead
            return False

    def describe(self, slot):
        """one connection's slot as the abort note records it: its condition and the socket state it was judged on"""
        sock = slot.sock
        parts = [f"fd {sock.fileno()}", f"kind {slot.kind}", f"total {slot.total}"]
        try:
            info = sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_INFO, 256)
            parts.append(f"tcp state {info[0]}")
            parts.append(f"acked {struct.unpack_from('Q', info, TCPI_BYTES_ACKED)[0]}")
            parts.append(f"outq {struct.unpack('i', fcntl.ioctl(sock.fileno(), termios.TIOCOUTQ, b'0' * 4))[0]}")
            parts.append("peer closed" if peer_closed(sock) else "peer open")
        except OSError as e:
            parts.append(f"socket error {e}")
        parts.append("held" if self.held(slot) else "free")
        return ", ".join(parts)

    def connections(self):
        """the slots held now (P 7.4.0)"""
        with self.slots:
            return sum(1 for c in self.conns.values() if self.held(c))

    def release_when(self, sock, kind, total=0):
        """the condition under which this connection's slot is free (see held): "acked" once total bytes written
        to it are acknowledged, "queued" once total bytes have been handed to the socket, "debug" when the peer
        closes, "now" at once"""
        with self.slots:
            slot = self.conns.get(id(sock))
            if slot is not None:
                slot.kind, slot.total = kind, total

    def release_unanswered(self, sock):
        with self.slots:
            slot = self.conns.get(id(sock))
            if slot is not None and slot.kind is None:
                slot.kind = "now"

    def process_request(self, request, client_address):
        """P 7.4.0: a third connection is aborted at accept (a reset, no answer)"""
        with self.slots:
            full = sum(1 for c in self.conns.values() if self.held(c)) >= MAX_CONNECTIONS
            if not full:
                self.conns[id(request)] = Slot(request)
            table = "; ".join(f"[{self.describe(c)}]" for c in self.conns.values()) if full else ""
        if full:
            self.note(f"{client_address[0]}:{client_address[1]}: a third connection, aborted; slots: {table}")
            request.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            request.close()
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.shutdown_request(request)
            raise

    def shutdown_request(self, request):
        """the server's close: the slot is free (if it was not already) as the socket closes"""
        with self.slots:
            self.conns.pop(id(request), None)
        super().shutdown_request(request)

    def body_busy(self, sock):
        """P 7.4.5, 7.4.6 with 7.4.0 (df68072): the shared body flag is held by another connection; a connection's
        flag is freed in the same step as its slot, so it counts only while that slot is held (Server.held)"""
        return any(c.transfer and self.held(c) for c in self.conns.values() if c.sock is not sock)

    def take_transfer(self, sock):
        """the shared body flag, when it is free -> True; False when another connection holds it"""
        with self.slots:
            slot = self.conns.get(id(sock))
            if slot is None or self.body_busy(sock):
                return False
            slot.transfer = True
            return True

    def hold_transfer(self, sock):
        """the shared body flag set whatever it was (adv/load: P 7.3.6 has no busy test of its own)"""
        with self.slots:
            slot = self.conns.get(id(sock))
            if slot is not None:
                slot.transfer = True

    def end_transfer(self, sock):
        """the flag cleared before the slot is freed: adv/load once its body is in, and a download or upload refused
        before its bytes start (the RP takes the flag later, P 7.4.5, 7.4.6)"""
        with self.slots:
            slot = self.conns.get(id(sock))
            if slot is not None:
                slot.transfer = False

    def note(self, text):
        self.notes.append(f"{time.strftime('%H:%M:%S')} {text}")

    def wake(self):
        """tell serve's loop the cartridge has writes for the ST (its next poll hands them over)"""
        if self.notify is not None:
            self.notify()

    def shutdown(self):
        self.closing.set()
        super().shutdown()

    def server_close(self):
        self.closing.set()
        super().server_close()


def peer_closed(sock):
    """True when the peer has closed (its FIN or a reset has arrived), read from the socket's TCP state; never reads
    the socket, so it cannot block or race the handler thread reading it (a socket the kernel no longer knows
    raises OSError)"""
    return sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_INFO, 1)[0] in PEER_GONE


def release(info):
    """P 7.4.1: the version text a v<version> build gives, as the real cartridge says it ("v1.1.0", ruling 37)"""
    return "v" + info.version


class Slot:
    """one connection's slot: kind None while its request is handled, then its release condition; transfer: this
    connection holds the shared body flag"""
    __slots__ = ("sock", "kind", "total", "transfer")

    def __init__(self, sock):
        self.sock, self.kind, self.total, self.transfer = sock, None, 0, False


def serve(cart, lock, port=0, *, notify=None):
    """the HTTP interface of cart on 127.0.0.1:port (0: a free port), served on its own thread -> (server, port).
    notify, when given, is called (without the lock) after each runner request is posted, so serve's loop polls the
    cartridge at once. End it with server.shutdown() and server.server_close()."""
    srv = Server(cart, lock, port, notify)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, name="cartapi", daemon=True).start()
    return srv, srv.server_address[1]


class Gone(Exception):
    """the client closed its connection before its answer was written"""


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        self.dispatch()

    do_HEAD = do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_GET

    def log_message(self, fmt, *args):
        self.server.note(f"{self.address_string()} {fmt % args}")

    def setup(self):
        """P 7.4.0's idle rule while the request comes in: no traffic for Server.idle_s and the connection is closed"""
        super().setup()
        self.connection.settimeout(self.server.idle_s)

    def head(self, status, headers):
        """the status line and headers, in the order given, and the blank line"""
        lines = [f"{self.protocol_version} {status} {self.responses.get(status, ('',))[0]}"]
        lines += [f"{k}: {v}" for k, v in headers]
        return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")

    def send(self, data, kind):
        """data written as the whole of this connection's answer, the slot released per P 7.4.0 (kind: see
        Server.release_when) once data is acknowledged or queued; no idle limit while it is written"""
        self.connection.settimeout(None)
        self.server.release_when(self.request, kind, len(data))
        self.wfile.write(data)
        self.wfile.flush()

    # ---- answers

    def answer(self, res):
        """write a {"status", "body", "headers"} answer as P 7.3.0 has every response written"""
        if res["body"] is None:
            data = b""
        elif res.get("state"):
            data = encode_state(res["body"])
        else:
            data = encode(res["body"])
        head = self.head(res["status"], [("Server", self.server.server_header), ("Connection", "close"),
                                         *res.get("headers", {}).items(), ("Content-Type", "application/json"),
                                         ("Content-Length", str(len(data)))])
        try:
            self.send(head + (data if self.command != "HEAD" else b""), "acked")      # P 7.4.0: an ordinary answer
        except (BrokenPipeError, ConnectionResetError) as e:
            self.server.note(f"{self.requestline!r}: the client went before its {res['status']} answer ({e})")
            self.close_connection = True
            return
        self.log_request(res["status"], len(data))

    def send_error(self, code, message=None, explain=None):
        """what the request parser refuses (a bad request line, a header too long, an unknown method): P 7.1's error
        envelope"""
        self.close_connection = True
        self.answer(refusal(code, ERROR_CODES.get(code, "bad_request"), message or explain or "refused"))

    def finish(self):
        """after the answer: the write side closed, then the bytes the client still sends taken (up to DRAIN_S and
        DRAIN_MAX), so closing never resets a client that is still sending a body that was refused. A connection
        that got no answer (dropped, timed out by the idle rule, its client gone) is being closed by the server:
        its slot is free now"""
        self.server.release_unanswered(self.request)
        try:
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            end, taken = time.monotonic() + DRAIN_S, 0
            while taken < DRAIN_MAX:
                left = end - time.monotonic()
                if left <= 0 or not select.select([self.connection], [], [], left)[0]:
                    break
                got = self.connection.recv(65536)
                if not got:
                    break
                taken += len(got)
        except OSError as e:
            self.server.note(f"closing a connection: {e}")
        super().finish()

    # ---- the request

    def dispatch(self):
        res = self.route()
        if res is not None:
            self.answer(res)
        self.close_connection = True

    def route(self):
        """P 7.3.0, 7.4.0: the request-level checks, the PUT of a file, then the router; -> the answer, or None when it
        was written already (or the connection is dropped with no answer)"""
        method = self.command
        target = self.path.encode("latin-1", "replace")[:TARGET_MAX].decode("latin-1")   # P 7.4.0: cut, silently
        if self.headers.get("Host") is None:
            return refusal(400, "bad_request", "no Host header")
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            return refusal(411, "length_required", "chunked bodies are not taken; send a Content-Length")
        length = self.headers.get("Content-Length")
        if length is not None:
            if not length.strip().isdigit():
                return refusal(400, "bad_request", f"Content-Length {length!r} is not a byte count")
            length = int(length)
        self.length = length
        path, _, query = target.partition("?")
        if method == "PUT" and path.startswith(FILES + "/"):
            if not self.my_turn():                                       # P 7.3.4: one handler at a time
                return None
            return self.put_file(path[len(FILES) + 1:], query)          # P 7.4.5: before the router
        streaming = method == "POST" and path == API + "/runner/adv/load"
        if method in ("POST", "PUT") and (length or 0) > BODY_LIMIT and not streaming:
            return refusal(413, "payload_too_large", f"the body is {length} bytes; at most {BODY_LIMIT}")
        if path == API + "/runner" or path.startswith(API + "/runner/"):
            return self.runner(path[len(API + "/runner/"):] if path != API + "/runner" else "", path, query)
        if path.startswith(API + "/gemdrive") and not os.path.isdir(self.server.cart.card):
            return refusal(503, "no_sd_card", "no card")                 # P 7.1: before the route is looked at
        get = method in ("GET", "HEAD")
        if path.startswith(API + "/") and path[len(API) + 1:] in EXACT_ROUTES:
            if not get:
                return refusal(405, "method_not_allowed", f"{path} takes GET or HEAD", {"Allow": "GET, HEAD"})
            name = path[len(API) + 1:]
            handler = {"ping": self.ping, "system/health": self.health, "gemdrive/volume": self.volume,
                       "gemdrive/files": lambda: self.listing(query), "debug": self.debug,
                       "debug/log": self.debug_log}[name]
            return handler() if self.my_turn() else None
        for prefix, kind in ((FILES + "/", "file"), (FOLDERS + "/", "folder")):
            if not path.startswith(prefix):
                continue
            rel = path[len(prefix):]
            if rel == "rename" or rel.endswith("/rename"):
                if method != "POST":
                    return refusal(405, "method_not_allowed", "rename takes POST", {"Allow": "POST"})
                go = lambda: self.rename(kind, rel[:-len("rename")])
            elif not rel:
                return refusal(404, "not_found", f"no {kind} named")
            elif kind == "file" and get:
                go = lambda: self.download(rel)
            elif method == "DELETE":
                go = lambda: self.delete(kind, rel)
            elif kind == "folder" and method == "POST":
                go = lambda: self.make_folder(rel)
            else:
                allow = "GET, HEAD, DELETE" if kind == "file" else "POST, DELETE"
                return refusal(405, "method_not_allowed", f"{path} takes {allow}", {"Allow": allow})
            return go() if self.my_turn() else None
        return refusal(404, "not_found", f"no route {path}")

    def body(self, limit):
        """the request body, at most limit bytes of it (the rest is taken after the answer: finish)"""
        n = min(self.length or 0, limit)
        data = self.rfile.read(n) if n else b""
        if len(data) < n:
            raise Gone(f"the body ended after {len(data)} of {n} bytes")
        return data

    def my_turn(self):
        """P 7.3.4: nothing else runs while a runner handler waits: wait (without the lock) until the runner's one
        handler is free; False when the server closes first"""
        while True:
            with self.server.lock:
                if self.server.cart.runner_idle():
                    return True
            if self.server.closing.wait(WAIT_STEP_S):
                return False

    # ---- the runner (P 7.2, 7.3)

    def runner(self, action, path, query):
        method = "GET" if self.command == "HEAD" else self.command
        if path.startswith(NO_CARD_PREFIXES) and not os.path.isdir(self.server.cart.card):
            return refusal(503, "no_sd_card", "no card")
        allow = RUNNER_METHODS.get(action)
        if allow is None:
            return refusal(404, "not_found", f"no runner action {action!r}")
        if method != allow.split(",")[0]:
            return refusal(405, "method_not_allowed", f"{action or 'the runner state'} takes {allow}",
                           {"Allow": allow})
        try:
            if action in JSON_ACTIONS:
                args = {"body": JsonBody(self.body(BODY_LIMIT), self.headers.get("Content-Type"), self.length)}
            elif action == "adv/load":
                self.server.hold_transfer(self.request)     # P 7.4.5: the shared body flag, while the body comes in
                try:
                    args = {"data": self.body(STREAM_MAX + 1), **self.query(query, ("address", "size"))}
                finally:
                    self.server.end_transfer(self.request)
            else:
                self.body(BODY_LIMIT)            # nothing in it is read (P 7.3.3: exec, unload, reset, ...)
                args = {}
        except Gone as e:
            self.server.note(f"{self.requestline!r}: {e}")
            return None
        res = self.post(action or "state", args)
        if res is not None and action == "" and res["status"] == 200:
            res = {**res, "state": True}
        return res

    @staticmethod
    def query(query, keys):
        """the named query values, percent-decoded ("+" kept, as P 7.3.2 step 2 keeps it in paths); an absent key is
        left out"""
        out = {}
        for part in query.split("&"):
            name, eq, value = part.partition("=")
            name = urllib.parse.unquote(name)
            if eq and name in keys and name not in out:
                out[name] = urllib.parse.unquote(value, errors="surrogateescape")
        return out

    def post(self, request, args):
        """one runner request to the Cartridge (under the lock), then, for an answer that waits, its collection
        (polled without the lock) -> the answer, or None when the server closed first"""
        srv = self.server
        with srv.lock:
            res = srv.cart.runner_post(request, **args)
        srv.wake()
        if not res.get("pending"):
            return res
        ticket = res["ticket"]
        while True:
            with srv.lock:
                got = srv.cart.runner_result(ticket)
            if got is not None:
                return got
            if srv.closing.wait(WAIT_STEP_S):
                srv.note(f"{self.requestline!r}: the server closed before ticket {ticket} was answered")
                return None

    # ---- ping and the debug window (P 7.2, 6)

    def ping(self):
        with self.server.lock:
            ms = self.server.cart.uptime_ms()
        return {"status": 200, "body": {"ok": True, "version": release(self.server.cart.info),
                                        "uptime_s": ms // 1000}, "headers": {}}

    def debug(self):
        with self.server.lock:
            info = self.server.cart.debug_info()
        return {"status": 200, "body": info, "headers": {}}

    def debug_log(self):
        """P 7.4.9: a chunked octet stream of the debug bytes from the moment of connection; it never ends from this
        side (no last chunk): the connection closes when the client goes or the server closes. HEAD: the headers and
        the end marker"""
        srv = self.server
        head = self.head(200, [("Server", srv.server_header), ("Connection", "close"),
                               ("Content-Type", "application/octet-stream"), ("Transfer-Encoding", "chunked")])
        try:
            if self.command == "HEAD":
                self.send(head + b"0\r\n\r\n", "acked")
                return None
            self.send(head, "debug")                # P 7.4.0: held until the client leaves or a write fails
            while not srv.closing.wait(DEBUG_STEP_S):
                with srv.lock:
                    data = srv.cart.debug_log()
                if data:
                    self.wfile.write(b"%X\r\n%s\r\n" % (len(data), data))
                    self.wfile.flush()
                if select.select([self.connection], [], [], 0)[0] and not self.connection.recv(4096):
                    srv.note(f"{self.requestline!r}: the client closed the debug stream")
                    return None
            srv.note(f"{self.requestline!r}: the server closed with the debug stream open (no last chunk, P 7.4.9)")
        except (BrokenPipeError, ConnectionResetError) as e:
            srv.note(f"{self.requestline!r}: the debug stream's client went ({e})")
        return None

    def health(self):
        """P 7.4.2: the keys in their order; what the emulator really has (ok, version, debug, uptime_s since the
        emulated cartridge started), every hardware-bound key null (HEALTH_NULL); "emulated": true last"""
        with self.server.lock:
            ms = self.server.cart.uptime_ms()
        body = {"ok": True, "version": release(self.server.cart.info), "build": None, "debug": False,
                "uptime_s": ms // 1000}
        body.update({k: None for k in HEALTH_NULL})
        body["emulated"] = True
        return {"status": 200, "body": body, "headers": {}}

    # ---- the card folder (P 7.4.3 to 7.4.8). Every file system call here is made without the lock.

    def fs_error(self, e, what):
        """P 7.4.0 write_fs_error: no card 503 no_sd_card, ENOMEM 503 insufficient_memory, too many open files 503
        too_many_open_files, anything else 500 disk_error"""
        self.server.note(f"{self.requestline!r}: {what}: {e}")
        if not os.path.isdir(self.server.cart.card):
            return refusal(503, "no_sd_card", "no card")
        if getattr(e, "errno", None) == errno.ENOMEM:
            return refusal(503, "insufficient_memory", f"{what}: out of memory")
        if getattr(e, "errno", None) in (errno.EMFILE, errno.ENFILE):
            return refusal(503, "too_many_open_files", f"{what}: too many open files")
        return refusal(500, "disk_error", f"{what}: {e.strerror or e}")

    @staticmethod
    def pipeline(text, *, decode=True, too_long="name_too_long"):
        """P 7.4.0's path pipeline: percent-decoded once (unless decode is False), normalised; -> the normalised path
        ("/" or "/SEG/SEG"), or the refusal"""
        raw = text.encode("latin-1", "replace") if isinstance(text, str) else text
        try:
            norm = cartemu.normal_path(cartemu.percent_decode(raw) if decode else raw)
        except cartemu.BadPath as e:
            return refusal(400, "bad_path", str(e))
        if len(norm) + 1 > PATH_BUFFER:
            return refusal(400, too_long, f"the path is {len(norm)} bytes; at most {PATH_BUFFER - 1}")
        return norm

    @staticmethod
    def name_rule(norm):
        """P 7.4.0's 8.3 rule on the last component -> None, or the refusal"""
        name = norm.rsplit("/", 1)[1].encode("latin-1")
        if not name or name[:1] in (b".", b" ") or name[-1:] in (b".", b" "):
            return refusal(400, "bad_path", f"{norm}: a name may not start or end with a dot or a space")
        if name.count(b".") > 1:
            return refusal(400, "bad_path", f"{norm}: more than one dot")
        if any(c < 0x20 or c >= 0x80 or c in NAME_BAD for c in name):
            return refusal(400, "bad_path", f"{norm}: a character an 8.3 name cannot hold")
        stem, _, ext = name.partition(b".")
        if not stem:
            return refusal(400, "bad_path", f"{norm}: no name before the extension")
        if len(stem) > 8 or len(ext) > 3:
            return refusal(400, "name_too_long", f"{norm}: more than 8.3 characters")
        return None

    def host(self, norm):
        """the host path of a normalised card path, through cartfs (each component matched as the ST's GEMDRIVE
        matches it); None when it would leave the card folder (a link leading out): no such entry on the card"""
        try:
            return cartfs.host_path(self.server.cart.card, [p for p in norm.split("/") if p])
        except cartfs.Refused as e:
            self.server.note(f"{self.requestline!r}: {e}")
            return None

    @staticmethod
    def stat(host):
        """os.stat of host -> the result, or None when there is no such entry; other failures raise OSError"""
        if host is None:
            return None
        try:
            return os.stat(host)
        except (FileNotFoundError, NotADirectoryError):
            return None

    def busy(self):
        return refusal(503, "busy", "another transfer is in progress", {"Retry-After": "1"})

    def volume(self):
        """P 7.4.3, for the volume the card folder is on; fs_type UNKNOWN (a host file system is none of the FAT
        kinds)"""
        try:
            v = os.statvfs(self.server.cart.card)
        except OSError as e:
            return self.fs_error(e, "the volume")
        return {"status": 200, "body": {"ok": True, "total_b": v.f_blocks * v.f_frsize,
                                        "free_b": v.f_bavail * v.f_frsize, "fs_type": "UNKNOWN"}, "headers": {}}

    def listing(self, query):
        """P 7.4.4: a chunked JSON listing; None after it is written (or the connection dropped, QUIRKS
        listing_48_drop)"""
        raw = None
        for part in query.split("&"):
            name, eq, value = part.partition("=")
            if eq and name == "path":
                raw = value
                break
        if raw:
            try:
                raw = cartemu.percent_decode(raw.encode("latin-1", "replace"))
            except cartemu.BadPath as e:
                return refusal(400, "bad_path", str(e))
            if len(raw) >= PATH_BUFFER:
                return refusal(400, "bad_path", f"the path is {len(raw)} bytes")
        norm = self.pipeline(raw or b"/", decode=False, too_long="bad_path")
        if isinstance(norm, dict):
            return norm
        host = self.host(norm)
        try:
            st = self.stat(host)
        except OSError as e:
            return self.fs_error(e, norm)
        if st is None:
            return refusal(404, "not_found", f"{norm} is not on the card")
        if not stat.S_ISDIR(st.st_mode):
            return refusal(422, "is_file", f"{norm} is a file")
        root = os.path.realpath(self.server.cart.card)
        try:
            names = cartfs.entries(host, root) if os.access(host, os.R_OK | os.X_OK) else None
        except OSError as e:
            return self.fs_error(e, norm)
        if names is None:
            return self.fs_error(PermissionError(errno.EACCES, "the folder cannot be read"), norm)
        head = self.head(200, [("Server", self.server.server_header), ("Connection", "close"),
                               ("Content-Type", "application/json"), ("Transfer-Encoding", "chunked")])
        try:
            if self.command == "HEAD":
                self.send(head + b"0\r\n\r\n", "queued")          # P 7.4.0: released once queued
                return None
            opening = b'{"ok":true,"path":"' + norm.encode("latin-1") + b'","entries":['
            if len(opening) >= LISTING_OPEN_MAX:
                self.server.note(f"{self.requestline!r}: {norm} is {len(norm)} bytes: dropped (QUIRKS listing_48_drop)")
                self.server.release_when(self.request, "now")
                return None
            items = []
            for h, short in names[:LISTING_MAX]:
                e = cartfs.entry(host, h, short)
                if e is None:
                    continue
                items.append(b'{"name":"' + e.short.encode("latin-1") + b'","size":' + str(e.size).encode()
                             + b',"is_dir":' + (b"true" if e.attr & cartfs.A_DIR else b"false")
                             + b',"mtime":"' + fat_time(e.mtime) + b'"}')
            body = (opening + b",".join(items) + b'],"truncated":'
                    + (b"true" if len(names) >= LISTING_MAX else b"false") + b"}\n")
            out = [head]
            for k in range(0, len(body), LISTING_CHUNK):
                piece = body[k:k + LISTING_CHUNK]
                out.append(b"%X\r\n%s\r\n" % (len(piece), piece))
            out.append(b"0\r\n\r\n")
            self.send(b"".join(out), "acked")                      # P 7.4.0: the listing end, once acknowledged
            self.log_request(200, len(body))
        except (BrokenPipeError, ConnectionResetError) as e:
            self.server.note(f"{self.requestline!r}: the client went during the listing ({e})")
        return None

    def download(self, rel):
        """P 7.4.6; None after the bytes are written"""
        srv = self.server
        if not srv.take_transfer(self.request):
            return self.busy()
        started = False                                 # the headers are going out: the flag stays till the close
        try:
            norm = self.pipeline(rel)
            if isinstance(norm, dict):
                return norm
            if norm == "/":
                return refusal(404, "not_found", "the root is not a file")
            host = self.host(norm)
            try:
                st = self.stat(host)
            except OSError as e:
                return self.fs_error(e, norm)
            if st is None:
                return refusal(404, "not_found", f"{norm} is not on the card")
            if stat.S_ISDIR(st.st_mode):
                return refusal(404, "is_directory", f"{norm} is a folder")
            size = st.st_size
            span = byte_range(self.headers.get("Range"), size)
            if span is False:
                return refusal(416, "range_invalid", f"the range does not fit {size} bytes",
                               {"Content-Range": f"bytes */{size}"})
            start, end = span if span else (0, size - 1)
            partial = span is not None and (start != 0 or end != size - 1)
            try:
                f = open(host, "rb")
            except OSError as e:
                return self.fs_error(e, norm)
            with f:
                count = end - start + 1 if size else 0
                hdrs = [("Server", srv.server_header), ("Connection", "close"), ("Accept-Ranges", "bytes")]
                if partial:
                    hdrs.append(("Content-Range", f"bytes {start}-{end}/{size}"))
                hdrs += [("Content-Type", "application/octet-stream"), ("Content-Length", str(count))]
                head = self.head(206 if partial else 200, hdrs)
                started = True
                try:
                    if self.command == "HEAD":
                        self.send(head, "queued")                   # P 7.4.0: a HEAD's slot is free at once
                    elif not count:
                        self.send(head, "acked")                    # an empty body: once the headers are acknowledged
                    else:
                        self.connection.settimeout(None)
                        srv.release_when(self.request, "queued", len(head) + count)   # once the last byte is queued
                        self.wfile.write(head)
                        f.seek(start)
                        left = count
                        while left:
                            data = f.read(min(COPY_STEP, left))
                            if not data:
                                srv.note(f"{self.requestline!r}: {norm} ended {left} bytes early; connection closed")
                                srv.release_when(self.request, "now")
                                break
                            self.wfile.write(data)
                            left -= len(data)
                        self.wfile.flush()
                    self.log_request(206 if partial else 200, count)
                except (BrokenPipeError, ConnectionResetError) as e:
                    srv.note(f"{self.requestline!r}: the client went during the download ({e})")
                except OSError as e:
                    srv.note(f"{self.requestline!r}: reading {norm} failed mid-body ({e}); connection closed")
                    srv.release_when(self.request, "now")                # P 7.4.0: a read error releases at once
            return None
        finally:
            if not started:
                srv.end_transfer(self.request)

    def put_file(self, rel, query):
        """P 7.4.5, in its order; the body copied to the file as it comes (never under the lock)"""
        srv = self.server
        if not srv.take_transfer(self.request):
            return self.busy()
        started = False
        try:
            if rel == "rename" or rel.endswith("/rename"):
                return refusal(405, "method_not_allowed", "rename takes POST", {"Allow": "POST"})
            if not rel:
                return refusal(404, "not_found", "no file named")
            if self.length is None:
                return refusal(411, "length_required", "an upload needs a Content-Length")
            if self.length > PUT_MAX:
                return refusal(413, "payload_too_large", f"the body is {self.length} bytes; at most {PUT_MAX}")
            norm = self.pipeline(rel)
            if isinstance(norm, dict):
                return norm
            if norm == "/":
                return refusal(409, "conflict", "the root is a folder")
            bad = self.name_rule(norm)
            if bad:
                return bad
            overwrite = "0"
            for part in query.split("&"):
                name, eq, value = part.partition("=")
                if eq and name == "overwrite":
                    try:
                        v = cartemu.percent_decode(value.encode("latin-1", "replace"))
                    except cartemu.BadPath:
                        v = None
                    if v is not None and len(v) < 8:          # a value that does not fit 8 bytes counts as absent
                        overwrite = v.decode("latin-1")
                    break
            if overwrite not in ("0", "1"):
                return refusal(400, "bad_query", f"overwrite={overwrite!r}: 0 or 1")
            host = self.host(norm)
            if host is None:
                return refusal(404, "not_found", f"{norm}: no such folder on the card")
            try:
                st = self.stat(host)
            except OSError as e:
                return self.fs_error(e, norm)
            if st is not None and stat.S_ISDIR(st.st_mode):
                return refusal(409, "is_directory", f"{norm} is a folder")
            if st is not None and overwrite == "0":
                return refusal(409, "conflict", f"{norm} is already on the card")
            try:
                fd = os.open(host, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o666)
            except (FileNotFoundError, NotADirectoryError) as e:
                if not os.path.isdir(srv.cart.card):
                    return self.fs_error(e, norm)
                return refusal(404, "not_found", f"{norm}: no such folder on the card")
            except OSError as e:
                return self.fs_error(e, norm)
            started = True                              # the body is taken: the flag stays till the close
            return self.receive(fd, host, norm, st is None)
        finally:
            if not started:
                srv.end_transfer(self.request)

    def receive(self, fd, host, norm, created):
        """the upload's body into fd; a body that ends early, or fails, leaves no file (QUIRKS put_partial_deleted)"""
        srv, left, failed, write_error = self.server, self.length, None, None
        self.connection.settimeout(srv.idle_s)          # P 7.4.0, 7.4.5: no traffic for 20 s ends the upload
        try:
            while left:
                try:
                    data = self.rfile.read1(min(COPY_STEP, left))
                except OSError as e:                    # a reset, or idle_s with nothing
                    data, failed = b"", f"the body stopped ({e})"
                if not data:
                    failed = failed or f"the body ended {left} bytes early"
                    break
                try:
                    os.write(fd, data)
                except OSError as e:
                    write_error = e
                    break
                left -= len(data)
        finally:
            try:
                os.close(fd)
            except OSError as e:
                write_error = write_error or e
        if write_error is not None or failed:
            os.unlink(host)
            if write_error is not None:
                srv.note(f"{self.requestline!r}: {norm}: writing failed ({write_error}); the file is deleted")
                return self.fs_error(write_error, norm)
            srv.note(f"{self.requestline!r}: {norm}: {failed}; the file is deleted")
            self.close_connection = True
            return None
        headers = {"Location": FILES + norm} if created else {}
        return {"status": 201 if created else 200, "body": {"ok": True, "path": norm, "size": self.length},
                "headers": headers}

    def delete(self, kind, rel):
        """P 7.4.8: DELETE files/<rel> or folders/<rel>; 204 with no body"""
        norm = self.pipeline(rel)
        if isinstance(norm, dict):
            return norm
        if norm == "/":
            return refusal(404, "not_found", "the root") if kind == "file" else refusal(409, "conflict", "the root")
        host = self.host(norm)
        try:
            st = self.stat(host)
        except OSError as e:
            return self.fs_error(e, norm)
        if st is None:
            return refusal(404, "not_found", f"{norm} is not on the card")
        is_dir = stat.S_ISDIR(st.st_mode)
        if kind == "file" and is_dir:
            return refusal(404, "is_directory", f"{norm} is a folder")
        if kind == "folder" and not is_dir:
            return refusal(404, "is_file", f"{norm} is a file")
        denied = refusal(409, "conflict", f"{norm} cannot be deleted (open on the ST, read-only, or not empty)")
        if cartfs.attributes(st) & cartfs.A_READ_ONLY:
            return denied
        if kind == "file":
            with self.server.lock:
                held = self.server.cart.open_on_st(host)
            if held:
                return denied
        try:
            (os.unlink if kind == "file" else os.rmdir)(host)
        except OSError as e:
            if e.errno in (errno.ENOTEMPTY, errno.EEXIST, errno.EACCES, errno.EPERM, errno.EBUSY):
                return denied
            return self.fs_error(e, norm)
        return {"status": 204, "body": None, "headers": {}}

    def make_folder(self, rel):
        """P 7.4.8: POST folders/<rel>; 201 with Location"""
        norm = self.pipeline(rel)
        if isinstance(norm, dict):
            return norm
        if norm == "/":
            return refusal(409, "conflict", "the root exists")
        bad = self.name_rule(norm)
        if bad:
            return bad
        host = self.host(norm)
        if host is None:
            return refusal(404, "not_found", f"{norm}: no such folder on the card")
        try:
            if self.stat(host) is not None:
                return refusal(409, "conflict", f"{norm} is already on the card")
            os.mkdir(host)
        except (FileNotFoundError, NotADirectoryError):
            return refusal(404, "not_found", f"{norm}: no such folder on the card")
        except FileExistsError:
            return refusal(409, "conflict", f"{norm} is already on the card")
        except OSError as e:
            return self.fs_error(e, norm)
        return {"status": 201, "body": {"ok": True, "path": norm}, "headers": {"Location": FOLDERS + norm}}

    def rename(self, kind, rel):
        """P 7.4.7, in its order; rel is the source as it came, with its trailing slash"""
        body = JsonBody(self.body(BODY_LIMIT), self.headers.get("Content-Type"), self.length)
        try:
            to = body.get("to")
        except cartemu.BodyRefused as e:
            return e.response
        if to is not None and len(to.encode("utf-8", "surrogateescape")) >= PATH_BUFFER:
            return refusal(422, "bad_json", "to is 192 bytes or more")
        if to is None:
            return refusal(422, "unprocessable", "the body has no string to")
        src = self.pipeline(rel)
        if isinstance(src, dict):
            return src
        if src == "/":
            return refusal(404, "not_found", "the root") if kind == "file" else refusal(409, "conflict", "the root")
        dst = self.pipeline(to.encode("utf-8", "surrogateescape"), decode=False)
        if isinstance(dst, dict):
            return dst
        bad = self.name_rule(dst) if dst != "/" else None
        if bad:
            return bad
        if dst == "/":
            return refusal(409, "conflict", "the root")
        done = {"status": 200, "body": {"ok": True, "from": src, "to": dst}, "headers": {}}
        if kind == "folder":
            if dst == src:
                return done                                         # QUIRKS folder_rename_same_unchecked
            if dst.startswith(src + "/"):
                return refusal(422, "unprocessable", f"{dst} is inside {src}")
        a = self.host(src)
        try:
            st = self.stat(a)
        except OSError as e:
            return self.fs_error(e, src)
        if st is None:
            return refusal(404, "not_found", f"{src} is not on the card")
        if kind == "file" and stat.S_ISDIR(st.st_mode):
            return refusal(404, "is_directory", f"{src} is a folder")
        if kind == "folder" and not stat.S_ISDIR(st.st_mode):
            return refusal(404, "is_file", f"{src} is a file")
        if kind == "file" and dst == src:
            return done
        b = self.host(dst)
        if b is None:
            return refusal(404, "not_found", f"{dst}: no such folder on the card")
        try:
            if os.path.lexists(b):
                return refusal(409, "conflict", f"{dst} is already on the card")
            if not os.path.isdir(os.path.dirname(b)):
                return refusal(404, "not_found", f"{dst}: no such folder on the card")
            os.rename(a, b)
        except (FileNotFoundError, NotADirectoryError):
            return refusal(404, "not_found", f"{dst}: no such folder on the card")
        except OSError as e:
            if e.errno in (errno.EEXIST, errno.ENOTEMPTY):
                return refusal(409, "conflict", f"{dst} is already on the card")
            return self.fs_error(e, src)
        return done


def fat_time(mtime):
    """P 7.4.4: a listing's mtime, YYYY-MM-DDTHH:MM:SS from the DOS time and date words (cartfs.dos_time_date: local
    time, even seconds, 1980 to 2107)"""
    t, d = cartfs.dos_time_date(mtime)
    return b"%04d-%02d-%02dT%02d:%02d:%02d" % (1980 + (d >> 9), (d >> 5) & 15, d & 31, t >> 11, (t >> 5) & 63,
                                              (t & 31) * 2)


def byte_range(header, size):
    """P 7.4.6 step 5: None without a Range header; False for a range it refuses (416); else (start, end)"""
    if header is None:
        return None
    if not header.startswith("bytes=") or "," in header or "-" not in header:
        return False
    a, _, b = header[len("bytes="):].partition("-")
    if (a and not a.isdigit()) or (b and not b.isdigit()) or (not a and not b) or not size:
        return False
    if not a:
        n = int(b)
        if n == 0:
            return False
        return max(size - n, 0), size - 1
    start = int(a)
    end = min(int(b), size - 1) if b else size - 1
    if start >= size or (b and start > int(b)):
        return False
    return start, end
