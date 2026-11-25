"""Tests of booster.py (the Booster worker) against a fake Booster: no cartridge, no catalog server, no network.

`get` and `probe` are replaced: the fake answers the URLs booster.py asks for and raises on any other, so a
test that reaches for something it did not set up fails instead of going to the LAN or the internet.

Gaps / not covered: Booster's real answers (what download.cgi does with an installed uuid, how long dlstat
keeps phase 5 from an earlier install, which keys wificonf really carries) are not reproduced; the fake only
stands for the shapes booster.py reads. Nothing here downloads the app binary a catalog entry names."""
import base64
import io
import json
import unittest
from contextlib import redirect_stdout
from unittest import mock

import booster

HOST = "fake.invalid"
DEVOPS = booster.ALIASES["devops"][0]
FILES = booster.ALIASES["files"][0]
DRIVES = booster.ALIASES["studio"][0]
PUBLIC = booster.CATALOGS[0]
ENTRY = {"uuid": DEVOPS, "name": "DevOps toolkit", "version": "v1.2.0", "description": "x", "binary": "http://x.invalid/devops.uf2"}


class FakeBooster:
    def __init__(self, installed=(), catalogs=None, dlstat=(), device=None, wifi=None, after_install=None):
        self.installed = list(installed)  # what mngr_fsfirst/fsnext list
        self.after_install = after_install  # what they list once dlstat reached phase 5
        self.catalogs = {PUBLIC: [ENTRY]} if catalogs is None else catalogs  # url -> list or exception
        self.dlstat = list(dlstat)
        self.device = {"APPS_CATALOG_URL": PUBLIC} if device is None else device
        self.wifi = wifi if wifi is not None else {"WIFI_SSID": "home", "WIFI_COUNTRY": "US"}
        self.asked = []
        self.cursor = 0
        self.done = False

    def params(self, d):
        return json.dumps({"params": [{"name": k, "value": v} for k, v in d.items()]}).encode()

    def get(self, url, timeout):
        self.asked.append(url)
        if url in self.catalogs:
            c = self.catalogs[url]
            if isinstance(c, BaseException):
                raise c
            return 200, json.dumps(c).encode()
        base = f"http://{HOST}/"
        assert url.startswith(base), f"unexpected URL {url}"
        path = url[len(base):]
        if path == "mngr_fsfirst.cgi":
            self.cursor = 0
        if path in ("mngr_fsfirst.cgi", "mngr_fsnext.cgi"):
            apps = self.after_install if (self.done and self.after_install is not None) else self.installed
            if self.cursor < len(apps):
                self.cursor += 1
                return 200, json.dumps(apps[self.cursor - 1]).encode()
            return 200, b"{}"
        if path == "deviceconf.shtml":
            if isinstance(self.device, BaseException):
                raise self.device
            return 200, self.params(self.device)
        if path == "wificonf.shtml":
            return 200, self.params(self.wifi)
        if path == "tcpipconf.shtml":
            return 200, self.params({"DHCP": "true"})
        if path == "system.shtml":
            return 200, b'<div><span>SSID</span></div><div class="value-cell">home</div>'
        if path == "mngr_home.shtml":
            return 200, b""
        if path.startswith("download.cgi?json="):
            return 200, b"ok"
        if path == "dlstat.shtml":
            d = self.dlstat.pop(0) if len(self.dlstat) > 1 else self.dlstat[0]
            if d.get("ph") == 5:
                self.done = True
            return 200, json.dumps(d).encode()
        if path.startswith("mngr_launchapp.cgi?"):
            return 200, b"ok"
        raise AssertionError(f"unexpected URL {url}")

    def sent_entry(self):
        u = next(x for x in self.asked if "download.cgi?json=" in x)
        blob = u.split("json=", 1)[1].split("&", 1)[0]
        return json.loads(base64.b64decode(blob)), u.endswith("&update=T")


