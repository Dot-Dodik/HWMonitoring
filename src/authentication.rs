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

pub struct OidcAttempt {
    pub state: String,
    pub nonce: String,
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

    pub fn challenge(&self) -> String {
        s256(&self.verifier)
    }

    /// The verifier belongs in the server-side token exchange only.
    pub fn verifier(&self) -> &str {
        &self.verifier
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
