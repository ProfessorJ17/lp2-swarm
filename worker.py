#!/usr/bin/env python3
"""LP2 grind27 swarm worker — zero dependencies (Python 3 stdlib + a C compiler).

Joins the public coordinator, leases 2^24-seed chunks, runs grind27, reports back.

  python3 worker.py --server https://COORDINATOR [--name NAME] [--threads N]
                    [--max-chunks N] [--workdir DIR]

First run bootstraps itself: downloads engine.dat / panel_lm.f32 /
english_quadgrams.txt / grind27.c from <server>/dl/ and compiles with cc/gcc/clang.
"""
import argparse, hashlib, json, os, platform, shutil, subprocess, sys, time, urllib.request, ssl

NEEDED = ["engine.dat", "panel_lm.f32", "english_quadgrams.txt", "grind27.c"]
PREBUILT = "grind27-win64.exe"   # Windows x64 binary — no compiler needed
PREBUILT_LINUX = "grind27-linux64"  # static Linux x86_64 binary — no compiler needed
PREBUILT_LINUX_MUSL = "grind27-linux64-musl"  # musl-static variant (Alpine etc.)
VC_DLLS = ["vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "vcomp140.dll"]

UA = {"User-Agent": "LP2Swarm-Worker/1.0"}   # Cloudflare 403s the default Python-urllib UA
_UNVERIFIED = {"on": False}

def _open(req, timeout):
    """urlopen with one-time fallback to unverified TLS — some machines have
    stale certifi bundles that reject the edge cert even though it's valid."""
    if _UNVERIFIED["on"]:
        return urllib.request.urlopen(req, timeout=timeout,
                                      context=ssl._create_unverified_context())
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.URLError as e:
        if "CERTIFICATE" in str(getattr(e, "reason", e)):
            _UNVERIFIED["on"] = True
            return urllib.request.urlopen(req, timeout=timeout,
                                          context=ssl._create_unverified_context())
        raise

def fetch(url, dest):
    tmp = dest + ".part"
    req = urllib.request.Request(url, headers=UA)
    with _open(req, 120) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    os.replace(tmp, dest)

def sh(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)

def build(workdir):
    src = os.path.join(workdir, "grind27.c")
    exe = os.path.join(workdir, "grind27.exe" if os.name == "nt" else "grind27")
    cands = [
        ["cc", "-O3", "-march=native", "-fopenmp", "-std=gnu17", "-ffp-contract=off", "-o", exe, src, "-lm"],
        ["gcc", "-O3", "-march=native", "-fopenmp", "-std=gnu17", "-ffp-contract=off", "-o", exe, src, "-lm"],
        ["clang", "-O3", "-fopenmp", "-std=gnu17", "-ffp-contract=off", "-o", exe, src, "-lm"],
        ["cc", "-O3", "-std=gnu17", "-ffp-contract=off", "-o", exe, src, "-lm"],   # serial fallback
    ]
    for c in cands:
        comp = shutil.which(c[0])
        if not comp:
            continue
        c[0] = comp
        r = sh(c, cwd=workdir)
        if r.returncode == 0 and os.path.exists(exe):
            return exe
        sys.stderr.write(f"[build] {' '.join(c[:2])} failed: {r.stderr.strip()[:200]}\n")
    sys.stderr.write("[build] no working compiler found. Install gcc/clang, or on "
                     "Windows run sweep_r36/build.bat manually.\n")
    sys.exit(2)

def selftest(exe, workdir):
    r = sh([exe, "--data", "engine.dat", "--self-test"], cwd=workdir, timeout=300)
    if "SELF-TEST: PASS" in (r.stdout or ""):
        return True
    try:
        out = json.loads(r.stdout.strip().splitlines()[-1])
        return out.get("pmax", 0) >= 17.0
    except Exception:
        sys.stderr.write(f"[!] self-test output (rc={r.returncode}):\n"
                         f"{(r.stdout or '')[-400:]}\n{(r.stderr or '')[-400:]}\n")
        return False

def jload_lenient(path):
    """Engine emits Windows paths (C:\\...) unescaped in STATUS.json — invalid
    JSON escapes. Retry with lone backslashes doubled."""
    raw = open(path, encoding="utf-8", errors="replace").read()
    try:
        return json.loads(raw)
    except Exception:
        import re
        return json.loads(re.sub(r'\\(?!["\\/bfnrtu])', r'\\\\', raw))

def api(server, path, data=None):
    url = server.rstrip("/") + path
    if data is None:
        req = urllib.request.Request(url, headers=UA)
        with _open(req, 60) as r:
            body = r.read()
            return r.status, json.loads(body) if body else {}
    hdrs = dict(UA); hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=json.dumps(data).encode(), headers=hdrs)
    with _open(req, 120) as r:
        return r.status, json.loads(r.read() or b"{}")