def run(argv, fake, modes=("booster",)):
    seq = list(modes)

    def probe(host, timeout=3.0):
        m = seq.pop(0) if len(seq) > 1 else seq[0]
        return m, ("v2.0.0" if m == "booster" else None), {}

    clock = [1000.0]

    def sleep(s):
        clock[0] += s

    out = io.StringIO()
    with mock.patch.object(booster, "get", fake.get), mock.patch.object(booster, "probe", probe), \
            mock.patch.object(booster.time, "sleep", sleep), mock.patch.object(booster.time, "time", lambda: clock[0]), \
            redirect_stdout(out):
        code = booster.main(["booster.py", "--host", HOST] + argv)
    return code, [json.loads(x) for x in out.getvalue().splitlines() if x.startswith("{")], out.getvalue()


INSTALLED_DEVOPS = {"uuid": DEVOPS, "name": "DevOps toolkit", "version": "v1.1.0"}
DONE = [{"ph": 2, "pct": 50}, {"ph": 5, "pct": 100}]


class ConfirmTest(unittest.TestCase):
    """G03: update replaces an installed app, so the worker refuses it without --yes, before asking anything."""

    def test_update_without_yes_refuses_and_contacts_nothing(self):
        fake = FakeBooster(installed=[INSTALLED_DEVOPS], dlstat=DONE)
        code, evs, _ = run(["update", "devops"], fake)
        self.assertEqual(code, 4)
        self.assertEqual(fake.asked, [])
        self.assertIn("--yes", evs[-1]["error"])

    def test_update_with_yes_sends_the_update_flag(self):
        fake = FakeBooster(installed=[INSTALLED_DEVOPS], dlstat=DONE, after_install=[dict(INSTALLED_DEVOPS, version="v1.2.0")])
        code, evs, _ = run(["update", "devops", "--yes"], fake)
        self.assertEqual(code, 0)
        self.assertTrue(fake.sent_entry()[1])

    def test_delete_set_and_reboot_still_refuse_without_yes(self):
        for argv in (["delete", "devops"], ["set", "WIFI_POWER", "3"], ["reboot"]):
            fake = FakeBooster()
            code, _, _ = run(argv, fake)
            self.assertEqual(code, 4, argv)
            self.assertEqual(fake.asked, [], argv)


class InstallTest(unittest.TestCase):
    """G12: install does not send an installed uuid, and success is read back from Booster's app list."""

    def test_install_of_an_installed_app_is_refused_and_nothing_is_sent(self):
        fake = FakeBooster(installed=[INSTALLED_DEVOPS], dlstat=DONE)
        code, evs, _ = run(["install", "devops"], fake)
        self.assertEqual(code, 4)
        self.assertFalse(any("download.cgi" in u for u in fake.asked))
        self.assertIn("update", evs[-1]["error"])

    def test_install_success_is_read_back(self):
        fake = FakeBooster(installed=[], dlstat=DONE, after_install=[dict(INSTALLED_DEVOPS, version="v1.2.0")])
        code, evs, _ = run(["install", "devops"], fake)
        self.assertEqual(code, 0)
        done = [e for e in evs if e["ev"] == "installed"][0]
        self.assertEqual(done["installed_version"], "v1.2.0")
        self.assertEqual(done["catalog"], PUBLIC)
        entry, update = fake.sent_entry()
        self.assertFalse(update)
        self.assertEqual(entry["uuid"], DEVOPS)

    def test_phase_5_with_the_app_missing_from_the_list_is_a_failure(self):
        fake = FakeBooster(installed=[], dlstat=DONE, after_install=[])
        code, evs, _ = run(["install", "devops"], fake)
        self.assertEqual(code, 3)
        self.assertFalse(any(e["ev"] == "installed" for e in evs))
        self.assertIn("not in", evs[-1]["error"])

    def test_update_that_leaves_the_old_version_is_a_failure(self):
        fake = FakeBooster(installed=[INSTALLED_DEVOPS], dlstat=DONE, after_install=[INSTALLED_DEVOPS])
        code, evs, _ = run(["update", "devops", "--yes"], fake)
        self.assertEqual(code, 3)
        self.assertIn("v1.1.0", evs[-1]["error"])


