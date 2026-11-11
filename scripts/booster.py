#!/usr/bin/env python3
"""booster.py: which app the SidecarTridge is running, and the Booster app manager.

The cartridge runs one app at a time. Three of them answer on the network:
  devops   the DevOps toolkit: HTTP API on port 80 (card files in the GEMDRIVE folder, runner)
  files    the File and Download manager: web UI and JSON API on port 80 (the whole card,
           floppy images, downloads); it can hand the cartridge back to Booster by itself
  booster  the Booster app manager: web page on port 80 (after [X] on an app's setup
           screen, SELECT held at power-on, or `back` from the File Manager); it launches,
           installs, updates and deletes apps and holds the device settings
Every other app (the Drives Emulator in studio mode, the Cubase dongle emulator, the ROM
emulator, the Debug Cart, MD/Net) has no network surface this tool knows, and so does a
powered-off ST: all read as 'offline'.

Verbs (JSON Lines out, one {"ev": ...} per line):
  status                   one 'cartridge' event: mode devops | files | booster | offline, version, detail
  apps                     the apps installed on the card (Booster only), one 'app' event each
  catalog                  the app catalog the device points at, one 'app' event each
  launch APP [--wait]      Booster only. APP is a uuid or an alias: devops, files, studio (= drives,
                           emulator: the Drives Emulator), dongle, rom, debug, mdnet. --wait then waits
                           for the app: DevOps or the File Manager until it answers (up to 90 s), any
                           other until Booster's page stops answering (up to 60 s).
  back [--wait]            File Manager only: return the cartridge to Booster (resets the ST).
  install APP              Booster only: send the app's catalog entry to Booster's downloader and
                           follow /dlstat.shtml until it is installed.
  update APP               the same with Booster's update flag (replaces the installed version).
  delete APP --yes         Booster only: remove an installed app from the card.
  info                     Booster only: system info (SD card, SSID, IP, MAC, signal), device and
                           network settings, whether Booster offers a newer firmware.
  wifi                     Booster only: the networks Booster's last scan saw.
  set KEY VALUE --yes      Booster only: change one device setting. Allowed: HOSTNAME,
                           SD_BAUD_RATE_KB (1000..24000), WIFI_COUNTRY (2 letters or XX),
                           WIFI_POWER (0..4), WIFI_RSSI (true|false). Takes effect after a reboot.
  reboot --yes             Booster only: reboot the cartridge in 5 s.
Host: --host first, else $SIDECART_HOST, else sidecart.local (a host without mDNS needs the
cartridge's IP address there).
Exit: 0 ok; 2 the needed app is not answering (wrong mode or offline); 3 the device refused;
4 bad arguments; 6 timeout waiting for the app.

Clean-room client of the Booster web interface as its page scripts use it
(rp2-booster-bootloader booster/src/mngr_httpd.c, read 2026-10-25 and 2026-11-10):
/mngr_launchapp.cgi?uuid=, /mngr_deleteapp.cgi?uuid=, /mngr_fsfirst.cgi + /mngr_fsnext.cgi
(installed apps, one JSON each), /download.cgi?json=<base64 catalog entry>[&update=T] and
/dlstat.shtml (phases 0 idle, 1 connect, 2 download, 3 verify, 4 install, 5 done, 6 failed),
/saveparams.cgi?json=<base64 [{name,type,value}]>, /reboot.cgi, and the JSON pages
/deviceconf.shtml, /wificonf.shtml, /tcpipconf.shtml, /wifilist.shtml plus the HTML fragment
/system.shtml. The page title is "SidecarTridge Multi-device (vX.Y.Z)", which is how a
Booster is told apart from any other web server.

Left out on purpose: /factoryreset.cgi (erases the cartridge's flash), the firmware upgrade
confirm step, and the WiFi network / TCP-IP keys (a wrong value takes the cartridge off the
network, and a /.wificonf file on the card overrides them anyway). Those stay on Booster's
own page, http://<host>/ while Booster runs.

Gaps / not covered: Booster has no auth (LAN only). An app's own settings (the Drives Emulator's
drive letter, floppy image, GEMDRIVE folder) live on its setup screen on the ST, out of reach
from here. The first launch request after Booster comes up sometimes fails on the device side
(seen 2026-10-26); one retry is built in. DevOps and the Drives Emulator have no route back to
Booster from the network: that is a key press on the ST ([X] on the setup screen, or S at the
STUDIO menu and then [X]). `set`, `delete`, `update` and `reboot` were written from the firmware
source and are marked in the README with what has been run live.
"""
import base64
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import card as cardmod  # noqa: E402  (same scripts folder: mode detection shared with the card layer)