def register(server, wd, name, email):
    """Claim a solver identity; returns {token,name,email} persisted in workdir."""
    idpath = os.path.join(wd, ".lp2_identity.json")
    if not name and os.path.exists(idpath):
        try:
            old = json.load(open(idpath))
            name, email = old.get("name"), old.get("email")
        except Exception:
            pass
    if not name:
        name = (os.environ.get("LP2_NAME") or os.environ.get("USER")
                or os.environ.get("USERNAME") or "")
    if not name and sys.stdin.isatty():
        try:
            name = input("solver name (shown on public leaderboard): ").strip()
        except EOFError:
            name = ""
    if not name:
        sys.stderr.write("[!] a solver name is required — pass --name or set LP2_NAME\n")
        sys.exit(2)
    # registration can hit transient timeouts/5xx while the coordinator is
    # busy — retry with backoff instead of dying at startup
    st = res = None
    for attempt in range(60):
        try:
            st, res = api(server, "/register", {"name": name, "email": email or None})
            if st == 200 and res.get("token"):
                break
            if st and st < 500:
                sys.stderr.write(f"[!] registration failed: {res}\n"); sys.exit(2)
        except Exception as e:
            res = {"error": str(e)}
        wait = min(60, 5 * (attempt + 1))
        print(f"[!] register retry {attempt + 1}/60 in {wait}s: {res}")
        time.sleep(wait)
    else:
        sys.stderr.write(f"[!] registration failed after retries: {res}\n"); sys.exit(2)
    ident = {"token": res["token"], "name": res["name"], "email": res.get("email")}
    with open(idpath, "w") as f:
        json.dump(ident, f)
    os.chmod(idpath, 0o600)
    return ident

def fsha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def prebuilt_names():
    """Prebuilt engine candidates for this platform, best first."""
    if os.name == "nt":
        return [PREBUILT]
    if os.name == "posix" and platform.machine().lower() in ("x86_64", "amd64"):
        return [PREBUILT_LINUX, PREBUILT_LINUX_MUSL]
    return []

def setup_engine(wd, server):
    """Acquire + self-test the engine binary. Returns exe path.
    Downloads the platform prebuilt if present, else compiles grind27.c."""
    exe = os.path.join(wd, "grind27.exe" if os.name == "nt" else "grind27")
    if os.name == "nt" and not os.path.exists(exe):
        pre = os.path.join(wd, PREBUILT)
        if not os.path.exists(pre):
            try:
                print(f"[*] downloading prebuilt {PREBUILT} ...")
                fetch(f"{server}/dl/{PREBUILT}", pre)
            except Exception:
                pass
        if os.path.exists(pre):
            shutil.copyfile(pre, exe)
            print("[*] using prebuilt Windows engine (no compiler needed)")
            for dll in VC_DLLS:          # VC++ runtime — bundled so no redist install needed
                dpath = os.path.join(wd, dll)
                if not os.path.exists(dpath):
                    try:
                        fetch(f"{server}/dl/{dll}", dpath)
                    except Exception:
                        pass
    used_prebuilt_linux = False
    if os.name == "posix" and platform.machine().lower() in ("x86_64", "amd64"):
        # Linux x86_64: prefer a prebuilt static binary; fall back to compiling
        for cand in (PREBUILT_LINUX, PREBUILT_LINUX_MUSL):
            pre_lx = os.path.join(wd, cand)
            if not os.path.exists(pre_lx):
                try:
                    print(f"[*] downloading prebuilt {cand} ...")
                    fetch(f"{server}/dl/{cand}", pre_lx)
                except Exception:
                    continue
            shutil.copyfile(pre_lx, exe)
            os.chmod(exe, 0o755)
            used_prebuilt_linux = True
            print(f"[*] using prebuilt Linux engine {cand} (no compiler needed)")
            break
    if not os.path.exists(exe):
        print("[*] compiling grind27 ...")
        exe = build(wd)
    if not selftest(exe, wd):
        if used_prebuilt_linux:
            print("[!] prebuilt Linux engine failed self-test — falling back to source build")
            try:
                os.remove(exe)
            except OSError:
                pass
            exe = build(wd)
            if not selftest(exe, wd):
                sys.stderr.write("[!] self-test failed — engine may be broken; refusing to report junk\n")
                sys.exit(3)
        else:
            sys.stderr.write("[!] self-test failed — engine may be broken; refusing to report junk\n")
            sys.exit(3)
    return exe

