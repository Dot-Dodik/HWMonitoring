use super::{TotpSecret, BASE32_NOPAD};
use ring::{
    aead::{Aad, LessSafeKey, Nonce, UnboundKey, AES_256_GCM},
    digest::{digest, SHA256},
    error::Unspecified,
    rand::{SecureRandom, SystemRandom},
};
use zeroize::Zeroizing;

const NONCE_LEN: usize = 12;
const SECRET_LEN: usize = 20;
const SEALED_LEN: usize = NONCE_LEN + SECRET_LEN + 16;
const RECOVERY_BYTES: usize = 16;
const RECOVERY_CHARS: usize = 26;

/// This key is dedicated to TOTP and is separate from the OIDC attempt key.
pub struct TotpStorageKey(LessSafeKey);

fn binding(provider: &str, subject: &str, generation: &[u8; 32]) -> Result<Vec<u8>, Unspecified> {
    if !matches!(provider, "local" | "ldap" | "google")
        || !(1..=255).contains(&subject.len())
        || !subject.bytes().all(|byte| byte.is_ascii_graphic())
        || (provider == "local" && subject != "hwadmin")
    {
        return Err(Unspecified);
    }
    let mut aad = b"HWMonitoring/TOTP/v1\0".to_vec();
    aad.extend_from_slice(provider.as_bytes());
    aad.push(0);
    aad.extend_from_slice(subject.as_bytes());
    aad.push(0);
    aad.extend_from_slice(generation);
    Ok(aad)
}

impl TotpStorageKey {
    pub fn new(key: &[u8; 32]) -> Result<Self, Unspecified> {
        Ok(Self(LessSafeKey::new(UnboundKey::new(&AES_256_GCM, key)?)))
    }

    pub fn seal(
        &self,
        provider: &str,
        subject: &str,
        generation: &[u8; 32],
        secret: &TotpSecret,
    ) -> Result<[u8; SEALED_LEN], Unspecified> {
        let aad = binding(provider, subject, generation)?;
        let mut nonce = [0; NONCE_LEN];
        SystemRandom::new().fill(&mut nonce)?;
        let mut ciphertext = Zeroizing::new(*secret.0);
        let tag = self.0.seal_in_place_separate_tag(
            Nonce::assume_unique_for_key(nonce),
            Aad::from(aad),
            ciphertext.as_mut(),
        )?;
        let mut sealed = [0; SEALED_LEN];
        sealed[..NONCE_LEN].copy_from_slice(&nonce);
        sealed[NONCE_LEN..NONCE_LEN + SECRET_LEN].copy_from_slice(ciphertext.as_ref());
        sealed[NONCE_LEN + SECRET_LEN..].copy_from_slice(tag.as_ref());
        Ok(sealed)
    }

    pub fn open(
        &self,
        provider: &str,
        subject: &str,
        generation: &[u8; 32],
        sealed: &[u8],
    ) -> Result<TotpSecret, Unspecified> {
        if sealed.len() != SEALED_LEN {
            return Err(Unspecified);
        }
        let aad = binding(provider, subject, generation)?;
        let (nonce, ciphertext) = sealed.split_at(NONCE_LEN);
        let mut material = Zeroizing::new(ciphertext.to_vec());
        let clear = self.0.open_in_place(
            Nonce::try_assume_unique_for_key(nonce)?,
            Aad::from(aad),
            material.as_mut(),
        )?;
        let mut secret = Zeroizing::new([0; SECRET_LEN]);
        secret.copy_from_slice(clear);
        Ok(TotpSecret(secret))
    }
}

pub fn new_recovery_code() -> Result<Zeroizing<String>, Unspecified> {
    let mut code = Zeroizing::new([0_u8; RECOVERY_BYTES]);
    SystemRandom::new().fill(code.as_mut())?;
    Ok(Zeroizing::new(BASE32_NOPAD.encode(code.as_ref())))
}

/// Store only this digest. Digests are scoped to the enrollment by the database.
pub fn recovery_digest(code: &str) -> Result<[u8; 32], Unspecified> {
    if code.len() != RECOVERY_CHARS {
        return Err(Unspecified);
    }
    let canonical = Zeroizing::new(code.to_ascii_uppercase());
    let raw = Zeroizing::new(
        BASE32_NOPAD
            .decode(canonical.as_bytes())
            .map_err(|_| Unspecified)?,
    );
    digest(&SHA256, raw.as_ref())
        .as_ref()
        .try_into()
        .map_err(|_| Unspecified)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sealed_factor_requires_the_same_provider_subject_generation_and_key() {
        let key = TotpStorageKey::new(&[3; 32]).unwrap();
        let wrong_key = TotpStorageKey::new(&[4; 32]).unwrap();
        let generation = [5; 32];
        let secret = TotpSecret(Zeroizing::new(*b"12345678901234567890"));
        let sealed = key.seal("ldap", "fixture", &generation, &secret).unwrap();
        let same = key.open("ldap", "fixture", &generation, &sealed).unwrap();
        assert_eq!(same.verify("287082", 59, None), Some(1));
        assert_ne!(
            key.seal("ldap", "fixture", &generation, &secret).unwrap(),
            sealed
        );
        assert!(key.open("google", "fixture", &generation, &sealed).is_err());
        assert!(key.open("ldap", "Fixture", &generation, &sealed).is_err());
        assert!(key.open("ldap", "fixture", &[6; 32], &sealed).is_err());
        assert!(wrong_key
            .open("ldap", "fixture", &generation, &sealed)
            .is_err());
        let mut tampered = sealed;
        tampered[NONCE_LEN] ^= 1;
        assert!(key.open("ldap", "fixture", &generation, &tampered).is_err());
        assert!(key.seal("local", "fixture", &generation, &secret).is_err());
    }

    #[test]
    fn recovery_codes_use_random_base32_and_a_stable_digest() {
        let code = new_recovery_code().unwrap();
        let other = new_recovery_code().unwrap();
        assert_eq!(code.len(), RECOVERY_CHARS);
        assert_ne!(
            recovery_digest(&code).unwrap(),
            recovery_digest(&other).unwrap()
        );
        assert_eq!(
            recovery_digest(&code).unwrap(),
            recovery_digest(&code.to_ascii_lowercase()).unwrap()
        );
        assert!(recovery_digest("invalid!").is_err());
    }
}
