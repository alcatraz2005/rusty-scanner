#!/usr/bin/env python3
"""
milk_sad_orchestrator.py

Orquesta vuke en pasadas secuenciales de 10M semillas para barrer
el espacio completo de Milk Sad (2^32 = 4,294,967,296 semillas).

- Crea /drive0/process/pass_XXXX.log (log de cada pasada)
- Crea /drive0/resultados/result_XXXX.log (hits, aunque estén vacíos)
- Reanuda desde la última pasada completada (checkpoint atómico)
- Hasta 3 reintentos por pasada si falla
- Verifica que la pasada terminó ("Done inputs" en el log)
- Detecta hits al instante y los reporta en el log maestro
"""

import os
import sys
import json
import time
import signal
import subprocess
import datetime

# ==================== CONFIG ====================
VUKE_BIN        = "/drive0/vuker"
DICT_FILE       = "/drive0/BTC/btc.txt"
PROCESS_DIR     = "/drive0/process"
RESULTS_DIR     = "/drive0/resultados"
CHECKPOINT_FILE = "/drive0/milk_sad_checkpoint.json"
MASTER_LOG      = "/drive0/milk_sad_orchestrator.log"
LOCK_FILE       = "/drive0/milk_sad_orchestrator.lock"

BATCH_SIZE  = 10_000_000
SPACE_START = 0
SPACE_END   = 4_294_967_295   # 2^32 - 1

THREADS   = 26
NICE      = 10
MAX_PASS_DURATION = 7200      # 2 h máximo por pasada
MAX_RETRIES       = 3

STOP_REQUESTED = False


def log(msg, level="INFO"):
    ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] [{level}] {msg}"
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        with open(MASTER_LOG, "a") as f:
            f.write(line + "\n")
    except Exception:
        pass


def signal_handler(signum, frame):
    global STOP_REQUESTED
    log(f"Señal {signum}. Se detendrá tras la pasada actual.", "WARN")
    STOP_REQUESTED = True


def acquire_lock():
    if os.path.exists(LOCK_FILE):
        try:
            with open(LOCK_FILE) as f:
                pid = int(f.read().strip())
            if os.path.exists(f"/proc/{pid}"):
                log(f"Otra instancia corriendo (PID {pid}). Abortando.", "ERROR")
                sys.exit(3)
        except Exception:
            pass
    with open(LOCK_FILE, "w") as f:
        f.write(str(os.getpid()))


def release_lock():
    try:
        os.remove(LOCK_FILE)
    except Exception:
        pass


def warn_leftover_vuke():
    try:
        r = subprocess.run(["ps"], capture_output=True, text=True, timeout=5)
        for line in r.stdout.splitlines():
            if "vuker" in line and "grep" not in line:
                log(f"ADVERTENCIA: vuker ya corriendo: {line.strip()}", "WARN")
    except Exception:
        pass


def check_prereqs():
    errors = []
    if not os.path.isfile(VUKE_BIN):
        errors.append(f"Binario no encontrado: {VUKE_BIN}")
    elif not os.access(VUKE_BIN, os.X_OK):
        errors.append(f"Binario no ejecutable: {VUKE_BIN}")
    if not os.path.isfile(DICT_FILE):
        errors.append(f"Diccionario no encontrado: {DICT_FILE}")
    os.makedirs(PROCESS_DIR, exist_ok=True)
    os.makedirs(RESULTS_DIR, exist_ok=True)
    try:
        st = os.statvfs("/drive0")
        free_gb = (st.f_bavail * st.f_frsize) / (1024 ** 3)
        log(f"Espacio libre en /drive0: {free_gb:.2f} GB")
        if free_gb < 1.0:
            errors.append(f"Poco espacio: {free_gb:.2f} GB")
    except Exception as e:
        log(f"No se pudo verificar espacio: {e}", "WARN")
    return errors


def load_checkpoint():
    if os.path.isfile(CHECKPOINT_FILE):
        try:
            with open(CHECKPOINT_FILE) as f:
                data = json.load(f)
            log(f"Checkpoint: last_completed_pass={data.get('last_completed_pass')}")
            return data
        except Exception as e:
            log(f"Checkpoint corrupto, ignorando: {e}", "WARN")
    return {"last_completed_pass": -1, "history": []}


def save_checkpoint(data):
    tmp = CHECKPOINT_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, CHECKPOINT_FILE)


def pass_range(pass_num):
    start = SPACE_START + pass_num * BATCH_SIZE
    end = min(start + BATCH_SIZE - 1, SPACE_END)
    return start, end


def verify_pass(log_path):
    if not os.path.isfile(log_path):
        return False, "log ausente"
    try:
        with open(log_path, "r", errors="ignore") as f:
            content = f.read().lower()
    except Exception as e:
        return False, f"no se pudo leer: {e}"
    markers = ["done inputs", "done scanning", "scan complete"]
    if not any(m in content for m in markers):
        return False, "sin marca de finalización ('Done inputs')"
    return True, "ok"


