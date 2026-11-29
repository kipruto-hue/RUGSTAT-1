//! Signs a serialized (legacy or v0) Solana transaction returned by PumpPortal's Local API.
use ed25519_dalek::{Signer, SigningKey};

/// Decode a compact-u16 ("shortvec"); returns (value, bytes consumed).
pub fn shortvec(b: &[u8]) -> Result<(usize, usize), String> {
    let mut val = 0usize;
    for i in 0..3 {
        let byte = *b.get(i).ok_or("truncated shortvec")?;
        val |= ((byte & 0x7f) as usize) << (7 * i);
        if byte & 0x80 == 0 {
            return Ok((val, i + 1));
        }
    }
    Err("bad shortvec".into())
}

/// Returns the fee payer (first static account key) of a serialized message.
pub fn fee_payer(message: &[u8]) -> Result<[u8; 32], String> {
    let mut i = 0;
    if message.first().ok_or("empty message")? & 0x80 != 0 {
        i += 1; // versioned prefix
    }
    i += 3; // header
    let (n, used) = shortvec(&message[i..])?;
    i += used;
    if n == 0 || message.len() < i + 32 {
        return Err("no account keys".into());
    }
    let mut k = [0u8; 32];
    k.copy_from_slice(&message[i..i + 32]);
    Ok(k)
}

/// Sign `tx` with `key` (must be the fee payer) and return the signed bytes.
pub fn sign(tx: &[u8], key: &SigningKey) -> Result<Vec<u8>, String> {
    let (nsig, used) = shortvec(tx)?;
    if nsig == 0 {
        return Err("transaction expects no signatures".into());
    }
    let msg_start = used + nsig * 64;
    if tx.len() <= msg_start {
        return Err("truncated transaction".into());
    }
    let message = &tx[msg_start..];
    let payer = fee_payer(message)?;
    if payer != key.verifying_key().to_bytes() {
        return Err("fee payer is not our wallet; refusing to sign".into());
    }
    let sig = key.sign(message).to_bytes();
    let mut out = tx.to_vec();
    out[used..used + 64].copy_from_slice(&sig);
    Ok(out)
}
