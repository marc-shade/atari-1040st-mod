#!/usr/bin/env python3
"""The mod's stlink.py (`/atari gem`, `/atari vs ctl`) against Hatari over all four SidecarTridge transports.

One Hatari ST (TOS 1.00, GEMCTL.ACC on its C: drive, VS Studio's control disk in A:) sits behind VS Studio's
bench dispatcher, the same C dispatcher the Pico firmware runs. Its port is reached four ways, one at a time:
  usb-relay   relay.py --tty PTY, clients through the relay folder (--link)
  usb-direct  the client opens the PTY itself (--tty)
  wifi-relay  relay.py --wifi to a TLS-PSK endpoint, clients through the relay folder (--link)
  wifi-direct the client makes its own TLS-PSK connection (--wifi, key in VS_STUDIO_WIFI_PSK)
On each: GEM status and a screenshot; on the relays also a screenshot with the File menu dropped (GEMCTL.ACC's live
shot) and the menu closed again by a click on the desktop (on TOS 1.00 moving off a menu leaves it open). On the two relays: launch VS Studio from the A: window, Studio info, a page
change, transport play and stop, a Studio screenshot, quit back to GEM. Negative checks: a wrong key fails (not
"ok"), a command with no port names no relay and is refused, and the key never appears in any output or relay log.

Every stlink call names its port, and HOME points into the work folder, so nothing can reach the real ST's relay
(~/vs-studio-link) even by mistake.

usage: test_stlink_hatari.py --vscontrol CHECKOUT --rom TOS100.IMG --accessory GEMCTL.ACC --work DIR [--disk VSCTRL.ST]

Gaps / not covered: the bench dispatcher is VS Studio's C dispatcher compiled for this host, not the RP2040
firmware, and its TLS endpoint is Python's ssl, not the firmware's mbedTLS (Codex's network_cycle and
wifi_hatari_gate --pico-mbedtls cover those). No MIDI recorder is attached, so transport play and stop are checked as
acknowledged inputs, not as MMC on a wire. The radio, SD timing and the real 1040ST are not exercised.
"""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import select
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time

MOD = Path(__file__).resolve().parent.parent
STLINK = MOD / "scripts" / "stlink.py"
PY = "/usr/bin/python3"


def until(check, what, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.2)
    raise TimeoutError(what)