def run_pass(pass_num, start, end):
    log_path    = os.path.join(PROCESS_DIR, f"pass_{pass_num:04d}.log")
    result_path = os.path.join(RESULTS_DIR, f"result_{pass_num:04d}.log")

    if os.path.exists(result_path):
        os.remove(result_path)

    cmd = [
        "env", f"RAYON_NUM_THREADS={THREADS}",
        "nice", "-n", str(NICE),
        VUKE_BIN, "scan",
        "--transform=milksad",
        "--targets", DICT_FILE,
        "-o", result_path,
        "range",
        "--start", str(start),
        "--end", str(end),
    ]

    log(f"Pass {pass_num:04d}: [{start} .. {end}] ({end - start + 1:,} semillas)")
    t0 = time.time()

    with open(log_path, "w") as logf:
        proc = subprocess.Popen(
            cmd,
            stdout=logf,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            exit_code = proc.wait(timeout=MAX_PASS_DURATION)
        except subprocess.TimeoutExpired:
            log(f"Pass {pass_num:04d}: TIMEOUT. Matando {proc.pid}", "ERROR")
            try:
                proc.terminate()
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=10)
                except Exception:
                    pass
            except Exception:
                pass
            return False, "timeout"

    duration = time.time() - t0
    log(f"Pass {pass_num:04d}: exit={exit_code}, {duration:.1f}s")

    if exit_code != 0:
        return False, f"exit_code={exit_code}"

    ok, reason = verify_pass(log_path)
    if not ok:
        return False, reason

    if not os.path.exists(result_path):
        open(result_path, "w").close()

    # Alerta inmediata si hay hits
    if os.path.getsize(result_path) > 0:
        try:
            with open(result_path) as f:
                n = sum(1 for _ in f)
            log(f"*** ¡HITS! pass {pass_num:04d}: {n} línea(s) en {result_path} ***", "ALERT")
        except Exception:
            log(f"*** ¡HITS! pass {pass_num:04d} en {result_path} ***", "ALERT")

    return True, f"{duration:.1f}s"


def main():
    signal.signal(signal.SIGTERM, signal_handler)
    signal.signal(signal.SIGINT, signal_handler)

    acquire_lock()
    try:
        log("=" * 70)
        log("Milk Sad Orchestrator arrancado")
        log(f"Espacio: {SPACE_START} .. {SPACE_END} ({SPACE_END - SPACE_START + 1:,} semillas)")
        log(f"Batch: {BATCH_SIZE:,} | Threads: {THREADS} | Nice: {NICE}")

        warn_leftover_vuke()
        errors = check_prereqs()
        if errors:
            for e in errors:
                log(f"ERROR: {e}", "ERROR")
            sys.exit(1)

        total_passes = (SPACE_END - SPACE_START + 1 + BATCH_SIZE - 1) // BATCH_SIZE
        log(f"Total de pasadas: {total_passes}")

        ckpt = load_checkpoint()
        start_pass = ckpt.get("last_completed_pass", -1) + 1
        if start_pass >= total_passes:
            log("Ya completadas todas las pasadas.")
            return

        log(f"Reanudando desde la pasada {start_pass}")
        durations = []

        for pass_num in range(start_pass, total_passes):
            if STOP_REQUESTED:
                log("STOP solicitado. Checkpoint guardado.", "WARN")
                save_checkpoint(ckpt)
                return

            start, end = pass_range(pass_num)

            success = False
            last_err = None
            for attempt in range(1, MAX_RETRIES + 1):
                if attempt > 1:
                    log(f"Pass {pass_num:04d}: reintento {attempt}/{MAX_RETRIES}", "WARN")
                    time.sleep(5)
                ok, msg = run_pass(pass_num, start, end)
                if ok:
                    success = True
                    last_err = None
                    break
                last_err = msg
                log(f"Pass {pass_num:04d}: intento {attempt} falló → {msg}", "ERROR")

            if not success:
                log(f"Pass {pass_num:04d}: ABORTANDO tras {MAX_RETRIES}. Último: {last_err}", "ERROR")
                save_checkpoint(ckpt)
                sys.exit(2)

            ckpt["last_completed_pass"] = pass_num
            ckpt.setdefault("history", []).append({
                "pass": pass_num,
                "start": start,
                "end": end,
                "completed_at": datetime.datetime.now().isoformat(),
            })
            save_checkpoint(ckpt)

            try:
                durations.append(float(last_err.split("s")[0]))
            except Exception:
                pass
            if len(durations) >= 3:
                avg = sum(durations[-10:]) / len(durations[-10:])
                remaining = (total_passes - pass_num - 1) * avg
                log(f"ETA: {remaining/3600:.1f}h restantes (avg {avg:.1f}s/pass)")

            pct = (pass_num + 1) / total_passes * 100
            log(f"Progreso: {pass_num + 1}/{total_passes} ({pct:.3f}%)")

        log("=" * 70)
        log("COMPLETADO. Todas las pasadas terminaron.")
        log("=" * 70)

    finally:
        release_lock()


if __name__ == "__main__":
    main()
