#!/usr/bin/python3
"""The real 1040ST through the SidecarTridge's own link to Linux: VS Studio and the GEM desktop driven from this host.

The link is VS Studio's (its source folder's sidecart/): a Drives Emulator firmware with a Linux control channel
(Booster app "Drives + Studio Controls", "Drives + GEM Remote" over the Pico's USB serial port, or "Drives + GEM
Wi-Fi" over TLS with a pre-shared key), the relay that holds that port (sidecart/relay.py: a private folder with two
FIFOs, `input` and `output`) and the two clients this worker runs: sidecart/control.py (VS Studio, once it runs) and
sidecart/gem_control.py (the GEM desktop, through GEMCTL.ACC on the ST's boot drive). This worker starts neither the
firmware nor the relay: the relay is started by the operator, who holds the serial port or the key.

  stlink.py status                  the clients' folder, the relays live now, the cartridge's USB serial port, the
                                    Wi-Fi settings (never the key), the relay's last logged event
  stlink.py studio [PORT] ACTION ...
                                    VS Studio: info | state | page NAME | desk NAME | transport NAME | click X Y |
                                    drag X Y X2 Y2 | hold X Y | move X Y | release X Y | key CHAR | joy INPUT... |
                                    confirm yes|no PROMPT | screen [PNG]
  stlink.py gem [PORT] ACTION ...   the GEM desktop: status | screen [PNG] | crash | move X Y | click X Y |
                                    dclick X Y | drag X Y X2 Y2 | tap SC [MODS] | type TEXT | launch-studio X Y |
                                    batch CMD...

PORT is --link DIR (a relay's folder), --tty DEVICE (the serial port itself, bypassing the relay and its debug log)
or --wifi HOST[:PORT] (the key in VS_STUDIO_WIFI_PSK). With none: ATARI_VS_LINK, else the one live relay of
~/vs-studio-link and ~/vs-wifi-link.

Settings (the environment, else ~/.config/atari-1040st/settings.env): ATARI_VSCONTROL (the VS Studio checkout with
sidecart/, default ~/Projects/vs-studio-control), ATARI_VS_LINK, ATARI_HOME (screens go to stlink/ there),
PICO_HOST (the Pico's station address, for status only).

JSON lines on stdout: {"ev":"link", ...} (status as data), {"ev":"link_reply","channel","action","result",...} (the
client's reply), {"ev":"log","text"}, {"ev":"error","error"}.
Exit codes: 0 the ST acknowledged, 2 nothing to do it with (no client folder, no link), 3 the exchange failed or the
ST declined, 4 bad arguments.

Gaps / not covered: an acknowledgement says the ST took the input, not what it did with it: read `info` or a screen
after. The clients' protocol, timeouts and retries are theirs (one logical retry per request ID); a timeout leaves
the ST's state unknown, so nothing here repeats an input. Which Booster app runs is not asked of the cartridge (its
Wi-Fi API is off while the Drives Emulator runs). A relay folder that exists is taken as live: relay.py removes it
when it ends, so only a killed relay leaves one behind, and the client then fails on its lock or its FIFOs.
"""
import contextlib
import json
import os
import stat
import subprocess
import sys
import time

OK, NOTHING, FAILED, BAD_ARGS = 0, 2, 3, 4
USB_ID = ("cafe", "4001")  # the Drives control firmware's CDC ACM port (VS Studio's sidecart/README.md)
# the same firmware's setup identity, USB mass storage (sidecart/drives-v1.2.0.patch): the cartridge is attached but has
# no control port yet, as in Booster or the Drives setup screen
USB_SETUP_ID = ("cafe", "4002")
LINKS = ("~/vs-studio-link", "~/vs-wifi-link")
STUDIO_ACTIONS = {"info": 0, "state": 0, "tracks": 0, "arrange": 0, "page": 1, "desk": 1, "transport": 1,
                  "click": 2, "hold": 2, "move": 2, "release": 2, "drag": 4, "key": 1, "joy": -1, "confirm": 2, "screen": -1}
