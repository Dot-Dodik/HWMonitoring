//! Non-networked primitives for the candidate interactive login flows.
//! This module does not create sessions or enable an authentication method.
use data_encoding::{BASE32_NOPAD, BASE64URL_NOPAD};
use ring::{
    digest::{digest, SHA256},
    hmac,
    rand::{SecureRandom, SystemRandom},
};
use subtle::ConstantTimeEq;
use zeroize::Zeroizing;

pub mod google;
pub mod totp;

pub struct OidcAttempt {
    state: String,
    nonce: String,
    verifier: Zeroizing<String>,
}

fn random_url_token(random: &SystemRandom) -> Result<String, ring::error::Unspecified> {
    let mut bytes = Zeroizing::new([0_u8; 32]);
    random.fill(bytes.as_mut())?;
    Ok(BASE64URL_NOPAD.encode(bytes.as_ref()))
}

fn s256(verifier: &str) -> String {
    BASE64URL_NOPAD.encode(digest(&SHA256, verifier.as_bytes()).as_ref())
}

impl OidcAttempt {
    pub fn new() -> Result<Self, ring::error::Unspecified> {
        let random = SystemRandom::new();
        Ok(Self {
            state: random_url_token(&random)?,
            nonce: random_url_token(&random)?,
            verifier: Zeroizing::new(random_url_token(&random)?),
        })
    }

    pub fn state(&self) -> &str {
        &self.state
    }

    pub fn nonce(&self) -> &str {
        &self.nonce
    }

    pub fn challenge(&self) -> String {
        s256(&self.verifier)
    }

    /// The verifier belongs in the server-side token exchange only.
    pub fn verifier(&self) -> &str {
        &self.verifier
    }
}

/// Encrypted callback material for a single browser-bound OIDC attempt.
pub struct OidcAttemptCipher(ring::aead::LessSafeKey);

pub struct OidcBinding {
    pub state_digest: [u8; 32],
    pub browser_digest: [u8; 32],
}

pub struct OidcSecrets {
    pub nonce: String,
    pub verifier: Zeroizing<String>,
}

pub fn new_opaque_secret() -> Result<Zeroizing<String>, ring::error::Unspecified> {
    Ok(Zeroizing::new(random_url_token(&SystemRandom::new())?))
}

const OPAQUE_LEN: usize = 43;
const PLAINTEXT_LEN: usize = OPAQUE_LEN * 2;
const SEALED_LEN: usize = 12 + PLAINTEXT_LEN + 16;

pub fn opaque_digest(token: &str) -> Result<[u8; 32], ring::error::Unspecified> {
    if token.len() != OPAQUE_LEN || BASE64URL_NOPAD.decode(token.as_bytes()).is_err() {
        return Err(ring::error::Unspecified);
    }
    Ok(digest(&SHA256, token.as_bytes())
        .as_ref()
        .try_into()
        .unwrap())
}

impl OidcBinding {
    pub fn new(state: &str, browser: &str) -> Result<Self, ring::error::Unspecified> {
        Ok(Self {
            state_digest: opaque_digest(state)?,
            browser_digest: opaque_digest(browser)?,
        })
    }

    pub fn new_browser_secret() -> Result<Zeroizing<String>, ring::error::Unspecified> {
        new_opaque_secret()
    }

    fn aad(&self) -> [u8; 64] {
        let mut data = [0; 64];
        data[..32].copy_from_slice(&self.state_digest);
        data[32..].copy_from_slice(&self.browser_digest);
        data
    }
}

impl OidcAttemptCipher {
    /// The deployment must supply a dedicated key, distinct from TOTP storage.
    pub fn new(key: &[u8; 32]) -> Result<Self, ring::error::Unspecified> {
        let key = ring::aead::UnboundKey::new(&ring::aead::AES_256_GCM, key)?;
        Ok(Self(ring::aead::LessSafeKey::new(key)))
    }

    pub fn seal(
        &self,
        attempt: &OidcAttempt,
        browser: &str,
    ) -> Result<(OidcBinding, Vec<u8>), ring::error::Unspecified> {
        use ring::aead::{Aad, Nonce};

        let binding = OidcBinding::new(&attempt.state, browser)?;
        let mut nonce = [0; 12];
        SystemRandom::new().fill(&mut nonce)?;
        let mut material = Zeroizing::new([0; PLAINTEXT_LEN]);
        material[..OPAQUE_LEN].copy_from_slice(attempt.verifier.as_bytes());
        material[OPAQUE_LEN..].copy_from_slice(attempt.nonce.as_bytes());
        let tag = self.0.seal_in_place_separate_tag(
            Nonce::assume_unique_for_key(nonce),
            Aad::from(binding.aad()),
            material.as_mut(),
        )?;
        let mut sealed = Vec::with_capacity(SEALED_LEN);
        sealed.extend_from_slice(&nonce);
        sealed.extend_from_slice(material.as_ref());
        sealed.extend_from_slice(tag.as_ref());
        Ok((binding, sealed))
    }

