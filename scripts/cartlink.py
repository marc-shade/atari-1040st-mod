#!/usr/bin/env python3
"""cartlink.py: the Hatari side of the emulated cartridge. It turns the debugger's trace-breakpoint output (register
dumps) into complete commands and turns the host's writes into debugger files Hatari runs through its command fifo.

How a command is seen (protocol reference P 2.6 and 8): the ST code reads its token from $FA2808 at the send entry, so
the send-entry dump (d0, d1, d3-d6, a4; for the write variant also the buffer a4 points at, saved to run/cart-buf-<copy>.bin)
is held per code copy. The wait-loop dump (the "clear d0" instruction, d2 = the token) completes the command; d3-d6 are
not trusted there. Copies are kept apart because the runner's interrupt can send while the GEMDRIVE copy waits. Within
one copy the sends nest (at most NEST_MAX): the runner's copy sends both its DONE frames and its interrupt hook's
frames (P 8.2), so the hook can send between a DONE frame's send dump and its wait dump; a wait dump completes the
innermost open send of its copy. The same command sent again from its copy before its wait dump is a retry (P 2.5): it
replaces that send, it does not nest. A HELLO ($0450, P 3.4) means the ST was reset, so its send dump clears every
copy's open sends first: a send cut off by the reset can never pair with a later wait dump. A third open send in one
copy is an error and clears that copy's sends. The write variant's buffer is saved by its breakpoint before the
register dump and read when the dump comes.

The answer is a debugger file of `w` writes (and `loadbin` for blocks), results first and the token cell last (P 2.4).
The ST is held while the host works it out: each wait-loop breakpoint's file ends with `parse <run>/cart-hold`, a fifo,
so Hatari stops inside the breakpoint (no emulated time passes) until the host releases it (release: `parse` lines of
the answer files, or nothing). Without the hold the ST spent tens of milliseconds of emulated time in every wait loop
(the fifo is read once a frame), where a real RP answers far sooner; the ST's interrupts then ran on the caller's stack
under GEMDRIVE's saved registers and overwrote TOS 1.04's AUTO basepage (task 3b report). Answers that are not ready
at the hold (a --cart-latency) still go through the command fifo as `hatari-debug parse FILE`.

Gaps / not covered: the link has run against Hatari 2.6.1 only (atari/test_cart_hatari.py's cases); no other version.
A send-entry breakpoint does not hold the ST, so serve can read a send's dump after the ST has gone on. A write frame
that the runner's interrupt hook sends from the same code copy in that time saves its buffer over cart-buf-<copy>.bin
before serve has read the first one's, and the first command then carries the hook's bytes. By the task 4 review's
reading only two MEMINFO write frames can overlap that way; no Hatari run provoked it.
The hold relies on two things seen with Hatari 2.6.1 only: its parse of a fifo blocks until a writer closes it, and the
breakpoint's register dump reaches serve's pipe before Hatari blocks. A signal that interrupted Hatari's open of the
hold would let the ST run on unanswered (Hatari prints "Interrupted system call"); serve then reports the failed
release and sends the answer through the fifo.
Reading a write variant's buffer at its send dump relies on Hatari 2.6.1 running a breakpoint file's lines in order
(savebin done before r prints); write frames from GEMDRIVE and the runner were paired that way in the task 4 runs. A
hook frame nested inside a DONE frame of the same copy is covered by unit tests only: no Hatari run provoked one.
"""
import errno
import os
import re
import stat
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from cartemu import HELLO, CartError, Command, TOKEN_CELL  # noqa: E402

REG_LINE = re.compile(r"\b([DA][0-7]) ([0-9A-Fa-f]{8})\b")
PC_LINE = re.compile(r"^([0-9A-Fa-f]{8}) [0-9A-Fa-f]{4}\b")
SEND_FILE = "cart-r.ini"                                   # the send entries: registers only
WAIT_FILE = "cart-wait.ini"                                # the wait loops: registers, then the hold
HOLD = "cart-hold"                                         # the fifo the wait loops' parse blocks on
HOLD_OPEN_S = 5.0                                          # how long a release waits for Hatari to open the hold
# sends of one code copy that can be open at once: a foreground send and one interrupt hook's send nested inside it
# (the runner's copy sends both its DONE frames and its hook's frames, P 8.2; the hook sits at one vector, P 5.5)
NEST_MAX = 2
BROKEN = object()                                          # a write send whose buffer could not be read