GEM_ACTIONS = {"status": 0, "crash": 0, "screen": -1, "move": 2, "click": 2, "dclick": 2, "drag": 4, "down": -1,
               "up": -1, "tap": -1, "key": -1, "type": 1, "launch-studio": 2, "batch": -1}
SHOTS_KEPT = 60


def emit(ev, **fields):
    fields["ev"] = ev
    fields["t"] = round(time.time(), 3)
    sys.stdout.write(json.dumps(fields) + "\n")
    sys.stdout.flush()


def log(text):
    emit("log", text=text)


def settings_file():
    out = {}
    with contextlib.suppress(OSError):
        with open(os.path.expanduser("~/.config/atari-1040st/settings.env"), encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip().strip("'\"")
    return out


def setting(key, default=None):
    return os.environ.get(key) or settings_file().get(key) or default


def client_dir():
    return os.path.expanduser(setting("ATARI_VSCONTROL", "~/Projects/vs-studio-control"))


def bench_dir():
    """the mod's checkout: gem_control.py imports its remote.py and stprobe.py (the RC1 codec, the screen decoder)"""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def git_head(folder):
    try:
        r = subprocess.run(["git", "-C", folder, "log", "-1", "--format=%h %cs %s"], capture_output=True, text=True, timeout=10)
        b = subprocess.run(["git", "-C", folder, "branch", "--show-current"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return {"branch": b.stdout.strip(), "head": r.stdout.strip()} if r.returncode == 0 else None


def link_state(path):
    """-> (live, why): a relay folder holds two FIFOs it owns, private to this user"""
    try:
        st = os.stat(path, follow_symlinks=False)
    except OSError:
        return False, "absent"
    if not stat.S_ISDIR(st.st_mode):
        return False, "not a folder"
    if st.st_uid != os.geteuid() or st.st_mode & 0o077:
        return False, "not a private folder of this user (the clients refuse it)"
    for name in ("input", "output"):
        try:
            fst = os.stat(os.path.join(path, name), follow_symlinks=False)
        except OSError:
            return False, f"no {name} FIFO"
        if not stat.S_ISFIFO(fst.st_mode):
            return False, f"{name} is not a FIFO"
    return True, "relay endpoint"


def emulator_links():
    """relays of a VS-1680 emulator started with --control (vstudio.py: its session folder's studio.link, an emulated
    cartridge). They are never picked without --link: while one is live, a command that names no relay is refused,
    so nothing meant for the emulator reaches the real ST."""
    out = []
    sessions = os.path.expanduser("~/.local/state/atari-vs1680")
    with contextlib.suppress(OSError):
        for name in sorted(os.listdir(sessions)):
            link = os.path.join(sessions, name, "studio.link")
            if os.path.isdir(link):
                out.append(link)
    return out


def candidate_links():
    """ATARI_VS_LINK and the operator's usual relay folders (the real ST), then the emulators' relays"""
    named = setting("ATARI_VS_LINK")
    paths = [os.path.expanduser(named)] if named else []
    paths += [os.path.expanduser(p) for p in LINKS if os.path.expanduser(p) not in paths]
    return paths + [p for p in emulator_links() if p not in paths]


def usb_ports():
    """the cartridge's control port: USB devices with the firmware's vendor and product, and their ttys"""
    out = []
    root = "/sys/bus/usb/devices"
    with contextlib.suppress(OSError):
        for dev in sorted(os.listdir(root)):
            base = os.path.join(root, dev)
            try:
                with open(os.path.join(base, "idVendor")) as f:
                    vendor = f.read().strip()
                with open(os.path.join(base, "idProduct")) as f:
                    product = f.read().strip()
            except OSError:
                continue
            if (vendor, product) not in (USB_ID, USB_SETUP_ID):
                continue
            ttys = []
            for d, subdirs, _ in os.walk(base):
                ttys += [x for x in subdirs if x.startswith("ttyACM")]
                if d.count("/") - base.count("/") > 3:
                    subdirs[:] = []
            ttys = sorted(set(ttys))
            out.append({"usb": dev, "id": f"{vendor}:{product}", "control": (vendor, product) == USB_ID, "ttys": [f"/dev/{t}" for t in ttys],
                        "writable": [f"/dev/{t}" for t in ttys if os.access(f"/dev/{t}", os.R_OK | os.W_OK)]})
    return out


def relay_log():
    path = os.path.expanduser(setting("VS_STUDIO_DEBUG_LOG", "~/.local/state/vs-studio/remote.jsonl"))
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            f.seek(max(0, size - 4096))
            tail = f.read().decode("utf-8", "replace").splitlines()
        last = json.loads(tail[-1]) if tail else {}
        return {"path": path, "bytes": size, "mtime": round(os.path.getmtime(path)), "event": last.get("event"), "time": last.get("time")}
    except (OSError, ValueError, IndexError):
        return {"path": path, "bytes": 0}


def verb_status():
    folder = client_dir()
    clients = {name: os.path.isfile(os.path.join(folder, "sidecart", name)) for name in ("control.py", "gem_control.py", "relay.py")}
    head = git_head(folder) if os.path.isdir(folder) else None
    links = [{"path": p, "live": live, "why": why} for p in candidate_links() for live, why in [link_state(p)]]
    ports = usb_ports()
    wifi = {"host": setting("PICO_HOST"), "key_in_env": bool(os.environ.get("VS_STUDIO_WIFI_PSK"))}
    rlog = relay_log()
    emit("link", clients_dir=folder, clients=clients, head=head, links=links, usb=ports, wifi=wifi, relay_log=rlog)
    if all(clients.values()):
        log(f"clients: {folder}/sidecart" + (f" ({head['branch']} {head['head']})" if head else ""))
    else:
        log(f"clients: missing {', '.join(k for k, v in clients.items() if not v)} in {folder}/sidecart (ATARI_VSCONTROL names VS Studio's checkout)")
    live = [x for x in links if x["live"]]
    for x in links:
        log(f"  relay {x['path']}: {'LIVE' if x['live'] else x['why']}")
    if ports:
        for p in ports:
            if not p["control"]:
                log(f"  cartridge USB {p['usb']} ({p['id']}): attached in its setup identity (USB mass storage), no control port: "
                    "Booster or the Drives setup screen, or a firmware without the control channel")
                continue
            ttys = ", ".join(p["ttys"]) or "no tty bound"
            log(f"  cartridge USB port {p['usb']} ({':'.join(USB_ID)}): {ttys}" + ("" if p["writable"] else " (not openable by this user: the relay runs with sudo -n)"))
    else:
        log(f"  no cartridge USB port ({':'.join(USB_ID)}): the Pico's USB is not attached to this host, or its firmware has no control port")
    log(f"  Wi-Fi: PICO_HOST {wifi['host'] or 'not set'}; VS_STUDIO_WIFI_PSK {'set' if wifi['key_in_env'] else 'not set'} in this environment")
    if rlog.get("event"):
        log(f"  relay log {rlog['path']}: last event {rlog['event']} at {rlog.get('time') or time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(rlog['mtime']))}")
    if not live:
        log("no live relay: the operator starts one in a host terminal, e.g. "
            f"python3 {folder}/sidecart/relay.py --tty /dev/ttyACM0 --directory ~/vs-studio-link "
            "(USB, with the Drives control app running and Pico USB attached after Drives boots), or --wifi \"$PICO_HOST\" "
            "--directory ~/vs-wifi-link with VS_STUDIO_WIFI_PSK set (Drives + GEM Wi-Fi)")
    return OK


def pick_port(args):
    """-> (port argv, rest) or (None, error text)"""
    if args and args[0] in ("--link", "--tty", "--wifi"):
        if len(args) < 2:
            return None, f"{args[0]} needs a value"
        if args[0] == "--link":
            live, why = link_state(os.path.expanduser(args[1]))
            if not live:
                return None, f"{args[1]}: {why}"
            return ["--link", os.path.expanduser(args[1])], args[2:]
        if args[0] == "--wifi" and not os.environ.get("VS_STUDIO_WIFI_PSK"):
            return None, "--wifi needs the key in VS_STUDIO_WIFI_PSK in this environment; or use the operator's relay with --link"
        return [args[0], args[1]], args[2:]
    emulated = [p for p in emulator_links() if link_state(p)[0]]
    if emulated:
        return None, (f"a VS-1680 emulator's relay is live ({', '.join(emulated)}): name the relay with --link, that one or the real "
                      "ST's, so a command meant for one cannot reach the other")
    named = setting("ATARI_VS_LINK")
    if named:
        live, why = link_state(os.path.expanduser(named))
        return (["--link", os.path.expanduser(named)], args) if live else (None, f"ATARI_VS_LINK {named}: {why}")
    live = [p for p in candidate_links() if link_state(p)[0]]
    if len(live) == 1:
        return ["--link", live[0]], args
    if len(live) > 1:
        return None, f"two relays are live ({', '.join(live)}): name one with --link"
    return None, "no live relay (" + ", ".join(candidate_links()) + "): /atari vs link says how the operator starts one"


def shot_path(kind):
    folder = os.path.join(os.path.expanduser(setting("ATARI_HOME", "~/atari-st")), "stlink", "shots")
    os.makedirs(folder, exist_ok=True)
    with contextlib.suppress(OSError):
        old = sorted((os.path.getmtime(os.path.join(folder, f)), f) for f in os.listdir(folder) if f.endswith(".png"))
        for _, f in old[:max(0, len(old) - SHOTS_KEPT + 1)]:
            os.unlink(os.path.join(folder, f))
    return os.path.join(folder, time.strftime(f"%Y%m%d-%H%M%S-{kind}.png"))


# A pointer left on the menu bar drops that menu, and while a menu is dropped TOS 1.00's wind_update(BEG_UPDATE) waits:
# GEMCTL.ACC's shot takes it, so a screen then parks the accessory until the real mouse leaves the menu (seen on the
# real ST 2026-12-08). The last such move is kept per port; a click, double-click or press closes the menu.
MENU_BAR = {2: 19}  # rez 2 (mono) has a taller bar; low and medium use 11 lines (0-10)


def menu_file():
    return os.path.join(os.path.expanduser(setting("ATARI_HOME", "~/atari-st")), "stlink", "menu.json")


def menu_state():
    try:
        with open(menu_file(), encoding="utf-8") as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def note_menu(key, point):
    state = menu_state()
    if point:
        state[key] = point
    else:
        state.pop(key, None)
    os.makedirs(os.path.dirname(menu_file()), exist_ok=True)
    with open(menu_file(), "w", encoding="utf-8") as f:
        json.dump(state, f)


def menu_after(action, rest, bar, before):
    """-> where the pointer was left on the menu bar ({"x","y"}) after this command, None once a press closed it, or
    `before` when the command neither moved onto the bar nor pressed. Batch lines are walked in order."""
    steps = [line.split() for line in rest] if action == "batch" else [[action, *rest]]
    state = before
    for words in steps:
        verb, nums = (words[0] if words else ""), []
        for w in words[1:]:
            with contextlib.suppress(ValueError):
                nums.append(int(w))
        if verb in ("click", "dclick", "down", "launch-studio"):
            state = None
        if verb in ("move", "drag") and len(nums) >= 2:
            x, y = nums[-2], nums[-1]
            state = {"x": x, "y": y} if y < bar else state
    return state


def live_shot(folder, port):
    """-> True when the accessory says its shot takes no AES lock ("shot=live" in its version line, GEMCTL.ACC since
    2026-12-08), so a screen is safe with a menu dropped. One status round trip, only when a menu may be dropped."""
    try:
        r = subprocess.run(["/usr/bin/python3", os.path.join(folder, "sidecart", "gem_control.py"), *port,
                            "--bench", bench_dir(), "status"],
                           capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, cwd=folder)
        reply = json.loads(r.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return False
    return r.returncode == 0 and isinstance(reply, dict) and (reply.get("version") or {}).get("shot") == "live"


def check_args(table, action, rest):
    if action not in table:
        return f"unknown action {action!r}: {' | '.join(table)}"
    want = table[action]
    if want >= 0 and len(rest) != want:
        return f"{action} takes {want} argument{'s' if want != 1 else ''}, got {len(rest)}"
    return None


def run_client(channel, argv):
    port, rest = pick_port(argv)
    if port is None:
        emit("error", error=rest)
        return NOTHING
    if not rest:
        emit("error", error=f"{channel}: an action is needed")
        return BAD_ARGS
    action, rest = rest[0], rest[1:]
    table = STUDIO_ACTIONS if channel == "studio" else GEM_ACTIONS
    # control.py parses its words with argparse: a word that looks like an option would be read as one (a port,
    # a deadline); the one-character key "-" is a positional. gem_control.py takes its words literally.
    if channel == "studio" and any(w.startswith("-") and w != "-" for w in rest):
        emit("error", error=f"studio {action}: an argument may not start with '-' (the client would read it as an option)")
        return BAD_ARGS
    bad = check_args(table, action, rest)
    if bad:
        emit("error", error=f"{channel}: {bad}")
        return BAD_ARGS
    folder = client_dir()
    script = os.path.join(folder, "sidecart", "control.py" if channel == "studio" else "gem_control.py")
    if not os.path.isfile(script):
        emit("error", error=f"no {script} (ATARI_VSCONTROL names VS Studio's checkout)")
        return NOTHING
    png = None
    if action == "screen":
        if len(rest) > 1:
            emit("error", error="screen takes one PNG path at most")
            return BAD_ARGS
        png = os.path.abspath(os.path.expanduser(rest[0])) if rest else shot_path(channel)
        rest = [png]
    key = " ".join(port)
    if channel == "gem" and action == "screen" and key in menu_state() and not live_shot(folder, port):
        at = menu_state()[key]
        emit("error", error=(f"gem screen: the pointer was left on the menu bar at {at.get('x')},{at.get('y')}, so a menu is "
                             "probably dropped, and this GEMCTL.ACC takes the AES lock for a shot (no shot=live in its version), "
                             "so a screenshot would park it until the real mouse leaves the menu. Click a menu item (or the "
                             "desktop) first, or install the GEMCTL.ACC built since 2026-12-08."))
        return NOTHING
    cmd = ["/usr/bin/python3", script, *port]
    if channel == "gem":
        cmd += ["--bench", bench_dir()]
    cmd += [action, *rest]
    # a screen is 250 blocks (Studio) or 251 (GEM) of request and reply; anything else is one transaction and its retries
    limit = 300 if action in ("screen", "launch-studio", "type", "batch") else 90
    started = time.monotonic()
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=limit, stdin=subprocess.DEVNULL, cwd=folder)
    except subprocess.TimeoutExpired:
        emit("error", error=f"{channel} {action}: the client did not end in {limit} s; the ST's state is unknown, read it before repeating")
        return FAILED
    took = round(time.monotonic() - started, 2)
    reply = None
    for line in reversed(r.stdout.strip().splitlines()):
        with contextlib.suppress(ValueError):
            got = json.loads(line)
            if isinstance(got, dict):
                reply = got
                break
    err = r.stderr.strip().splitlines()[-1] if r.stderr.strip() else ""
    if r.returncode != 0 and not reply and action == "launch-studio" and "Studio did not answer" in err:
        # GEM took the double-click; Studio ignores a request present at its own start and can be slow to load.
        # Only a read-only query is repeated, each with a fresh ID; the double-click never is.
        log(f"GEM took the double-click; VS Studio had not answered after {took} s, asking its state again (read-only)")
        for attempt in range(6):
            q = subprocess.run(["/usr/bin/python3", os.path.join(folder, "sidecart", "control.py"), *port, "state"],
                               capture_output=True, text=True, timeout=40, stdin=subprocess.DEVNULL, cwd=folder)
            if q.returncode == 0:
                with contextlib.suppress(ValueError, IndexError):
                    reply = {"studio": json.loads(q.stdout.strip().splitlines()[-1]), "late": attempt + 1}
                if reply:
                    took = round(time.monotonic() - started, 2)
                    break
            time.sleep(3)
    if r.returncode != 0 and not reply:
        emit("error", error=f"{channel} {action}: {err or f'client exit {r.returncode}'}")
        return FAILED
    if not reply:
        emit("error", error=f"{channel} {action}: the client gave no reply (exit {r.returncode}){': ' + err if err else ''}; the ST's state is unknown")
        return FAILED
    result = reply.get("result", "ok" if r.returncode == 0 or reply.get("late") else "?")
    if png and os.path.isfile(png):
        reply["screen"] = png
    if channel == "gem" and r.returncode == 0:
        note_menu(key, menu_after(action, rest, MENU_BAR.get(reply.get("rez"), 11), menu_state().get(key)))
    emit("link_reply", channel=channel, action=action, args=rest, result=result, exit=r.returncode, took_s=took, reply=reply,
         via=port[0][2:])
    log(describe(channel, action, reply, result, took, png))
    if r.returncode == 2 or result not in ("ok", None):
        return FAILED
    return OK if r.returncode == 0 or reply.get("late") else FAILED


def describe(channel, action, reply, result, took, png):
    if channel == "studio":
        bits = [f"VS Studio {action}: {result} in {took} s"]
        if "page" in reply:
            bits.append(f"page {reply['page']}")
        for k in ("desk", "strip", "bank", "track"):
            if k in reply:
                bits.append(f"{k} {reply[k]}")
        if reply.get("prompt") not in (None, "none"):
            bits.append(f"prompt {reply['prompt']} open")
        for k, words in (("playing", "playing"), ("recording_requested", "recording requested"),
                         ("audio_waiting", "waiting for a Roland reply (read info until it clears before pressing again)")):
            if reply.get(k):
                bits.append(words)
        if reply.get("footer"):
            bits.append(f"footer \"{reply['footer']}\"")
    else:
        bits = [f"GEM {action}: {result or 'ok'} in {took} s"]
        if isinstance(reply.get("version"), dict):
            v = reply["version"]
            bits.append(f"GEMCTL.ACC protocol {v.get('version')} (TOS rom {v.get('rom')}, input {v.get('inject')})")
        if "x" in reply:
            bits.append(f"pointer {reply['x']},{reply['y']}, rez {reply.get('rez')}")
        if isinstance(reply.get("crash"), dict):
            c = reply["crash"]
            bits.append("crash record: " + ("empty" if not c.get("present") else
                        f"exception {c.get('exception')} pc {c.get('pc')} sr {c.get('sr')}" + (f" access {c['access']}" if c.get("access") else "")))
        if isinstance(reply.get("studio"), dict):
            bits.append(f"VS Studio answered: page {reply['studio'].get('page')}" + (f" (on the {reply['late']}. later state query)" if reply.get("late") else ""))
    if png:
        bits.append(f"screen PNG {png}: its pixels are the ST's own coordinates")
    return ", ".join(bits)


def main(argv):
    verb, rest = (argv[0] if argv else ""), argv[1:]
    if verb == "status" and not rest:
        return verb_status()
    if verb in ("studio", "gem"):
        return run_client(verb, rest)
    emit("error", error="stlink.py: status | studio [--link DIR|--tty DEV|--wifi HOST] ACTION ... | gem [PORT] ACTION ...")
    return BAD_ARGS


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
