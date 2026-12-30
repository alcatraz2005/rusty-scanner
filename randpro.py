#!/usr/bin/env python3
# randpro.py - Randstorm target filter (completo, reanudable, sin tope)
# Input: blockchair_bitcoin_addresses_and_balance_LATEST.txt.gz
# Outputs: filtered candidates, targets 2013, groups by day

import sys, os, gzip, json, time, datetime, urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading

INPUT_GZ        = "/drive0/BTC/blockchair_bitcoin_addresses_and_balance_LATEST.txt.gz"
OUT_TARGETS     = "/drive0/randstorm_targets_2013.txt"
OUT_GROUPS      = "/drive0/randstorm_groups_2013.json"
OUT_ALL_FILTER  = "/drive0/randstorm_candidates_filtered.txt"
CACHE_FILE      = "/drive0/randstorm_cache.json"
PROGRESS_FILE   = "/drive0/randpro_progress.txt"

MIN_BALANCE_SAT = 10_000_000   # 0.1 BTC
TARGET_YEAR     = 2013
WINDOW_HOURS    = 72
API_ENDPOINTS   = ["https://blockstream.info/api", "https://mempool.space/api"]
API_DELAY       = 0.25
WORKERS         = 6
MAX_QUERIES     = None         # None = TODAS (sin cap). Poner int para limitar.
REPORT_EVERY    = 200

_cache_lock = threading.Lock()
_ep_lock    = threading.Lock()
_ep_idx     = 0

def log(m, l="INFO"):
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = "[{}] [{}] {}".format(ts, l, m)
    print(line, flush=True)

def is_legacy(a):
    if not a or a[0] != "1": return False
    n = len(a)
    return 26 <= n <= 35

def open_gz(p):
    return gzip.open(p, "rt", errors="ignore") if p.endswith(".gz") else open(p, "r", errors="ignore")

def next_ep():
    global _ep_idx
    with _ep_lock:
        i = _ep_idx
        _ep_idx = (_ep_idx + 1) % len(API_ENDPOINTS)
    return API_ENDPOINTS[i]

def query_one(addr):
    url = "{}/address/{}/txs".format(next_ep(), addr)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "randpro/1.0"})
        with urllib.request.urlopen(req, timeout=20) as r:
            txs = json.loads(r.read().decode())
        if not txs:
            return None
        for tx in reversed(txs):
            bt = tx.get("status", {}).get("block_time")
            if bt:
                return int(bt)
        return None
    except Exception:
        return None

def load_cache():
    if os.path.isfile(CACHE_FILE):
        try:
            with open(CACHE_FILE) as f:
                return json.load(f)
        except Exception:
            pass
    return {}

def save_cache(c):
    t = CACHE_FILE + ".tmp"
    with open(t, "w") as f:
        json.dump(c, f)
    os.replace(t, CACHE_FILE)

def write_progress(done, total, rate, eta_s, cache_n):
    try:
        with open(PROGRESS_FILE, "w") as f:
            f.write("done={}\ntotal={}\nrate_per_s={:.2f}\neta_hours={:.2f}\ncache={}\n".format(
                done, total, rate, eta_s / 3600.0, cache_n))
    except Exception:
        pass

