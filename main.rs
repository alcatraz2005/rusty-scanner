// src/main.rs - randstorm-scanner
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
    #[arg(long)] start_ts: i64,
    #[arg(long, default_value = "medium")] mode: String,
    #[arg(long)] window_hours: Option<i64>,
    #[arg(long)] dict: String,
    #[arg(long, default_value = "randstorm_ckpt.json")] checkpoint: String,
    #[arg(long, default_value = "randstorm_hits.txt")] results: String,
    #[arg(long, default_value_t = 0)] step: u64,
    #[arg(long, default_value_t = 0xDEADBEEF)] perm_seed: u64,
}

#[derive(Serialize, Deserialize)]
struct Checkpoint {
    index: u64,
    start_ts: i64,
    window_ms: i64,
    step: u64,
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args = Args::parse();
    let window_hours = args.window_hours.unwrap_or_else(|| match args.mode.as_str() {
        "fast" => 24, "medium" => 72, "full" => 168, _ => 72,
    });
    let window_ms = window_hours * 3600 * 1000;
    let range = window_ms as u64;

    let mut ckpt: Checkpoint = if Path::new(&args.checkpoint).exists() {
        serde_json::from_str(&fs::read_to_string(&args.checkpoint)?)?
    } else {
        let step = if args.step == 0 { choose_step(range, args.perm_seed) } else { args.step };
        let c = Checkpoint { index: 0, start_ts: args.start_ts, window_ms, step };
        fs::write(&args.checkpoint, serde_json::to_string(&c)?)?;
        c
    };

    let dict = load_dict(&args.dict)?;
    let secp = Secp256k1::new();
    let mut hits = File::create(&args.results)?;

    (ckpt.index..range).into_par_iter().for_each(|i| {
        let off = (i.wrapping_mul(ckpt.step)) % range;
        let ts = ckpt.start_ts - off as i64;

        if let Some(privkey) = randstorm_private_key(ts as u64) {
            if let Ok(sk) = SecretKey::from_slice(&privkey) {
                let pk = PublicKey::from_secret_key(&secp, &sk);
                let addr_c = p2pkh_address(&pk.serialize());
                let addr_u = p2pkh_address(&pk.serialize_uncompressed());

                if dict.contains(&addr_c) || dict.contains(&addr_u) {
                    let line = format!("ts={} privkey={} addr_c={} addr_u={}\n",
                        ts, hex::encode(&privkey), addr_c, addr_u);
                    let _ = writeln!(hits, "{}", line);
                }
            }
        }
    });

    Ok(())
}

// --- Implementación Randstorm ---
struct Mwc1616 { state0: u32, state1: u32 }
impl Mwc1616 {
    fn new(seed: u32) -> Self {
        Self { state0: seed, state1: seed.wrapping_mul(0x9E3779B9).wrapping_add(0x85EBCA6B) }
    }
    fn next_f64(&mut self) -> f64 {
        self.state0 = 36969u32.wrapping_mul(self.state0 & 0xFFFF).wrapping_add(self.state0 >> 16);
        self.state1 = 18000u32.wrapping_mul(self.state1 & 0xFFFF).wrapping_add(self.state1 >> 16);
        let mwc = (self.state0 << 16).wrapping_add(self.state1 & 0xFFFF);
        (mwc as f64) / 4294967296.0
    }
}

fn randstorm_private_key(ts_ms: u64) -> Option<[u8; 32]> {
    let mut prng = Mwc1616::new(ts_ms as u32);
    let mut pool = [0u8; 256];
    let mut pptr = 0;
    while pptr < 256 {
        let t = (65536.0 * prng.next_f64()).floor() as u32;
        pool[pptr] = (t >> 8) as u8;
        pool[pptr + 1] = (t & 0xFF) as u8;
        pptr += 2;
    }
    let ts_bytes = (ts_ms as u32).to_le_bytes();
    for i in 0..4 { pool[i] ^= ts_bytes[i]; }
    let mut privkey = [0u8; 32];
    rc4(&pool, &mut privkey);
    SecretKey::from_slice(&privkey).ok()?;
    Some(privkey)
}

fn rc4(key: &[u8], out: &mut [u8]) {
    let mut s = [0u8; 256];
    for i in 0..256 { s[i] = i as u8; }
    let mut j: u8 = 0;
    for i in 0..256 {
        j = j.wrapping_add(s[i]).wrapping_add(key[i % key.len()]);
        s.swap(i, j as usize);
    }
    let (mut i, mut j) = (0u8, 0u8);
    for byte in out.iter_mut() {
        i = i.wrapping_add(1);
        j = j.wrapping_add(s[i as usize]);
        s.swap(i as usize, j as usize);
        *byte = s[s[i as usize].wrapping_add(s[j as usize]) as usize];
    }
}

fn p2pkh_address(pubkey: &[u8]) -> String {
    let sha = Sha256::digest(pubkey);
    let rip = ripemd::Ripemd160::digest(&sha);
    let mut payload = vec![0x00];
    payload.extend_from_slice(&rip);
    bs58::encode(payload).with_check().into_string()
}

fn gcd(mut a: u64, mut b: u64) -> u64 {
    while b != 0 { let t = b; b = a % b; a = t; } a
}
fn choose_step(range: u64, seed: u64) -> u64 {
    let mut x = seed.wrapping_mul(0x9E3779B97F4A7C15).wrapping_add(0xBF58476D1CE4E5B9);
    loop {
        x = x.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
        let step = (x >> 1) | 1;
        if gcd(step, range) == 1 { return step; }
    }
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