    /// Call only after the binding has been consumed atomically in the database.
    pub fn open(
        &self,
        binding: &OidcBinding,
        sealed: &[u8],
    ) -> Result<OidcSecrets, ring::error::Unspecified> {
        use ring::aead::{Aad, Nonce};

        if sealed.len() != SEALED_LEN {
            return Err(ring::error::Unspecified);
        }
        let (nonce, payload) = sealed.split_at(12);
        let mut material = Zeroizing::new(payload.to_vec());
        let clear = self.0.open_in_place(
            Nonce::try_assume_unique_for_key(nonce)?,
            Aad::from(binding.aad()),
            material.as_mut(),
        )?;
        let (verifier, nonce) = clear.split_at(OPAQUE_LEN);
        let verifier = Zeroizing::new(
            std::str::from_utf8(verifier)
                .map_err(|_| ring::error::Unspecified)?
                .to_owned(),
        );
        let nonce = std::str::from_utf8(nonce)
            .map_err(|_| ring::error::Unspecified)?
            .to_owned();
        Ok(OidcSecrets { nonce, verifier })
    }
}

const PERIOD: u64 = 30;
pub struct TotpSecret(Zeroizing<[u8; 20]>);

impl TotpSecret {
    pub fn generate() -> Result<Self, ring::error::Unspecified> {
        let mut bytes = Zeroizing::new([0_u8; 20]);
        SystemRandom::new().fill(bytes.as_mut())?;
        Ok(Self(bytes))
    }

    /// Serialize only during authenticated provisioning.
    pub fn base32(&self) -> Zeroizing<String> {
        Zeroizing::new(BASE32_NOPAD.encode(self.0.as_ref()))
    }

    fn code(&self, step: u64) -> [u8; 6] {
        // SHA-1 is confined to interoperable TOTP HMAC.
        let key = hmac::Key::new(hmac::HMAC_SHA1_FOR_LEGACY_USE_ONLY, self.0.as_ref());
        let tag = hmac::sign(&key, &step.to_be_bytes());
        let tag = tag.as_ref();
        let offset = usize::from(tag[19] & 0x0f);
        let chunk: [u8; 4] = tag[offset..offset + 4].try_into().unwrap();
        let mut value = (u32::from_be_bytes(chunk) & 0x7fff_ffff) % 1_000_000;
        let mut code = [b'0'; 6];
        for digit in code.iter_mut().rev() {
            *digit += (value % 10) as u8;
            value /= 10;
        }
        code
    }

    /// Verify the current and previous 30-second windows. The caller must
    /// atomically consume the returned step before granting a session.
    pub fn verify(
        &self,
        value: &str,
        unix_seconds: u64,
        last_consumed_step: Option<u64>,
    ) -> Option<u64> {
        let value: &[u8; 6] = value.as_bytes().try_into().ok()?;
        if !value.iter().all(u8::is_ascii_digit) {
            return None;
        }
        let step = unix_seconds / PERIOD;
        let mut matched = None;
        for candidate in [step.saturating_sub(1), step] {
            let equal = bool::from(self.code(candidate).ct_eq(value));
            if equal && last_consumed_step.is_none_or(|last| candidate > last) {
                matched = Some(candidate);
            }
        }
        matched
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pkce_s256_vector_and_random_values() {
        assert_eq!(
            s256("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"),
            "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
        );
        let a = OidcAttempt::new().unwrap();
        let b = OidcAttempt::new().unwrap();
        assert_ne!(a.state, b.state);
        assert_ne!(a.state, a.nonce);
        assert_ne!(a.nonce, a.verifier());
        assert_ne!(a.verifier(), a.challenge());
        for token in [a.state.as_str(), a.nonce.as_str(), a.verifier()] {
            assert_eq!(BASE64URL_NOPAD.decode(token.as_bytes()).unwrap().len(), 32);
        }
    }

    #[test]
    fn oidc_material_is_bound_to_browser_and_state() {
        let key = OidcAttemptCipher::new(&[42; 32]).unwrap();
        let attempt = OidcAttempt::new().unwrap();
        let browser = OidcBinding::new_browser_secret().unwrap();
        let (binding, sealed) = key.seal(&attempt, &browser).unwrap();
        let restored = key.open(&binding, &sealed).unwrap();
        assert!(restored.verifier.as_str() == attempt.verifier());
        assert!(restored.nonce == attempt.nonce);

        let other = OidcBinding::new_browser_secret().unwrap();
        let wrong_browser = OidcBinding::new(&attempt.state, &other).unwrap();
        assert!(key.open(&wrong_browser, &sealed).is_err());
        let wrong_state = OidcBinding::new(&OidcAttempt::new().unwrap().state, &browser).unwrap();
        assert!(key.open(&wrong_state, &sealed).is_err());
        let mut tampered = sealed;
        tampered[12] ^= 1;
        assert!(key.open(&binding, &tampered).is_err());
    }

    #[test]
    fn totp_vectors_and_replay_boundary() {
        let secret = TotpSecret(Zeroizing::new(*b"12345678901234567890"));
        for (stamp, code) in [
            (59, "287082"),
            (1_111_111_109, "081804"),
            (1_111_111_111, "050471"),
            (1_234_567_890, "005924"),
            (2_000_000_000, "279037"),
            (20_000_000_000, "353130"),
        ] {
            let step = stamp / PERIOD;
            assert_eq!(secret.verify(code, stamp, None), Some(step));
            assert_eq!(secret.verify(code, stamp, Some(step)), None);
        }
        assert_eq!(secret.verify("287082", 60, None), Some(1));
        assert_eq!(secret.verify("287082", 90, None), None);
        assert_eq!(secret.verify("287082", 29, None), None);
        assert_eq!(secret.verify("2x7082", 59, None), None);
        assert_eq!(secret.verify("2870820", 59, None), None);
    }
}