class CatalogTest(unittest.TestCase):
    """G11: a fallback away from the device's own catalog is said, and an install names the catalog it used."""

    OWN = "http://catalog.invalid/apps.json"

    def test_a_failed_device_catalog_is_said_before_the_public_one_is_used(self):
        fake = FakeBooster(catalogs={self.OWN: OSError("refused"), PUBLIC: [ENTRY]}, device={"APPS_CATALOG_URL": self.OWN})
        code, evs, _ = run(["catalog"], fake)
        self.assertEqual(code, 0)
        logs = " ".join(e.get("text", "") for e in evs if e["ev"] == "log")
        self.assertIn(self.OWN, logs)
        self.assertIn(PUBLIC, logs)
        self.assertEqual(evs[-1]["host"], PUBLIC)

    def test_an_unreadable_device_setting_is_said(self):
        fake = FakeBooster(device=OSError("timed out"))
        code, evs, _ = run(["catalog"], fake)
        self.assertEqual(code, 0)
        self.assertTrue(any(e["ev"] == "log" and "catalog setting" in e["text"] for e in evs))

    def test_the_device_catalog_serves_when_it_answers_with_no_note(self):
        fake = FakeBooster(catalogs={self.OWN: [ENTRY], PUBLIC: AssertionError("not asked")}, device={"APPS_CATALOG_URL": self.OWN})
        code, evs, _ = run(["catalog"], fake)
        self.assertEqual(code, 0)
        self.assertEqual(evs[-1]["host"], self.OWN)
        self.assertFalse(any(e["ev"] == "log" for e in evs))

    def test_install_records_the_fallback_catalog(self):
        fake = FakeBooster(installed=[], dlstat=DONE, catalogs={self.OWN: OSError("refused"), PUBLIC: [ENTRY]},
                           device={"APPS_CATALOG_URL": self.OWN}, after_install=[dict(INSTALLED_DEVOPS, version="v1.2.0")])
        code, evs, _ = run(["install", "devops"], fake)
        self.assertEqual(code, 0)
        self.assertEqual([e for e in evs if e["ev"] == "install"][0]["catalog"], PUBLIC)
        self.assertTrue(any(e["ev"] == "log" and self.OWN in e["text"] for e in evs))

    def test_catalog_urls_in_output_leave_out_query_and_credentials(self):
        own = "http://u:pw-secret-1@catalog.invalid/apps.json?key=tok-secret-2"
        fake = FakeBooster(catalogs={own: OSError("refused"), PUBLIC: [ENTRY]}, device={"APPS_CATALOG_URL": own})
        code, _, text = run(["catalog"], fake)
        self.assertEqual(code, 0)
        self.assertNotIn("pw-secret-1", text)
        self.assertNotIn("tok-secret-2", text)


class UrlLeakTest(unittest.TestCase):
    """Security review: an error whose text holds the whole secret-bearing catalog URL never reaches the output."""

    OWN = "http://cat-user:pw-secret-1@catalog.invalid:8080/apps.json?key=tok-secret-2&x=1#frag-secret-3"
    SECRETS = ("pw-secret-1", "tok-secret-2", "frag-secret-3", "cat-user:", "cat-user%3A",
               "pw-secret-1".replace("-", "%2D"))

    def leaky(self, fake):
        real = fake.get

        def get(url, timeout):
            if url == self.OWN:
                fake.asked.append(url)
                raise OSError(f"nonnumeric port: '{url}' (netloc cat-user:pw-secret-1@catalog.invalid:8080, "
                              f"query key=tok-secret-2, quoted {booster.urllib.parse.quote(url, safe='')})")
            return real(url, timeout)
        return get

    def run_leaky(self, argv, fake):
        fake.get = self.leaky(fake)  # run() patches booster.get with fake.get
        return run(argv, fake)

    def test_a_failed_catalog_error_text_is_scrubbed(self):
        fake = FakeBooster(catalogs={PUBLIC: [ENTRY]}, device={"APPS_CATALOG_URL": self.OWN})
        code, evs, text = self.run_leaky(["catalog"], fake)
        self.assertEqual(code, 0)
        for secret in self.SECRETS:
            self.assertNotIn(secret, text)
        self.assertTrue(any(e["ev"] == "log" and "OSError" in e["text"] for e in evs))

    def test_no_catalog_answering_is_scrubbed_too(self):
        fake = FakeBooster(catalogs={PUBLIC: OSError("refused"), booster.CATALOGS[1]: OSError("refused")},
                           device={"APPS_CATALOG_URL": self.OWN})
        code, _, text = self.run_leaky(["catalog"], fake)
        self.assertEqual(code, 2)
        for secret in self.SECRETS:
            self.assertNotIn(secret, text)

    def test_get_sends_userinfo_as_basic_auth_never_in_the_url(self):
        seen = []

        def urlopen(req, timeout=None):
            seen.append(req)
            raise booster.urllib.error.URLError(f"refused {req.full_url}")

        with mock.patch.object(booster.urllib.request, "urlopen", urlopen):
            with self.assertRaises(booster.urllib.error.URLError):
                booster.get(self.OWN, 5)
        req = seen[0]
        self.assertEqual(req.full_url, "http://catalog.invalid:8080/apps.json?key=tok-secret-2&x=1")
        self.assertEqual(req.get_header("Authorization"),
                         "Basic " + base64.b64encode(b"cat-user:pw-secret-1").decode())


