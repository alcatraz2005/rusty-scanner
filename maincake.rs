// src/main.rs - cake-scanner
use clap::Parser;
use rayon::prelude::*;
use secp256k1::{PublicKey, Secp256k1, SecretKey};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::fs::{self, File};
use std::io::{BufRead, BufReader, Write};
use std::path::Path;

#[derive(Parser)]
struct Args {
    #[arg(long)] dict: String,
    #[arg(long, default_value = "cake_ckpt.json")] checkpoint: String,
    #[arg(long, default_value = "cake_hits.txt")] results: String,
    #[arg(long, default_value_t = 0)] start: u64,
    #[arg(long, default_value_t = 1048575)] end: u64,
}

#[derive(Serialize, Deserialize)]
struct Checkpoint { index: u64 }

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args = Args::parse();
    let dict = load_dict(&args.dict)?;
    let secp = Secp256k1::new();

    let ckpt: Checkpoint = if Path::new(&args.checkpoint).exists() {
        serde_json::from_str(&fs::read_to_string(&args.checkpoint)?)?
    } else {
        let c = Checkpoint { index: args.start };
        fs::write(&args.checkpoint, serde_json::to_string(&c)?)?;
        c
    };

    let mut hits = File::create(&args.results)?;

    (ckpt.index..=args.end).into_par_iter().for_each(|i| {
        // 1. Simular PRNG de Dart con estado i (32 bits)
        //    -> Generar 16 bytes de entropía (para 12 palabras Electrum)
        let entropy = dart_prng_to_entropy(i as u32);
        // 2. Codificar como semilla Electrum (12 palabras, prefijo "segwit")
        if let Some(seed) = entropy_to_electrum_seed(&entropy) {
            // 3. Derivar clave privada maestra (PBKDF2 con salt "electrum")
            let master_key = electrum_seed_to_master_key(&seed);
            // 4. Derivar clave privada para m/0'/0/0
            if let Some(privkey) = derive_electrum_key(&master_key, 0, 0, 0) {
                // 5. Generar dirección P2PKH
                if let Ok(sk) = SecretKey::from_slice(&privkey) {
                    let pk = PublicKey::from_secret_key(&secp, &sk);
                    let addr = p2pkh_address(&pk.serialize());
                    if dict.contains(&addr) {
                        let line = format!("idx={} seed={} addr={}\n", i, seed, addr);
                        // Nota: escritura concurrente; usar Mutex o canal en producción
                        let _ = writeln!(hits, "{}", line);
                    }
                }
            }
        }
        // Checkpoint periódico (fuera del par_iter en producción)
    });

    Ok(())
}

// --- Placeholders que debes implementar ---
fn dart_prng_to_entropy(state: u32) -> [u8; 16] {
    // Implementar el PRNG interno de Dart (Random()) para generar 16 bytes.
    // Ver: https://git.distrust.co/milksad/website-public/src/commit/.../2024-05-19-research-update-9.md
    // El estado de 32 bits se "crank"a y se usa nextInt(256) para llenar los bytes.
    todo!("Implementar PRNG de Dart")
}

fn entropy_to_electrum_seed(entropy: &[u8; 16]) -> Option<String> {
    // Implementar codificación Electrum: 12 palabras, prefijo "segwit", checksum.
    // La lista de palabras es la de Electrum (diferente a BIP39).
    todo!("Implementar codificación Electrum")
}

fn electrum_seed_to_master_key(seed: &str) -> [u8; 64] {
    // PBKDF2-HMAC-SHA512(seed, salt="electrum", iterations=2048)
    todo!("Implementar PBKDF2 Electrum")
}

fn derive_electrum_key(master: &[u8; 64], account: u32, change: u32, index: u32) -> Option<[u8; 32]> {
    // Electrum deriva secuencialmente: m/0'/0/0.
    // Implementar BIP32 con la particularidad de Electrum (hardened en el primer nivel).
    todo!("Implementar derivación Electrum")
}

fn p2pkh_address(pubkey: &[u8]) -> String {
    let sha = Sha256::digest(pubkey);
    let rip = ripemd::Ripemd160::digest(&sha);
    let mut payload = vec![0x00];
    payload.extend_from_slice(&rip);
    bs58::encode(payload).with_check().into_string()
}

fn load_dict(path: &str) -> Result<std::collections::HashSet<String>, Box<dyn std::error::Error>> {
    let f = File::open(path)?;
    let reader = BufReader::new(f);
    let mut set = std::collections::HashSet::new();
    for line in reader.lines() {
        let l = line?;
        let addr = l.split('\t').next().unwrap_or("").trim();
        if !addr.is_empty() { set.insert(addr.to_string()); }
    }
    Ok(set)
}