def wsend_file(copy):
    return f"cart-wsend-{copy}.ini"


def buf_name(copy):
    return f"cart-buf-{copy}.bin"                          # one per code copy: copies can interleave


KEPT = ("d0", "d1", "d3", "d4", "d5", "d6", "a4")


def trace_files(info, run):
    """The debugger files the breakpoints run: {path: text}. All print the registers; each copy's write-send file also
    saves the buffer the command carries (a4, d6 & $ffff bytes: the length is masked first, as the ST code does) to
    that copy's own file."""
    files = {os.path.join(run, SEND_FILE): "r\n", os.path.join(run, WAIT_FILE): f"r\nparse {os.path.join(run, HOLD)}\n"}
    for s in info.sites:
        # the buffer first: Hatari runs the lines in order, so the file is complete before the dump reaches the link,
        # which reads it at the dump (a nested send of the same copy writes the same file next)
        files[os.path.join(run, wsend_file(s.copy))] = (
            f'savebin {os.path.join(run, buf_name(s.copy))} "a4" "d6 & $ffff"\nr\n')
    return files


def debugger_script(info, run):
    lines = []
    for s in info.sites:
        entries = ((s.send, SEND_FILE), (s.wsend, wsend_file(s.copy)), (s.wait[0], WAIT_FILE), (s.wait[1], WAIT_FILE))
        for addr, name in entries:
            lines.append(f"b pc & $ffffff = ${addr:x} :trace :file {os.path.join(run, name)}")
    return "\n".join(lines) + "\n"


