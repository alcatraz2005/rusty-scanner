#!/usr/bin/env python3
# unify_addresses.py
# Uso: python3 unify_addresses.py /ruta/a/carpeta /ruta/a/salida.txt
import sys, os, gzip, re

def open_any(path):
    if path.endswith('.gz'):
        return gzip.open(path, 'rt', errors='ignore')
    return open(path, 'r', errors='ignore')

def extract_address(line):
    # Toma la primera columna (tab o espacio) y limpia
    line = line.strip()
    if not line or line.startswith('#'):
        return None
    parts = re.split(r'\s+', line)
    addr = parts[0].strip()
    # Filtro básico de dirección BTC/LTC (empieza por 1,3,bc1,L,M,ltc1)
    if re.match(r'^(1|3|bc1|L|M|ltc1)', addr):
        return addr
    return None

def main():
    src_dir, out_path = sys.argv[1], sys.argv[2]
    seen = set()
    files = []
    for root, _, fnames in os.walk(src_dir):
        for f in fnames:
            files.append(os.path.join(root, f))
    for path in files:
        try:
            with open_any(path) as fh:
                for line in fh:
                    addr = extract_address(line)
                    if addr:
                        seen.add(addr)
        except Exception as e:
            print(f"[skip] {path}: {e}", file=sys.stderr)
    with open(out_path, 'w') as out:
        for addr in sorted(seen):
            out.write(addr + '\n')
    print(f"[ok] {len(seen)} direcciones únicas -> {out_path}")

if __name__ == '__main__':
    main()