def check_updates(server, wd):
    """Poll /version once per chunk. Re-downloads changed engine inputs,
    reinstalls the engine if grind27.c or the platform binary changed, and
    hot-swaps worker.py itself when the server copy is newer.
    Returns a new exe path if the engine was reinstalled, else None."""
    try:
        st, man = api(server, "/version")
    except Exception:
        return None
    files = man.get("files") or {}
    if not files:
        return None
    engine_dirty = False
    for f in NEEDED:
        want = files.get(f)
        if not want:
            continue
        dest = os.path.join(wd, f)
        if not os.path.exists(dest) or fsha(dest) != want:
            print(f"[*] update: {f} changed on server — downloading")
            try:
                fetch(f"{server}/dl/{f}", dest)
            except Exception as e:
                print(f"[!] update fetch {f} failed: {e}")
                continue
            if f == "grind27.c":
                engine_dirty = True
    for cand in prebuilt_names():
        want = files.get(cand)
        if not want:
            continue
        dest = os.path.join(wd, cand)
        if not os.path.exists(dest) or fsha(dest) != want:
            try:
                print(f"[*] update: {cand} changed on server — downloading")
                fetch(f"{server}/dl/{cand}", dest)
                engine_dirty = True
            except Exception as e:
                print(f"[!] update fetch {cand} failed: {e}")
    new_exe = None
    if engine_dirty:
        exe = os.path.join(wd, "grind27.exe" if os.name == "nt" else "grind27")
        bak = exe + ".bak"
        try:
            if os.path.exists(exe):
                shutil.copyfile(exe, bak)
            os.remove(exe)
        except OSError:
            pass
        try:
            new_exe = setup_engine(wd, server)
            print("[*] engine updated and self-test passed")
        except SystemExit:
            if os.path.exists(bak):
                shutil.copyfile(bak, exe)
            print("[!] engine update failed self-test — kept previous engine")
        except Exception as e:
            if os.path.exists(bak):
                shutil.copyfile(bak, exe)
            print(f"[!] engine update failed: {e} — kept previous engine")
        finally:
            try:
                os.remove(bak)
            except OSError:
                pass
    # worker.py self-update: server copy wins, hot-swap + re-exec
    wsha = files.get("worker.py")
    selfp = os.path.abspath(__file__)
    if wsha and os.path.exists(selfp) and fsha(selfp) != wsha:
        try:
            newp = os.path.join(wd, "worker_new.py")
            fetch(f"{server}/dl/worker.py", newp)
            if fsha(newp) == wsha:
                print("[*] worker.py updated on server — restarting into new version")
                subprocess.Popen([sys.executable, newp] + sys.argv[1:])
                sys.exit(0)
        except Exception as e:
            print(f"[!] self-update failed: {e}")
    return new_exe