class Link:
    def __init__(self, info, run):
        self.run = run
        self._at = {}                     # address -> (copy, kind): "send" | "wsend" | "wait" | "wwait"
        for s in info.sites:
            for addr, kind in ((s.send, "send"), (s.wsend, "wsend"), (s.wait[0], "wait"), (s.wait[1], "wwait")):
                self._at[addr] = (s.copy, kind)
        self._pending = {}                # copy -> [(write, regs, buffer)]: its open sends, innermost last
        self._regs = {}
        self._n = 0
        self._held = False                # a wait-loop dump came: Hatari waits on the hold until release()
        self.release_timeout = HOLD_OPEN_S
        os.makedirs(run, exist_ok=True)
        hold = os.path.join(run, HOLD)
        self._drop(hold)                  # a fresh fifo: nothing written for an earlier run can be read
        os.mkfifo(hold, 0o600)
        for s in info.sites:                # a buffer file left by an earlier run must never pass for a new one
            self._drop(os.path.join(run, buf_name(s.copy)))
        for path, text in trace_files(info, run).items():
            with open(path, "w") as f:
                f.write(text)

    def feed(self, line):
        """One line of Hatari output. Returns the Command when a wait-loop dump completes one, else None. Register
        dumps taken anywhere but at a known site are ignored: the debugger prints them for other reasons too."""
        found = REG_LINE.findall(line)
        if found and not PC_LINE.match(line):
            if found[0][0] == "D0":
                self._regs = {}
            for name, val in found:
                self._regs[name.lower()] = int(val, 16)
            return None
        m = PC_LINE.match(line)
        if m is None or not self._regs:
            return None
        regs, self._regs = self._regs, {}
        site = self._at.get(int(m.group(1), 16) & 0xFFFFFF)
        if site is None:
            return None
        copy, kind = site
        if kind in ("wait", "wwait"):
            self._held = True             # set before anything can raise: a held ST must always be released
        if kind in ("send", "wsend"):
            sent = {k: regs.get(k, 0) for k in KEPT}
            write = kind == "wsend"
            if sent["d0"] & 0xFFFF == HELLO:
                self._pending.clear()                 # the ST was reset: nothing sent before it gets an answer
            stack = self._pending.setdefault(copy, [])
            if stack and stack[-1][0] == write and stack[-1][1]["d0"] & 0xFFFF == sent["d0"] & 0xFFFF:
                stack.pop()                           # a retry replaces the send it repeats
            if len(stack) >= NEST_MAX:
                stack.clear()
                raise CartError(f"send-entry dump of {copy} with {NEST_MAX} sends of that copy already open")
            # the write variant's buffer, saved by the breakpoint before its dump, is read now; when it cannot be,
            # the entry stays marked so that its own wait dump fails rather than pair with a send it interrupted
            stack.append((write, sent, BROKEN))
            stack[-1] = (write, sent, self._buffer(copy, sent["d6"] & 0xFFFF) if write else None)
            return None
        write = kind == "wwait"
        stack = self._pending.get(copy) or []
        if not stack or stack[-1][0] != write:
            raise CartError(f"wait-loop dump of {copy} without its {'write-' if write else ''}send-entry dump")
        _, sent, buf = stack.pop()
        if buf is BROKEN:
            raise CartError(f"wait-loop dump of {copy}: its send-entry buffer could not be read")
        cmd = sent["d0"] & 0xFFFF
        size = sent["d6"] & 0xFFFF if write else sent["d1"] & 0xFFFF
        return Command(copy, write, cmd, size, sent, buf, regs.get("d2", 0))

    def take_hold(self):
        """True once for each wait-loop dump fed: the ST is held until release() is called"""
        held, self._held = self._held, False
        return held

    def release(self, lines, timeout=None):
        """Let the held ST go on: Hatari's parse of the hold reads these debugger lines (each run before the ST takes
        another instruction) and then EOF. An empty list releases it unanswered. CartError when Hatari has not opened
        the hold within timeout seconds (default release_timeout): the ST is then not held by this link."""
        hold = os.path.join(self.run, HOLD)
        if not stat.S_ISFIFO(os.stat(hold).st_mode):
            raise CartError(f"{hold} is not the hold fifo")
        deadline = time.monotonic() + (self.release_timeout if timeout is None else timeout)
        while True:
            try:
                fd = os.open(hold, os.O_WRONLY | os.O_NONBLOCK)    # ENXIO until Hatari's parse has opened it
                break
            except OSError as e:
                if e.errno != errno.ENXIO:
                    raise CartError(f"the hold fifo {hold}: {e.strerror}") from e
                if time.monotonic() >= deadline:
                    raise CartError(f"Hatari did not open the hold fifo {hold} within "
                                    f"{self.release_timeout if timeout is None else timeout:g} s") from e
                time.sleep(0.001)
        try:
            data = "".join(line + "\n" for line in lines).encode()
            os.set_blocking(fd, True)
            while data:
                data = data[os.write(fd, data):]
        except OSError as e:
            raise CartError(f"writing the hold fifo {hold}: {e.strerror}") from e
        finally:
            os.close(fd)

    @staticmethod
    def _drop(path):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass                              # nothing to drop is the normal case

    def _buffer(self, copy, size):
        path = os.path.join(self.run, buf_name(copy))
        if size == 0:
            self._drop(path)
            return b""
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError as e:
            raise CartError(f"the write command's buffer file {path} is unreadable: {e.strerror or e}") from e
        self._drop(path)                      # consumed: the next command must bring its own
        if len(data) < size:
            raise CartError(f"{path} holds {len(data)} bytes; the command carries {size}")
        return data[:size]

    def answer(self, writes):
        """Write run/cart-ans-<n>.ini (and a data file per block) and return the fifo line. Writes keep their order,
        except that the token cell goes last: the ST accepts only when the token cell holds its token (P 2.4)."""
        self._n += 1
        n = self._n
        ordered = [w for w in writes if w[0] != TOKEN_CELL] + [w for w in writes if w[0] == TOKEN_CELL]
        out = []
        for k, (addr, data) in enumerate(ordered):
            if len(data) == 4 and addr % 2 == 0:
                out.append(f"w l ${addr:x} ${struct.unpack('>I', data)[0]:x}")
            elif len(data) == 2 and addr % 2 == 0:
                out.append(f"w w ${addr:x} ${struct.unpack('>H', data)[0]:x}")
            elif len(data) == 1:
                out.append(f"w b ${addr:x} ${data[0]:x}")
            elif data:
                path = os.path.join(self.run, f"cart-ans-{n}-{k}.bin")
                with open(path, "wb") as f:
                    f.write(data)
                out.append(f"loadbin {path} ${addr:x}")
        ini = os.path.join(self.run, f"cart-ans-{n}.ini")
        with open(ini, "w") as f:
            f.write("\n".join(out) + ("\n" if out else ""))
        return f"hatari-debug parse {ini}"