DEFAULT_HOST = os.environ.get("SIDECART_HOST") or "sidecart.local"
CATALOGS = ["https://md-store.sidecartridge.com/atari-st/apps.json", "https://atarist.sidecartridge.com/apps.json"]
TITLE = "SidecarTridge Multi-device"
SETTABLE = {  # key -> (type for saveparams, validator, what it is)
    "HOSTNAME": ("STRING", re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,31}$"), "the cartridge's network name"),
    "SD_BAUD_RATE_KB": ("INT", re.compile(r"^(?:[1-9]\d{3}|1\d{4}|2[0-3]\d{3}|24000)$"), "microSD bus speed in kHz, 1000..24000"),
    "WIFI_COUNTRY": ("STRING", re.compile(r"^[A-Z]{2}$"), "two letter country code, XX for auto"),
    "WIFI_POWER": ("INT", re.compile(r"^[0-4]$"), "0 PM off, 1 performance, 2 aggressive, 3 default, 4 no powersave"),
    "WIFI_RSSI": ("BOOL", re.compile(r"^(true|false)$"), "show signal strength in the network list"),
}

# Short names for the catalog's apps (uuids from the Booster Apps page and the catalog, read 2026-10-11).
ALIASES = {
    "devops": ("5a7827c7-6b1a-4d4a-bc96-99d08e81aaac", "DevOps toolkit"),
    "studio": ("1805c20c-5b83-4ea1-9264-6fe13da448a0", "Multidrive emulator (Drives Emulator)"),
    "drives": ("1805c20c-5b83-4ea1-9264-6fe13da448a0", "Multidrive emulator (Drives Emulator)"),
    "emulator": ("1805c20c-5b83-4ea1-9264-6fe13da448a0", "Multidrive emulator (Drives Emulator)"),
    "dongle": ("1f730536-e6a4-415b-8814-bf261d73c484", "Cubase Dongle Emulator"),
    "files": ("f6b96229-873c-415d-992f-2555c7f7918d", "File and Download manager"),
    "browser": ("f6b96229-873c-415d-992f-2555c7f7918d", "File and Download manager"),
    "rom": ("ed70ef7b-3538-43c8-8957-4d9fa4e7736c", "ROM Emulator"),
    "debug": ("60a83f2a-6dca-440a-87a5-92fec145708f", "Debug Cart"),
    "mdnet": ("6952d09f-2fbf-41f0-90d6-bfc89d293c7e", "MD/Net"),
}
NAMES = {uuid: name for uuid, name in ALIASES.values()}
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def emit(ev, **fields):
    fields["ev"] = ev
    fields["t"] = round(time.time(), 3)
    sys.stdout.write(json.dumps(fields) + "\n")
    sys.stdout.flush()


