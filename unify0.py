#!/usr/bin/env python3
"""
unify_btc_dicts.py - Une todos los diccionarios de direcciones BTC en un solo archivo.
Uso: python3 unify_btc_dicts.py /drive0/BTC /drive0/BTC/BTC.txt
"""
import sys
import os
import gzip
import re
from pathlib import Path

# Regex para direcciones Bitcoin (legacy, P2SH, bech32, taproot)
BTC_ADDR_RE = re.compile(
    r'^(bc1[0-9a-zA-Z]{25,87}|[13][a-km-zA-HJ-NP-Z1-9]{25,34})$'
)

def is_valid_btc_address(addr: str) -> bool:
    return bool(BTC_ADDR_RE.match(addr))

def iter_lines(filepath: Path):
    """Itera líneas de un archivo, soportando .gz y texto plano."""
    if filepath.suffix == '.gz':
        with gzip.open(filepath, 'rt', encoding='utf-8', errors='ignore') as f:
            for line in f:
                yield line
    else:
        with open(filepath, 'rt', encoding='utf-8', errors='ignore') as f:
            for line in f:
                yield line

def main():
    if len(sys.argv) != 3:
        print(f"Uso: {sys.argv[0]} <directorio_entrada> <archivo_salida>")
        sys.exit(1)

    input_dir = Path(sys.argv[1])
    output_path = Path(sys.argv[2])
    seen = set()
    total = 0
    valid = 0

    with open(output_path, 'w', encoding='utf-8', newline='\n') as out:
        for filepath in sorted(input_dir.glob('*')):
            if not filepath.is_file():
                continue
            # Omitir el propio archivo de salida si está dentro del directorio
            if filepath.resolve() == output_path.resolve():
                continue
            print(f"Procesando: {filepath.name}", file=sys.stderr)
            for line in iter_lines(filepath):
                total += 1
                # La dirección suele ser la primera columna (TSV) o la línea completa
                parts = line.strip().split('\t')
                addr = parts[0].strip()
                if not addr or not is_valid_btc_address(addr):
                    continue
                if addr in seen:
                    continue
                seen.add(addr)
                out.write(addr + '\n')
                valid += 1

    print(f"Total líneas leídas: {total:,}", file=sys.stderr)
    print(f"Direcciones válidas únicas escritas: {valid:,}", file=sys.stderr)
    print(f"Archivo de salida: {output_path}", file=sys.stderr)

if __name__ == '__main__':
    main()