def main():
    lite = "--lite" in sys.argv
    max_q = MAX_QUERIES
    min_bal = MIN_BALANCE_SAT
    for i, a in enumerate(sys.argv):
        if a == "--max" and i + 1 < len(sys.argv):
            try: max_q = int(sys.argv[i + 1])
            except ValueError: pass
        if a == "--min-btc" and i + 1 < len(sys.argv):
            try: min_bal = int(float(sys.argv[i + 1]) * 1e8)
            except ValueError: pass

    log("Modo: {}".format("LITE" if lite else "FULL"))
    log("Input: {}".format(INPUT_GZ))
    log("Bal>={} BTC | Year={} | Win={}h | Workers={} | Delay={}s | Max={}".format(
        min_bal/1e8, TARGET_YEAR, WINDOW_HOURS, WORKERS, API_DELAY,
        "ALL" if max_q is None else max_q))

    # ── 1. Leer gz completo y filtrar
    cands = []
    total = 0; leg = 0; bal_pass = 0
    t0 = time.time()
    last_report = t0
    with open_gz(INPUT_GZ) as f:
        for line in f:
            total += 1
            now = time.time()
            if now - last_report >= 10:
                log("  read {} | cands {}".format(total, len(cands)))
                last_report = now
            line = line.strip()
            if not line: continue
            if line.startswith("address"): continue
            parts = line.split("\t") if "\t" in line else line.split()
            if len(parts) < 2: continue
            addr = parts[0].strip()
            if not is_legacy(addr): continue
            leg += 1
            try:
                bal = int(parts[1])
            except ValueError:
                try: bal = int(float(parts[1]) * 1e8)
                except ValueError: continue
            if bal < min_bal: continue
            bal_pass += 1
            cands.append((addr, bal))

    log("Total lines: {}".format(total))
    log("Legacy P2PKH: {}".format(leg))
    log("Balance >= {} BTC: {}".format(min_bal/1e8, bal_pass))
    log("Read time: {:.1f}s".format(time.time() - t0))

    cands.sort(key=lambda x: x[1], reverse=True)
    with open(OUT_ALL_FILTER, "w") as o:
        for a, _ in cands:
            o.write(a + "\n")
    log("Filtered -> {} ({} addrs)".format(OUT_ALL_FILTER, len(cands)))
    log("Top balance: {} sat".format(cands[0][1] if cands else 0))

    if lite:
        log("LITE done. No API queries.")
        return

    # ── 2. API queries (reanudable, sin cap por defecto)
    cache = load_cache()
    log("Cache: {} entries".format(len(cache)))

    to_q = [(a, b) for a, b in cands if a not in cache]
    if max_q is not None:
        to_q = to_q[:max_q]
    log("To query: {} (workers={} delay={}s)".format(len(to_q), WORKERS, API_DELAY))

    if not to_q:
        log("Nothing to query (all cached).")
    else:
        def work(item):
            a, _ = item
            ts = query_one(a)
            time.sleep(API_DELAY)
            return a, ts

        t1 = time.time()
        done = 0
        got = 0
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            futs = [ex.submit(work, it) for it in to_q]
            for fut in as_completed(futs):
                done += 1
                try:
                    a, ts = fut.result()
                    if ts:
                        with _cache_lock:
                            cache[a] = ts
                        got += 1
                except Exception:
                    pass
                if done % REPORT_EVERY == 0 or done == len(to_q):
                    el = time.time() - t1
                    rate = done / el if el > 0 else 0
                    eta_s = (len(to_q) - done) / rate if rate > 0 else 0
                    log("  {}/{} | {:.1f}/s | ETA {:.1f}h | cache {}".format(
                        done, len(to_q), rate, eta_s / 3600.0, len(cache)))
                    save_cache(cache)
                    write_progress(done, len(to_q), rate, eta_s, len(cache))

        save_cache(cache)
        log("Cache final: {} ({} new)".format(len(cache), got))

    # ── 3. Filtrar año 2013 y agrupar por día
    groups = defaultdict(list)
    for addr, bal in cands:
        ts = cache.get(addr)
        if ts is None:
            continue
        try:
            dt = datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc)
        except Exception:
            continue
        if dt.year != TARGET_YEAR:
            continue
        groups[dt.strftime("%Y-%m-%d")].append((addr, ts, bal))

    tot2013 = sum(len(v) for v in groups.values())
    log("Year {}: {} addrs in {} days".format(TARGET_YEAR, tot2013, len(groups)))

    all2013 = []
    for d in sorted(groups):
        for a, _, _ in groups[d]:
            all2013.append(a)
    with open(OUT_TARGETS, "w") as o:
        for a in all2013:
            o.write(a + "\n")
    log("Targets -> {} ({} addrs)".format(OUT_TARGETS, len(all2013)))

    gj = {}
    for d, lst in sorted(groups.items()):
        ts_l = [t for _, t, _ in lst]
        mn, mx = min(ts_l), max(ts_l)
        gj[d] = {
            "count": len(lst),
            "window_start_ms": (mn - WINDOW_HOURS * 3600) * 1000,
            "window_end_ms": mx * 1000,
            "window_hours": WINDOW_HOURS,
            "first_tx_min": datetime.datetime.fromtimestamp(mn, tz=datetime.timezone.utc).isoformat(),
            "first_tx_max": datetime.datetime.fromtimestamp(mx, tz=datetime.timezone.utc).isoformat(),
            "addresses": [a for a, _, _ in lst],
        }
    with open(OUT_GROUPS, "w") as f:
        json.dump(gj, f, indent=2)
    log("Groups -> {} ({} days)".format(OUT_GROUPS, len(gj)))

    log("=" * 60)
    log("TOP 10 DAYS (by address count):")
    top = sorted(gj.items(), key=lambda x: -x[1]["count"])[:10]
    for d, g in top:
        log("  {}: {} addrs | {}h | ms={}..{}".format(
            d, g["count"], g["window_hours"],
            g["window_start_ms"], g["window_end_ms"]))
    log("=" * 60)

if __name__ == "__main__":
    main()