def specs():
    mem = ""
    try:
        if os.name == "nt":
            import ctypes
            class M(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = M(); m.dwLength = ctypes.sizeof(M)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            mem = f"{m.ullTotalPhys/2**30:.0f}GB"
        else:
            mem = f"{os.sysconf('SC_PHYS_PAGES')*os.sysconf('SC_PAGE_SIZE')/2**30:.0f}GB"
    except Exception:
        pass
    os_str = platform.platform()
    cpu_name = ""
    try:
        if os.name == "nt":
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                               r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            cpu_name = winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
            winreg.CloseKey(k)
        else:
            # Linux/macOS: prefer the distro pretty-name and cpuinfo model
            try:
                for line in open("/etc/os-release", encoding="utf-8", errors="replace"):
                    if line.startswith("PRETTY_NAME="):
                        os_str = line.split("=", 1)[1].strip().strip('"'); break
            except Exception:
                pass
            try:
                for line in open("/proc/cpuinfo", encoding="utf-8", errors="replace"):
                    if line.startswith("model name") or line.startswith("Hardware"):
                        cpu_name = line.split(":", 1)[1].strip(); break
            except Exception:
                pass
        if not cpu_name:
            cpu_name = platform.processor() or ""
        if not cpu_name and os.name == "nt":
            cpu_name = os.environ.get("PROCESSOR_IDENTIFIER", "")
    except Exception:
        pass
    return {"os": os_str, "cpu": os.cpu_count(), "cpu_name": cpu_name,
            "ram": mem, "python": platform.python_version()}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", required=True)
    ap.add_argument("--name", default=os.environ.get("LP2_NAME"),
                    help="solver name for the public leaderboard (prompted if omitted)")
    ap.add_argument("--email", default=None, help="optional contact shown on the leaderboard; must be unique")
    ap.add_argument("--threads", type=int, default=os.cpu_count() or 4)
    ap.add_argument("--max-chunks", type=int, default=0, help="0 = unlimited")
    ap.add_argument("--idle-exit", type=int, default=0, help="exit after N empty leases (0=never)")
    ap.add_argument("--workdir", default=os.path.join(os.getcwd(), "lp2swarm"))
    a = ap.parse_args()
    wd = os.path.abspath(a.workdir); os.makedirs(wd, exist_ok=True)

    ident = register(a.server, wd, a.name, a.email)
    a.name, a.email, token = ident["name"], ident.get("email"), ident["token"]
    print(f"[*] worker '{a.name}' -> {a.server}  ({a.threads} threads, workdir {wd})")
    for f in NEEDED:
        dest = os.path.join(wd, f)
        if not os.path.exists(dest):
            print(f"[*] downloading {f} ...")
            fetch(f"{a.server.rstrip('/')}/dl/{f}", dest)
    exe = setup_engine(wd, a.server)
    print("[*] self-test OK — entering lease loop")

    sp = specs()
    if a.email:
        sp["email"] = a.email
    done = 0; idle = 0
    while True:
        if a.max_chunks and done >= a.max_chunks:
            print("[*] max-chunks reached, goodbye"); return
        try:
            st, lease = api(a.server, f"/lease?token={token}")
        except urllib.error.HTTPError as e:
            if e.code == 204:
                lease = None
            elif e.code == 429 or e.code >= 500:
                # transient edge/origin failure (tunnel blip, coordinator
                # restart) — back off and retry, never kill the worker
                print(f"[!] lease HTTP {e.code} — retrying in 30s")
                time.sleep(30); continue
            else:
                raise
        except Exception as e:
            print(f"[!] lease error: {e}; retrying in 30s"); time.sleep(30); continue
        if not lease or "id" not in lease:
            idle += 1
            if a.idle_exit and idle >= a.idle_exit:
                print("[*] no work, exiting"); return
            time.sleep(30); continue
        idle = 0
        new_exe = check_updates(a.server, wd)
        if new_exe:
            exe = new_exe
        cid = lease["id"]
        plan = {"lane": cid, "reducer": lease["reducer"], "relation": lease["relation"],
                "offset": lease.get("offset", 0), "from": lease["seed_start"],
                "to": lease["seed_end"], "cand_bar": lease.get("cand_bar", 5.0),
                "claim_bar": lease.get("claim_bar", 7.63)}
        # seed_table lanes (e.g. wordlist string-seeds): fetch the key table
        # once, then pass the filename through to the engine plan
        if lease.get("seed_table"):
            tbl = lease["seed_table"]
            tpath = os.path.join(wd, tbl)
            if not os.path.exists(tpath):
                try:
                    fetch(f"{a.server}/dl/{tbl}", tpath)
                    print(f"[*] downloaded seed table {tbl}")
                except Exception as e:
                    print(f"[!] seed table fetch failed: {e} — reporting failure")
                    try:
                        api(a.server, "/report", {"chunk_id": cid, "token": token,
                               "failed": True, "error": f"seed_table fetch: {e}"})
                    except Exception:
                        pass
                    time.sleep(15); continue
            plan["seed_table"] = tbl
        if lease.get("gen"):
            plan["gen"] = lease["gen"]
        plan_path = os.path.join(wd, f"plan_{cid}.json")
        rd = os.path.join(wd, f"rd_{cid}")
        os.makedirs(rd, exist_ok=True)          # engine FATALs without it
        with open(plan_path, "w") as f:
            json.dump(plan, f)
        t0 = time.time()
        print(f"[>] {cid} {lease['lane']} {lease['reducer']}/{lease['relation']} "
              f"[{lease['seed_start']}..{lease['seed_end']})")
        env = dict(os.environ, GRIND27_S2_CONTROL_OK="1")  # S2 'exact' gate — control validated (check_s2 PASS), same as local sweep
        try:
            r = subprocess.run([exe, "--data", "engine.dat", "--plan", plan_path,
                                "--threads", str(a.threads), "--run-dir", rd],
                               cwd=wd, timeout=7200, env=env)
        except subprocess.TimeoutExpired:
            print(f"[!] {cid} timed out")
            r = None
        elapsed = time.time() - t0

        # engine must actually produce results — never report a fake "done"
        # NOTE: engine's live file is STATUS.json.tmp; STATUS.json can stay
        # frozen because rename() fails on Windows when dest exists. Prefer .tmp.
        st_path = os.path.join(rd, "STATUS.json.tmp")
        if not os.path.exists(st_path):
            st_path = os.path.join(rd, "STATUS.json")
        engine_ok = (r is not None and getattr(r, "returncode", 1) == 0
                     and os.path.exists(st_path))
        if not engine_ok:
            err = ""
            if r is not None:
                err = ((r.stdout or "") + (r.stderr or ""))[-300:]
            print(f"[!] {cid} engine failed rc={getattr(r,'returncode','?')} — reporting failure, chunk requeues")
            try:
                api(a.server, "/report", {"chunk_id": cid, "token": token,
                       "failed": True, "error": err or "timeout/no STATUS.json"})
            except Exception as e:
                print(f"[!] failure report failed: {e}")
            shutil.rmtree(rd, ignore_errors=True)
            try: os.remove(plan_path)
            except OSError: pass
            time.sleep(15)                      # backoff — don't hot-loop a refused lane
            continue

        best = 0.0; best_word = None; n_cand = 0; flagged = []; seeds_done = 0; cands = []
        if os.path.exists(st_path):
            try:
                stj = jload_lenient(st_path)
                for w in stj.get("workers", []):
                    seeds_done += int(w.get("seeds_done", 0))
                    if (w.get("best_pmax") or 0) > best:
                        best, best_word = w["best_pmax"], w.get("best_word")
                    flagged += w.get("flagged_survivors") or []
            except Exception:
                pass
        cand_path = os.path.join(rd, "candidates.jsonl")
        if os.path.exists(cand_path):
            try:
                with open(cand_path, encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line: continue
                        row = json.loads(line); n_cand += 1; cands.append(row)
                        if (row.get("pmax") or 0) > best:
                            best, best_word = row["pmax"], row.get("seed")
            except Exception:
                pass
        hc = os.path.join(rd, "HIT-CANDIDATE.json")
        if os.path.exists(hc):
            try: flagged.append(json.load(open(hc)))
            except Exception: pass

        if seeds_done <= 0:
            # engine exited 0 but reported no seeds — capture STATUS head for diagnosis
            diag = "no STATUS.json"
            for cand_path in (st_path, st_path + ".tmp"):
                if os.path.exists(cand_path):
                    try:
                        raw = open(cand_path, encoding="utf-8", errors="replace").read()
                        diag = f"{os.path.basename(cand_path)}: " + raw[:400].replace("\n", " ")
                    except Exception as e:
                        diag = f"read fail {e}"
                    break
            print(f"[!] {cid} engine produced no progress — reporting failure\n    {diag[:300]}")
            try:
                api(a.server, "/report", {"chunk_id": cid, "token": token,
                       "failed": True, "error": "no progress: " + diag[:300]})
            except Exception:
                pass
            shutil.rmtree(rd, ignore_errors=True)
            try: os.remove(plan_path)
            except OSError: pass
            time.sleep(15)
            continue

        rep = {"chunk_id": cid, "token": token, "worker": a.name,
               "email": a.email or None, "specs": sp,
               "best_pmax": best, "best_word": best_word, "n_candidates": n_cand,
               "flagged": flagged, "candidates": cands, "elapsed_s": round(elapsed, 1),
               "seeds_done": seeds_done}
        try:
            api(a.server, "/report", rep)
            print(f"[<] {cid} done best_pmax={best:.3f} cand={n_cand} "
                  f"flagged={len(flagged)} {elapsed:.0f}s")
        except Exception as e:
            print(f"[!] report failed for {cid}: {e} — chunk will requeue on lease expiry")
        done += 1
        shutil.rmtree(rd, ignore_errors=True)
        try: os.remove(plan_path)
        except OSError: pass

if __name__ == "__main__":
    main()
