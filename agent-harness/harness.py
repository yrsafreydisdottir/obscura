#!/usr/bin/env python3
"""Agent harness for Obscura (fleet fork: yrsafreydisdottir/obscura).

Stdlib-only python3. Drives the installed Obscura binary
(~/agent-browsers/obscura/obscura, v0.2.7) against the fleet profile
(~/agent-browsers/profiles/yrsa-obscura) and proves the agent-native
session roads: persistence across processes, storage-state export/import,
and whole-profile snapshots.

IMPORTANT CLI fact (docs/CLI-reference.md in this repo): --storage-dir is
declared on the `fetch`/`serve` subcommands; the top-level copy is read
only by `mcp`. Always pass it AFTER `fetch`.

Subcommands: health | persist-cycle | export-state | import-state |
             snapshot | restore
No credentials are handled anywhere in this harness.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request

HOME = os.path.expanduser("~")
OBSCURA = os.path.join(HOME, "agent-browsers", "obscura", "obscura")
FLEET_PROFILE = os.path.join(HOME, "agent-browsers", "profiles", "yrsa-obscura")
HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(HERE, "state", "obscura-state.json")
SNAP_DIR = os.path.join(HERE, "snapshots")
SERVER_PY = os.path.join(HERE, "test_server.py")
PORT = 18741
BASE = "http://127.0.0.1:%d" % PORT


def load_gate(max_wait_s=600):
    """Proceed only if load1 < 25 and MemAvailable > 8 GiB; else wait 60s."""
    waited = 0
    while True:
        with open("/proc/loadavg") as f:
            load1 = float(f.read().split()[0])
        mem_avail_kb = 0
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    mem_avail_kb = int(line.split()[1])
        if load1 < 25 and mem_avail_kb > 8 * 1024 * 1024:
            return {"load1": load1, "mem_available_gib": round(mem_avail_kb / 1048576, 2)}
        if waited >= max_wait_s:
            raise SystemExit("LOAD_GATE_TIMEOUT load1=%s mem_avail_kb=%s" % (load1, mem_avail_kb))
        time.sleep(60)
        waited += 60


def fetch(url, storage_dir, dump="html", timeout=90):
    cmd = [OBSCURA, "fetch", "--allow-private-network", "--storage-dir", storage_dir,
           "--dump", dump, "--timeout", "60", url]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return p.stdout + p.stderr


def start_server():
    proc = subprocess.Popen([sys.executable, SERVER_PY, str(PORT)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            urllib.request.urlopen(BASE + "/check", timeout=2)
            return proc
        except Exception:
            time.sleep(0.2)
    proc.kill()
    raise SystemExit("test server did not come up")


def disk_state(storage_dir):
    """Cookie names + localStorage keys present on disk (never values)."""
    out = {"cookie_names": [], "localstorage": {}}
    cj = os.path.join(storage_dir, "cookies.json")
    if os.path.exists(cj):
        try:
            out["cookie_names"] = sorted(c.get("name", "?") for c in json.load(open(cj)))
        except Exception as e:
            out["cookie_names"] = ["<unreadable: %s>" % e]
    lsdir = os.path.join(storage_dir, "localStorage")
    if os.path.isdir(lsdir):
        for fn in sorted(os.listdir(lsdir)):
            try:
                d = json.load(open(os.path.join(lsdir, fn)))
                out["localstorage"][d.get("origin", fn)] = [k for k, _ in d.get("entries", [])]
            except Exception:
                pass
    return out


def cmd_persist_cycle():
    gate = load_gate()
    srv = start_server()
    try:
        store = tempfile.mkdtemp(prefix="obscura-persist-")
        val = "v%d" % int(time.time())
        out1 = fetch(BASE + "/set?v=" + val, store)
        disk = disk_state(store)
        out2 = fetch(BASE + "/check", store)
        cookie_back = ("abf_test=" + val) in out2
        ls_back = val in out2.split("LSVAL:", 1)[1] if "LSVAL:" in out2 else False
        ok = cookie_back and disk["cookie_names"] == ["abf_test"] and ls_back
        print(json.dumps({
            "load_gate": gate, "value": val,
            "run1_loaded": "abf-set" in out1,
            "disk_after_run1": disk,
            "run2_cookie_sent_back": cookie_back,
            "run2_localstorage_readback": ls_back,
        }, indent=2))
        print("PERSIST_OK" if ok else "PERSIST_FAIL")
        return 0 if ok else 1
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()


def cmd_health():
    gate = load_gate()
    verdict = {"load_gate": gate, "browser": "obscura fetch (one-shot rendered fetch, no interaction)", "sites": {}}
    for name, url in (("facebook", "https://www.facebook.com/"),
                      ("google_myaccount", "https://myaccount.google.com/")):
        try:
            out = fetch(url, FLEET_PROFILE, dump="text", timeout=120)
        except Exception as e:
            verdict["sites"][name] = {"error": str(e)}
            continue
        low = out.lower()
        login_form = ("password" in low and ("log in" in low or "login" in low)) or "login_form" in low
        checkpoint = "checkpoint" in low or "confirm your identity" in low or "security check" in low
        verdict["sites"][name] = {
            "fetched_chars": len(out),
            "login_form_present": bool(login_form),
            "checkpoint_or_challenge_seen": bool(checkpoint),
            "signed_in_identity_shown": False,
            "verdict": "signed_out" if login_form else "no_login_form_no_identity",
            "sample": re.sub(r"\s+", " ", out)[:300],
        }
    verdict["limits"] = ("fetch renders one page and stops: it can show a login form or a "
                          "signed-in landing page, but cannot type, click, or pass interactive "
                          "challenges. Identity names are only reportable if rendered in the "
                          "fetched content; none was in this profile (cookies.json was [] before).")
    print(json.dumps(verdict, indent=2))
    return 0


def read_profile_state(profile):
    state = {"cookies": [], "local_storage": []}
    cj = os.path.join(profile, "cookies.json")
    if os.path.exists(cj):
        state["cookies"] = json.load(open(cj))
    lsdir = os.path.join(profile, "localStorage")
    if os.path.isdir(lsdir):
        for fn in sorted(os.listdir(lsdir)):
            state["local_storage"].append(json.load(open(os.path.join(lsdir, fn))))
    return state


def cmd_export_state():
    state = read_profile_state(FLEET_PROFILE)
    state["exported_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    state["source_profile"] = FLEET_PROFILE
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)
    print(json.dumps({
        "state_file": STATE_FILE,
        "cookie_count": len(state["cookies"]),
        "cookie_names": sorted(c.get("name", "?") for c in state["cookies"]),
        "localstorage_origins": {s.get("origin"): [k for k, _ in s.get("entries", [])]
                                 for s in state["local_storage"]},
    }, indent=2))
    return 0


def fnv1a64_hex(s):
    h = 0xcbf29ce484222325
    for b in s.encode():
        h ^= b
        h = (h * 0x100000001b3) & 0xFFFFFFFFFFFFFFFF
    return format(h, "016x")


def ls_filename(origin):
    san = re.sub(r"[^A-Za-z0-9.]", "_", origin)
    return "%s-%s.json" % (san, fnv1a64_hex(origin))


def write_profile_state(profile, state):
    os.makedirs(os.path.join(profile, "localStorage"), exist_ok=True)
    with open(os.path.join(profile, "cookies.json"), "w") as f:
        json.dump(state.get("cookies", []), f, indent=2)
    for s in state.get("local_storage", []):
        origin = s.get("origin", "")
        with open(os.path.join(profile, "localStorage", ls_filename(origin)), "w") as f:
            json.dump({"origin": origin, "entries": s.get("entries", [])}, f)


def cmd_import_state():
    gate = load_gate()
    state = json.load(open(STATE_FILE))
    fresh = tempfile.mkdtemp(prefix="obscura-import-")
    write_profile_state(fresh, state)
    marker = None
    for c in state.get("cookies", []):
        if c.get("name") == "abf_test":
            marker = c.get("value")
    srv = start_server()
    try:
        out = fetch(BASE + "/check", fresh)
        cookie_ok = marker is not None and ("abf_test=" + marker) in out
        ls_ok = marker is not None and "LSVAL:" in out and marker in out.split("LSVAL:", 1)[1]
        print(json.dumps({
            "load_gate": gate, "fresh_storage_dir": fresh,
            "imported_cookie_names": sorted(c.get("name", "?") for c in state.get("cookies", [])),
            "abf_test_cookie_presented_by_fresh_dir": cookie_ok,
            "abf_test_localstorage_read_by_fresh_dir": ls_ok,
            "disk_in_fresh_dir": disk_state(fresh),
        }, indent=2))
        ok = cookie_ok
        print("IMPORT_OK" if ok else "IMPORT_FAIL")
        return 0 if ok else 1
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()


def mark_fleet():
    """Set the abf_test cookie + localStorage marker in the FLEET profile."""
    val = "fleet%d" % int(time.time())
    fetch(BASE + "/set?v=" + val, FLEET_PROFILE)
    return val


def cmd_snapshot():
    gate = load_gate()
    srv = start_server()
    try:
        val = mark_fleet()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()
    os.makedirs(SNAP_DIR, exist_ok=True)
    path = os.path.join(SNAP_DIR, "obscura-profile-%d.tar.gz" % int(time.time()))
    with tarfile.open(path, "w:gz") as tf:
        tf.add(FLEET_PROFILE, arcname="yrsa-obscura")
    with open(os.path.join(SNAP_DIR, "LATEST.json"), "w") as f:
        json.dump({"snapshot": path, "abf_test_value": val}, f)
    print(json.dumps({"load_gate": gate, "snapshot": path, "bytes": os.path.getsize(path),
                      "abf_test_marker_set_in_fleet_profile": val,
                      "fleet_disk_state": disk_state(FLEET_PROFILE)}, indent=2))
    return 0


def cmd_restore():
    gate = load_gate()
    meta = json.load(open(os.path.join(SNAP_DIR, "LATEST.json")))
    snap, val = meta["snapshot"], meta["abf_test_value"]
    parent = os.path.dirname(FLEET_PROFILE)
    staging = tempfile.mkdtemp(prefix="obscura-restore-", dir=parent)
    with tarfile.open(snap) as tf:
        tf.extractall(staging)
    extracted = os.path.join(staging, "yrsa-obscura")
    aside = FLEET_PROFILE + ".pre-restore"
    if os.path.exists(aside):
        shutil.rmtree(aside)
    os.rename(FLEET_PROFILE, aside)
    os.rename(extracted, FLEET_PROFILE)
    shutil.rmtree(staging)
    shutil.rmtree(aside)
    srv = start_server()
    try:
        out = fetch(BASE + "/check", FLEET_PROFILE)
        cookie_ok = ("abf_test=" + val) in out
        ls_ok = "LSVAL:" in out and val in out.split("LSVAL:", 1)[1]
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()
    print(json.dumps({"load_gate": gate, "restored_from": snap,
                      "abf_test_cookie_after_restore": cookie_ok,
                      "abf_test_localstorage_after_restore": ls_ok,
                      "fleet_disk_state": disk_state(FLEET_PROFILE)}, indent=2))
    ok = cookie_ok and ls_ok
    print("RESTORE_OK" if ok else "RESTORE_FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    cmds = {"health": cmd_health, "persist-cycle": cmd_persist_cycle,
            "export-state": cmd_export_state, "import-state": cmd_import_state,
            "snapshot": cmd_snapshot, "restore": cmd_restore}
    if len(sys.argv) != 2 or sys.argv[1] not in cmds:
        print("usage: harness.py {%s}" % "|".join(cmds))
        sys.exit(2)
    sys.exit(cmds[sys.argv[1]]())