def get(url, timeout):
    """(status, body bytes) or raises OSError / HTTPException / URLError."""
    req = urllib.request.Request(url, headers={"User-Agent": "atari-1040st/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


NET_ERRORS = (urllib.error.URLError, http.client.HTTPException, OSError, TimeoutError)


def probe(host, timeout=3.0):
    """What answers on the cartridge: (mode, version, extra), mode devops | files | booster | offline."""
    return cardmod.detect(host, timeout)


def cmd_status(host):
    mode, version, extra = probe(host)
    detail = cardmod.DETAIL[mode]
    if extra.get("error"):
        detail += f" ({extra['error']})"
    emit("cartridge", host=host, mode=mode, version=version, detail=detail,
         uptime_s=extra.get("uptime_s") if mode == "devops" else None)
    return 0


def require_booster(host, patience=25):
    """Booster's version once its page answers. Right after [X] on the ST, Booster needs a few seconds
    to join WiFi (seen live 2026-10-27: refused at once, answering 3 s later), so this keeps asking for
    `patience` seconds before giving up."""
    deadline = time.time() + patience
    mode, version = "offline", None
    while True:
        mode, version, _ = probe(host)
        if mode == "booster" or time.time() >= deadline:
            break
        time.sleep(2)
    if mode != "booster":
        how = ("use `back` (the File Manager returns to Booster by itself)" if mode == "files" else
               "press X on the app's setup screen or hold SELECT while powering the ST on")
        emit("error", error=f"Booster is not answering at {host} (mode: {mode}, asked for {patience} s); {how}", mode=mode)
        return None
    return version


def app_json(body):
    text = body.decode("latin-1").strip()
    if not text or text in ("{}", "[]"):
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def cmd_apps(host):
    if require_booster(host) is None:
        return 2
    found = []
    url = f"http://{host}/mngr_fsfirst.cgi"
    for _ in range(64):
        try:
            _, b = get(url, 10)
        except NET_ERRORS as e:
            emit("error", error=f"listing apps: {e}")
            return 3
        d = app_json(b)
        if not d or not d.get("uuid"):
            break
        found.append(d)
        emit("app", uuid=d.get("uuid"), name=d.get("name"), version=d.get("version"), installed=True,
             known_as=NAMES.get(d.get("uuid")))
        url = f"http://{host}/mngr_fsnext.cgi"
    emit("apps", host=host, count=len(found))
    return 0


def device_params(host, page):
    """{name: value} of one of Booster's JSON settings pages (deviceconf, wificonf, tcpipconf)."""
    _, b = get(f"http://{host}/{page}.shtml", 10)
    d = json.loads(b.decode("latin-1"))
    return {x.get("name"): x.get("value") for x in d.get("params", []) if x.get("name")}


def catalog(host=None):
    """(apps, url): the catalog the device points at when Booster answers, else the public ones."""
    urls = list(CATALOGS)
    if host:
        try:
            own = device_params(host, "deviceconf").get("APPS_CATALOG_URL") or ""
            if own.startswith("http") and own not in urls:
                urls.insert(0, own)
            elif own in urls:
                urls.remove(own)
                urls.insert(0, own)
        except (ValueError, *NET_ERRORS):
            pass
    last = None
    for url in urls:
        try:
            _, b = get(url, 30)
            apps = json.loads(b)
            return (apps if isinstance(apps, list) else apps.get("apps", [])), url
        except (ValueError, *NET_ERRORS) as e:
            last = e
    raise OSError(f"no catalog answered ({last})")


def cmd_catalog(host):
    mode, _, _ = probe(host)
    try:
        apps, url = catalog(host if mode == "booster" else None)
    except NET_ERRORS as e:
        emit("error", error=f"catalog: {e}")
        return 2
    for d in apps:
        emit("app", uuid=d.get("uuid"), name=d.get("name"), version=d.get("version"), installed=None,
             known_as=NAMES.get(d.get("uuid")), description=(d.get("description") or "")[:200] or None)
    emit("apps", host=url, count=len(apps))
    return 0


def resolve_app(arg):
    key = arg.strip().lower()
    if key in ALIASES:
        return ALIASES[key]
    if UUID.match(key):
        return key, NAMES.get(key, key)
    return None, None


def cmd_launch(host, arg, wait):
    uuid, name = resolve_app(arg)
    if not uuid:
        emit("error", error=f"{arg!r} is neither a uuid nor one of {', '.join(sorted(ALIASES))}")
        return 4
    if require_booster(host) is None:
        return 2
    url = f"http://{host}/mngr_launchapp.cgi?" + urllib.parse.urlencode({"uuid": uuid})
    status = None
    for attempt in range(2):
        try:
            status, _ = get(url, 60)
            break
        except NET_ERRORS as e:
            # seen live: the first launch right after Booster comes up can fail on the device side
            emit("log", text=f"launch request failed ({e}); {'retrying' if attempt == 0 else 'giving up'}")
            time.sleep(3)
    if status != 200:
        emit("error", error=f"Booster did not accept the launch of {name} (http {status})")
        return 3
    emit("launch", host=host, uuid=uuid, name=name, status=status)
    if not wait:
        return 0
    want = {ALIASES["devops"][0]: "devops", ALIASES["files"][0]: "files"}.get(uuid)
    if want:
        deadline = time.time() + 90
        while time.time() < deadline:
            time.sleep(2)
            mode, version, extra = probe(host, 2.5)
            if mode == want:
                emit("cartridge", host=host, mode=mode, version=version, detail=cardmod.DETAIL[mode],
                     uptime_s=extra.get("uptime_s"))
                return 0
        emit("error", error=f"{name} did not answer within 90 s of the launch")
        return 6
    deadline = time.time() + 60
    while time.time() < deadline:
        time.sleep(2)
        mode, _, _ = probe(host, 2.5)
        if mode != "booster":
            emit("cartridge", host=host, mode=mode, version=None,
                 detail=f"{name} launched: Booster's page went away" + (", nothing answers on the network now" if mode == "offline" else ""))
            return 0
    emit("error", error=f"Booster's page is still answering 60 s after launching {name}")
    return 6


def cmd_install(host, arg, update=False):
    uuid, name = resolve_app(arg)
    if not uuid:
        emit("error", error=f"{arg!r} is neither a uuid nor one of {', '.join(sorted(ALIASES))}")
        return 4
    if require_booster(host) is None:
        return 2
    try:
        apps, url = catalog(host)
        entry = next((x for x in apps if x.get("uuid") == uuid), None)
    except NET_ERRORS as e:
        emit("error", error=f"catalog: {e}")
        return 2
    if not entry:
        emit("error", error=f"{uuid} is not in {url}")
        return 4
    # the same payload the Apps page builds: client-only fields dropped to keep the URL short
    for k in ("previous_versions", "allVersions", "selectedVersion", "installedVersion"):
        entry.pop(k, None)
    entry["description"] = ""
    blob = base64.b64encode(json.dumps(entry, separators=(",", ":")).encode()).decode()
    try:
        status, _ = get(f"http://{host}/download.cgi?json=" + blob + ("&update=T" if update else ""), 60)
    except NET_ERRORS as e:
        emit("error", error=f"download request: {e}")
        return 3
    emit("install", uuid=uuid, name=entry.get("name") or name, version=entry.get("version"), status=status, update=update)
    deadline = time.time() + 600
    last = None
    while time.time() < deadline:
        time.sleep(2)
        try:
            d = json.loads(get(f"http://{host}/dlstat.shtml", 8)[1] or b"{}")
        except (ValueError, *NET_ERRORS):
            continue
        state = (d.get("ph"), d.get("pct"))
        if state != last:
            emit("install_progress", phase=d.get("ph"), pct=d.get("pct"), rx=d.get("rx"), total=d.get("tot"))
            last = state
        if d.get("ph") == 5:
            emit("installed", uuid=uuid, name=entry.get("name") or name, version=entry.get("version"))
            return 0
        if d.get("ph") == 6:
            emit("error", error=f"install failed: {d.get('err')} {d.get('msg')}")
            return 3
    emit("error", error="install did not finish within 10 minutes")
    return 6


def response(body):
    """Booster's /response.shtml: {"status": 200|400|404|500, "message": " text"} or None."""
    try:
        d = json.loads(body.decode("latin-1"))
    except ValueError:
        return None
    return d if isinstance(d, dict) and "status" in d else None


def cmd_back(host, wait):
    mode, _, _ = probe(host)
    if mode == "booster":
        emit("cartridge", host=host, mode="booster", version=None, detail="Booster is already up")
        return 0
    if mode != "files":
        emit("error", error=f"only the File Manager can return to Booster by itself (mode: {mode}); "
                            "press X on the app's setup screen on the ST", mode=mode)
        return 2
    import files as filesmod  # noqa: E402
    try:
        filesmod.Files(host).booster()
    except filesmod.FilesError as e:
        emit("error", error=f"return to Booster: {e}")
        return 3
    emit("back", host=host, text="the File Manager is handing over to Booster; the ST resets")
    if not wait:
        return 0
    version = require_booster(host, 60)
    if version is None:
        return 6
    emit("cartridge", host=host, mode="booster", version=version, detail=cardmod.DETAIL["booster"])
    return 0


def cmd_delete(host, arg, yes):
    uuid, name = resolve_app(arg)
    if not uuid:
        emit("error", error=f"{arg!r} is neither a uuid nor one of {', '.join(sorted(ALIASES))}")
        return 4
    if not yes:
        emit("error", error=f"delete removes {name} from the card; pass --yes to go ahead")
        return 4
    if require_booster(host) is None:
        return 2
    try:
        status, _ = get(f"http://{host}/mngr_deleteapp.cgi?" + urllib.parse.urlencode({"uuid": uuid}), 60)
    except NET_ERRORS as e:
        emit("error", error=f"delete request: {e}")
        return 3
    emit("deleted", uuid=uuid, name=name, status=status)
    return 0 if status == 200 else 3


def cmd_info(host):
    version = require_booster(host)
    if version is None:
        return 2
    info = {"host": host, "version": version}
    try:
        text = get(f"http://{host}/system.shtml", 10)[1].decode("latin-1")
        for label, value in re.findall(r"<span>([^<]+)</span>\s*</div>\s*<div class=\"value-cell\">(.*?)</div>", text, re.S):
            info[re.sub(r"[^a-z0-9]+", "_", label.strip().lower()).strip("_")] = re.sub(r"<[^>]+>", "", value).strip()
    except NET_ERRORS as e:
        info["system_error"] = str(e)
    for page in ("deviceconf", "wificonf", "tcpipconf"):
        try:
            info[page] = device_params(host, page)
        except (ValueError, *NET_ERRORS) as e:
            info[page] = {"error": str(e)}
    try:
        home = get(f"http://{host}/mngr_home.shtml", 15)[1].decode("latin-1")
        m = re.search(r"x-show=\"'(Yes|No)' === 'Yes' && show\"", home)
        info["newer_firmware_offered"] = (m.group(1) == "Yes") if m else None
    except NET_ERRORS:
        info["newer_firmware_offered"] = None
    info["settable"] = {k: v[2] for k, v in SETTABLE.items()}
    emit("device", **info)
    return 0


def cmd_wifi(host):
    if require_booster(host) is None:
        return 2
    try:
        raw = get(f"http://{host}/wifilist.shtml", 15)[1].decode("latin-1")
    except NET_ERRORS as e:
        emit("error", error=f"wifi list: {e}")
        return 3
    try:
        nets = json.loads(raw).get("wifis", [])
    except ValueError:
        # the firmware writes one object per network with a trailing comma on all but the last
        nets = [json.loads(x) for x in re.findall(r"\{[^{}]*\}", raw)]
    for n in nets:
        emit("network", **{k.lower(): v for k, v in n.items()})
    emit("networks", host=host, count=len(nets))
    return 0


def cmd_set(host, key, value, yes):
    key = key.upper()
    if key not in SETTABLE:
        emit("error", error=f"{key} is not changed from here; allowed: {', '.join(sorted(SETTABLE))}. "
                            f"Everything else is on Booster's own page, http://{host}/")
        return 4
    kind, check, what = SETTABLE[key]
    value = value.upper() if key == "WIFI_COUNTRY" else (value.lower() if kind == "BOOL" else value)
    if not check.match(value):
        emit("error", error=f"{key}: {value!r} is not valid ({what})")
        return 4
    if not yes:
        emit("error", error=f"set changes the cartridge's saved settings ({key} = {value}); pass --yes to go ahead")
        return 4
    if require_booster(host) is None:
        return 2
    page = "deviceconf" if key == "SD_BAUD_RATE_KB" else "wificonf"
    try:
        before = device_params(host, page).get(key)
    except (ValueError, *NET_ERRORS):
        before = None
    blob = base64.b64encode(json.dumps([{"name": key, "type": kind, "value": value}], separators=(",", ":")).encode()).decode()
    try:
        status, body = get(f"http://{host}/saveparams.cgi?json=" + blob, 30)
    except NET_ERRORS as e:
        emit("error", error=f"save request: {e}")
        return 3
    r = response(body) or {}
    try:
        after = device_params(host, page).get(key)
    except (ValueError, *NET_ERRORS):
        after = None
    ok = status == 200 and r.get("status", 200) == 200
    emit("setting", key=key, value=value, before=before, after=after, status=r.get("status", status),
         message=(r.get("message") or "").strip() or None, ok=ok,
         note="takes effect after the cartridge reboots" if ok else None)
    return 0 if ok else 3


def cmd_reboot(host, yes):
    if not yes:
        emit("error", error="reboot restarts the cartridge (and with it whatever the ST is running); pass --yes")
        return 4
    if require_booster(host) is None:
        return 2
    try:
        status, _ = get(f"http://{host}/reboot.cgi", 30)
    except NET_ERRORS as e:
        emit("error", error=f"reboot request: {e}")
        return 3
    emit("reboot", host=host, status=status, text="the cartridge reboots in about 5 s")
    return 0


def main(argv):
    args = list(argv[1:])
    host = DEFAULT_HOST
    if len(args) >= 2 and args[0] == "--host":
        host = args[1]
        args = args[2:]
    if not args:
        print(__doc__)
        return 4
    verb, rest = args[0], args[1:]
    if verb == "status":
        return cmd_status(host)
    if verb == "apps":
        return cmd_apps(host)
    if verb == "catalog":
        return cmd_catalog(host)
    if verb == "back":
        return cmd_back(host, "--wait" in rest)
    if verb == "update" and rest:
        return cmd_install(host, rest[0], update=True)
    if verb == "delete" and rest:
        return cmd_delete(host, rest[0], "--yes" in rest)
    if verb == "info":
        return cmd_info(host)
    if verb == "wifi":
        return cmd_wifi(host)
    if verb == "set" and len(rest) >= 2:
        return cmd_set(host, rest[0], rest[1], "--yes" in rest)
    if verb == "reboot":
        return cmd_reboot(host, "--yes" in rest)
    if verb == "launch" and rest:
        return cmd_launch(host, rest[0], "--wait" in rest)
    if verb == "install" and rest:
        return cmd_install(host, rest[0])
    print(__doc__)
    return 4


if __name__ == "__main__":
    sys.exit(main(sys.argv))
