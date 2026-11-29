//! Loads the signing key from a LOCAL file the user configures (Solana CLI JSON: [64 bytes]).
//! The file must live outside the repository; it is never committed (.gitignore covers keypair patterns).
use ed25519_dalek::SigningKey;
use std::path::Path;

pub struct Keypair {
    pub signing: SigningKey,
}

impl Keypair {
    pub fn pubkey_bytes(&self) -> [u8; 32] {
        self.signing.verifying_key().to_bytes()
    }
    pub fn pubkey_b58(&self) -> String {
        bs58::encode(self.pubkey_bytes()).into_string()
    }
}

pub fn load(path: &Path, repo_root: Option<&Path>) -> Result<Keypair, String> {
    let canon = path.canonicalize().map_err(|e| format!("keypair file not readable: {e}"))?;
    if let Some(root) = repo_root {
        if let Ok(r) = root.canonicalize() {
            if canon.starts_with(&r) {
                return Err("refusing: keypair file is inside the repository folder; move it outside".into());
            }
        }
    }
    let text = std::fs::read_to_string(&canon).map_err(|e| format!("read keypair: {e}"))?;
    let bytes: Vec<u8> = serde_json::from_str(&text).map_err(|_| "keypair must be a JSON array of 64 numbers".to_string())?;
    if bytes.len() != 64 {
        return Err(format!("keypair must have 64 bytes, got {}", bytes.len()));
    }
    let mut secret = [0u8; 32];
    secret.copy_from_slice(&bytes[..32]);
    let signing = SigningKey::from_bytes(&secret);
    if signing.verifying_key().to_bytes()[..] != bytes[32..] {
        return Err("keypair public half does not match secret".into());
    }
    Ok(Keypair { signing })
}