class Tls:
    """A TLS-PSK endpoint (identity vs-studio, the firmware's suite) that serves one client at a time and forwards
    to the dispatcher's port; it is only listening while a Wi-Fi phase runs"""

    def __init__(self, key, fd):
        self.fd, self.stop = fd, threading.Event()
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.minimum_version = self.ctx.maximum_version = ssl.TLSVersion.TLSv1_2
        self.ctx.set_ciphers("PSK-AES128-GCM-SHA256")
        self.ctx.set_psk_server_callback(lambda ident: key if ident == "vs-studio" else b"")
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.sock.settimeout(0.5)
        self.port = self.sock.getsockname()[1]
        self.sessions = self.failures = 0
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        while not self.stop.is_set():
            try:
                raw, _ = self.sock.accept()
            except (socket.timeout, OSError):
                continue
            try:
                with self.ctx.wrap_socket(raw, server_side=True) as tls:
                    self.sessions += 1
                    tls.settimeout(None)
                    while not self.stop.is_set():
                        ready, _, _ = select.select([tls, self.fd], [], [], 0.5)
                        if tls in ready or tls.pending():
                            data = tls.recv(16384)
                            if not data:
                                break
                            os.write(self.fd, data)
                        if self.fd in ready:
                            tls.sendall(os.read(self.fd, 640))
            except (ssl.SSLError, OSError):
                self.failures += 1
            finally:
                raw.close()

    def close(self):
        self.stop.set()
        self.thread.join(timeout=5)
        self.sock.close()


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--vscontrol", type=Path, required=True)
    ap.add_argument("--rom", type=Path, required=True)
    ap.add_argument("--accessory", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--disk", type=Path)
    a = ap.parse_args()
    ctl = a.vscontrol.resolve()
    sys.path.insert(0, str(ctl))
    from sidecart import emulator  # VS Studio's bench: C: drive, mailboxes, dispatcher

    work = a.work.resolve()
    work.mkdir(parents=True)
    home, data = work / "home", work / "data"
    home.mkdir()
    data.mkdir()
    key = secrets.token_bytes(32)
    wrong = secrets.token_bytes(32)
    outputs = []
    results = []

    def stlink(*argv, psk=None, expect=0):
        env = {k: v for k, v in os.environ.items() if k not in ("VS_STUDIO_WIFI_PSK", "ATARI_VS_LINK", "PICO_HOST")}
        env.update(HOME=str(home), ATARI_HOME=str(data), ATARI_VSCONTROL=str(ctl))
        if psk:
            env["VS_STUDIO_WIFI_PSK"] = psk.hex()
        t = time.monotonic()
        r = subprocess.run([PY, str(STLINK), *map(str, argv)], capture_output=True, text=True, env=env, timeout=400)
        took = time.monotonic() - t
        outputs.append(r.stdout + r.stderr)
        events = [json.loads(x) for x in r.stdout.splitlines() if x.startswith("{")]
        reply = next((e.get("reply") for e in reversed(events) if "reply" in e), None)
        err = next((e["error"] for e in reversed(events) if "error" in e), None)
        line = f"{' '.join(map(str, argv))[:70]:70} exit {r.returncode} {took:5.1f} s" + (f"  {err[:90]}" if err else "")
        print(line, flush=True)
        results.append({"argv": list(map(str, argv)), "exit": r.returncode, "seconds": round(took, 2), "error": err})
        if r.returncode != expect:
            raise AssertionError(f"{line}\n{r.stdout[-1500:]}\n{r.stderr[-800:]}")
        return reply or {}

    disk = a.disk or ctl / "VSCTRL.ST"
    shutil.copyfile(disk, work / "a.st")
    listing = subprocess.check_output(["mdir", "-b", "-i", work / "a.st", "::*"], text=True).splitlines()
    icons = sorted(listing, key=lambda n: (not n.endswith("/"), n.upper()))
    row, col = divmod(icons.index("::/VSTUDIO.PRG"), 8)
    icon = (min(592, 104 + 72 * col), 52 + 40 * row)

    with ExitStack() as stack:
        options = emulator.prepare(work)
        shutil.copyfile(a.accessory, work / "C" / "GEMCTL.ACC")
        device = emulator.attach(work, stack)
        trace = work / "trace.log"
        log = stack.enter_context((work / "hatari.log").open("w"))
        guest = subprocess.Popen(["hatari", "--machine", "st", "--memsize", "1", "--monitor", "rgb", "--tos", a.rom,
                                  "--disk-a", work / "a.st", "--sound", "off", "--fast-forward", "on",
                                  "--confirm-quit", "off", "--trace", "gemdos", "--trace-file", trace, *options],
                                 cwd=work, stdout=log, stderr=log,
                                 env=dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy"))

        def end_guest():
            guest.send_signal(signal.SIGTERM)
            try:
                guest.wait(timeout=10)
            except subprocess.TimeoutExpired:
                guest.kill()
        stack.callback(end_guest)
        until(lambda: trace.exists() and r'Fopen("C:\REMOTE\CMD.TXT' in trace.read_text(errors="replace"),
              "GEMCTL.ACC never polled its mailbox", 60)

        # no port named and no relay under HOME: refused, nothing sent
        stlink("gem", "status", expect=2)

        def relay(name, upstream, psk=None):
            link = work / f"{name}-link"
            env = {k: v for k, v in os.environ.items() if k != "VS_STUDIO_WIFI_PSK"}
            if psk:
                env["VS_STUDIO_WIFI_PSK"] = psk.hex()
            p = subprocess.Popen([PY, str(ctl / "sidecart" / "relay.py"), *upstream, "--directory", link,
                                  "--debug-log", work / f"{name}-relay.jsonl"],
                                 env=env, stdout=(work / f"{name}-relay.out").open("w"), stderr=subprocess.STDOUT)
            until(lambda: (link / "output").is_fifo() or p.poll() is not None, f"{name} relay start", 15)
            assert p.poll() is None, (work / f"{name}-relay.out").read_text()
            return p, link

        def stop_relay(p, link):
            p.terminate()
            assert p.wait(timeout=10) == 0
            assert not link.exists()

        def session(port, shots):
            st = stlink("gem", *port, "status")
            assert st.get("ok") and st.get("rez") == 1, st
            # a dropped menu: GEMCTL.ACC says shot=live, so stlink lets the shot through and the accessory answers
            assert (st.get("version") or {}).get("shot") == "live", st.get("version")
            stlink("gem", *port, "move", 84, 4)
            stlink("gem", *port, "screen", shots / "menu.png")
            stlink("gem", *port, "click", 600, 190)          # a click on the desktop closes it (moving off does not)
            assert stlink("gem", *port, "status").get("ok")
            stlink("gem", *port, "screen", shots / "gem.png")
            assert (shots / "gem.png").stat().st_size > 1000
            stlink("gem", *port, "crash")
            state = stlink("gem", *port, "launch-studio", *icon)
            assert (state.get("studio") or {}).get("page") == "Tracks", state
            info = stlink("studio", *port, "info")
            assert info.get("page") == "Tracks", info
            assert stlink("studio", *port, "page", "arrange").get("page") == "Arrange"
            stlink("studio", *port, "transport", "play")
            stlink("studio", *port, "transport", "stop")
            stlink("studio", *port, "screen", shots / "studio.png")
            assert (shots / "studio.png").stat().st_size > 1000
            q = stlink("studio", *port, "key", "q")
            if q.get("prompt") == "exit":
                stlink("studio", *port, "key", "y")
            until(lambda: subprocess.run([PY, str(STLINK), "gem", *port, "status"], capture_output=True,
                                         env=dict(os.environ, HOME=str(home), ATARI_HOME=str(data),
                                                  ATARI_VSCONTROL=str(ctl))).returncode == 0,
                  "GEM after quitting Studio", 60)

        for name in ("usb-relay", "usb-direct", "wifi-relay", "wifi-direct"):
            (work / name).mkdir()

        p, link = relay("usb", ["--tty", device])
        session(["--link", link], work / "usb-relay")
        stop_relay(p, link)

        st = stlink("gem", "--tty", device, "status")
        assert st.get("ok"), st
        stlink("gem", "--tty", device, "screen", work / "usb-direct" / "gem.png")

        master_fd = os.open(device, os.O_RDWR | os.O_NOCTTY)
        stack.callback(os.close, master_fd)
        tls = Tls(key, master_fd)
        stack.callback(tls.close)
        host = f"127.0.0.1:{tls.port}"
        p, link = relay("wifi", ["--wifi", host], psk=key)
        session(["--link", link], work / "wifi-relay")
        stop_relay(p, link)

        st = stlink("gem", "--wifi", host, "status", psk=key)
        assert st.get("ok"), st
        stlink("gem", "--wifi", host, "screen", work / "wifi-direct" / "gem.png", psk=key)
        stlink("gem", "--wifi", host, "status", expect=2)          # no key in the environment: refused before sending
        failed = stlink("gem", "--wifi", host, "status", psk=wrong, expect=3)  # wrong key: a failure, never ok
        assert not failed.get("ok")
        assert tls.failures >= 1

    text = "".join(outputs) + "".join(p.read_text(errors="replace") for p in work.glob("*-relay.*"))
    assert key.hex() not in text and wrong.hex() not in text, "a key appeared in output or a relay log"
    (work / "results.json").write_text(json.dumps({"tls_sessions": tls.sessions, "tls_failures": tls.failures,
                                                   "calls": results}, indent=1))
    print(f"PASS stlink over usb-relay, usb-direct, wifi-relay and wifi-direct ({len(results)} calls, "
          f"{tls.sessions} TLS sessions, {tls.failures} refused); evidence {work}")


if __name__ == "__main__":
    main()