class InfoTest(unittest.TestCase):
    """G11: cart info never prints a secret-looking setting."""

    def test_passwords_and_keys_are_redacted(self):
        fake = FakeBooster(wifi={"WIFI_SSID": "home", "WIFI_PASSWORD": "pw-secret-1", "WIFI_PSK": "psk-secret-2",
                                 "WIFI_AUTH": "WPA2", "WIFI_COUNTRY": "US"},
                           device={"APPS_CATALOG_URL": PUBLIC, "API_TOKEN": "tok-secret-3"})
        code, evs, text = run(["info"], fake)
        self.assertEqual(code, 0)
        for secret in ("pw-secret-1", "psk-secret-2", "tok-secret-3"):
            self.assertNotIn(secret, text)
        dev = evs[-1]
        self.assertEqual(dev["wificonf"]["WIFI_PASSWORD"], "(set, not shown)")
        self.assertEqual(dev["wificonf"]["WIFI_SSID"], "home")
        self.assertEqual(dev["wificonf"]["WIFI_AUTH"], "WPA2")
        self.assertEqual(dev["deviceconf"]["APPS_CATALOG_URL"], PUBLIC)

    def test_an_empty_secret_says_so(self):
        fake = FakeBooster(wifi={"WIFI_SSID": "home", "WIFI_PASSWORD": ""})
        _, evs, _ = run(["info"], fake)
        self.assertEqual(evs[-1]["wificonf"]["WIFI_PASSWORD"], "")


class LaunchTest(unittest.TestCase):
    """G12: launching an app with no network side is told as unconfirmed, and a blip of Booster is not a launch."""

    def test_a_short_blip_of_booster_is_not_taken_for_the_launch(self):
        # Booster answers, drops one probe, answers again for the rest of the wait
        fake = FakeBooster()
        code, evs, _ = run(["launch", "studio", "--wait"], fake, modes=["booster", "offline", "booster"])
        self.assertEqual(code, 6)

    def test_booster_gone_for_good_is_an_unconfirmed_launch(self):
        fake = FakeBooster()
        code, evs, _ = run(["launch", "studio", "--wait"], fake, modes=["booster", "offline"])
        self.assertEqual(code, 0)
        last = evs[-1]
        self.assertEqual(last["ev"], "cartridge")
        self.assertIs(last["confirmed"], False)
        self.assertIn("cannot be confirmed", last["detail"])

    def test_another_manage_app_answering_is_not_the_asked_app(self):
        fake = FakeBooster()
        code, evs, _ = run(["launch", "studio", "--wait"], fake, modes=["booster", "files"])
        self.assertEqual(code, 3)
        self.assertIn("files", evs[-1]["error"])

    def test_a_manage_app_is_confirmed_when_it_answers(self):
        fake = FakeBooster()
        code, evs, _ = run(["launch", "devops", "--wait"], fake, modes=["booster", "offline", "devops"])
        self.assertEqual(code, 0)
        self.assertIs(evs[-1]["confirmed"], True)


if __name__ == "__main__":
    unittest.main()
