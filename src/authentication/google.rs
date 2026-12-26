use data_encoding::BASE64URL_NOPAD;
use ring::signature::{RsaPublicKeyComponents, RSA_PKCS1_2048_8192_SHA256};
use serde::Deserialize;
use subtle::ConstantTimeEq;

pub mod client;

const ISSUER: &str = "https://accounts.google.com";

#[derive(Debug)]
pub struct InvalidGoogleToken;

pub struct GoogleTokenKeys {
    keys: Vec<Jwk>,
}

/// Claims available only after verifying the signature and login binding.
#[derive(Debug, PartialEq, Eq)]
pub struct GoogleIdentity {
    subject: String,
}

impl GoogleIdentity {
    pub fn issuer(&self) -> &'static str {
        ISSUER
    }

    pub fn subject(&self) -> &str {
        &self.subject
    }
}

#[derive(Deserialize)]
struct KeySet {
    keys: Vec<Jwk>,
}

#[derive(Deserialize)]
struct Jwk {
    kid: String,
    kty: String,
    alg: Option<String>,
    #[serde(rename = "use")]
    purpose: Option<String>,
    key_ops: Option<Vec<String>>,
    n: Option<String>,
    e: Option<String>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Header {
    alg: String,
    kid: String,
    typ: Option<String>,
}

#[derive(Deserialize)]
#[serde(untagged)]
enum Audience {
    Single(String),
    Listed(Vec<String>),
}

#[derive(Deserialize)]
struct Claims {
    iss: String,
    sub: String,
    aud: Audience,
    azp: Option<String>,
    exp: u64,
    iat: u64,
    nbf: Option<u64>,
    nonce: String,
}

fn decode(segment: &str) -> Result<Vec<u8>, InvalidGoogleToken> {
    BASE64URL_NOPAD
        .decode(segment.as_bytes())
        .map_err(|_| InvalidGoogleToken)
}

impl GoogleTokenKeys {
    /// Load the key set obtained from Google's configured HTTPS endpoint.
    /// Network callers must authenticate the provider before passing the key set.
    pub fn from_trusted_jwks(json: &[u8]) -> Result<Self, InvalidGoogleToken> {
        if json.len() > 65_536 {
            return Err(InvalidGoogleToken);
        }
        let KeySet { keys } = serde_json::from_slice(json).map_err(|_| InvalidGoogleToken)?;
        if keys.is_empty() || keys.len() > 32 {
            return Err(InvalidGoogleToken);
        }
        Ok(Self { keys })
    }

    pub fn verify(
        &self,
        token: &str,
        client_id: &str,
        expected_nonce: &str,
        now: u64,
    ) -> Result<GoogleIdentity, InvalidGoogleToken> {
        if token.len() > 16_384 || client_id.is_empty() || expected_nonce.len() != 43 {
            return Err(InvalidGoogleToken);
        }
        let (message, signature) = token.rsplit_once('.').ok_or(InvalidGoogleToken)?;
        let (header, claims) = message.split_once('.').ok_or(InvalidGoogleToken)?;
        let header: Header =
            serde_json::from_slice(&decode(header)?).map_err(|_| InvalidGoogleToken)?;
        if header.alg != "RS256"
            || header.kid.is_empty()
            || header.kid.len() > 256
            || header.typ.as_deref().is_some_and(|value| value != "JWT")
        {
            return Err(InvalidGoogleToken);
        }
        let mut candidates = self.keys.iter().filter(|key| key.kid == header.kid);
        let key = candidates.next().ok_or(InvalidGoogleToken)?;
        if candidates.next().is_some()
            || key.kty != "RSA"
            || key.alg.as_deref().is_some_and(|alg| alg != "RS256")
            || key.purpose.as_deref().is_some_and(|value| value != "sig")
            || key
                .key_ops
                .as_deref()
                .is_some_and(|ops| !matches!(ops, [op] if op == "verify"))
        {
            return Err(InvalidGoogleToken);
        }
        let public_key = RsaPublicKeyComponents {
            n: decode(key.n.as_deref().ok_or(InvalidGoogleToken)?)?,
            e: decode(key.e.as_deref().ok_or(InvalidGoogleToken)?)?,
        };
        public_key
            .verify(
                &RSA_PKCS1_2048_8192_SHA256,
                message.as_bytes(),
                &decode(signature)?,
            )
            .map_err(|_| InvalidGoogleToken)?;

        let claims: Claims =
            serde_json::from_slice(&decode(claims)?).map_err(|_| InvalidGoogleToken)?;
        let audience_matches = match claims.aud {
            Audience::Single(audience) => audience == client_id,
            Audience::Listed(audiences) => matches!(&audiences[..], [id] if id == client_id),
        };
        if !matches!(claims.iss.as_str(), ISSUER | "accounts.google.com")
            || !audience_matches
            || claims.azp.as_deref().is_some_and(|id| id != client_id)
            || claims.exp <= now
            || claims.iat >= claims.exp
            || claims.iat > now.saturating_add(60)
            || claims.nbf.is_some_and(|start| start > now)
            || !bool::from(claims.nonce.as_bytes().ct_eq(expected_nonce.as_bytes()))
            || !(1..=255).contains(&claims.sub.len())
            || !claims.sub.bytes().all(|byte| byte.is_ascii_graphic())
        {
            return Err(InvalidGoogleToken);
        }
        Ok(GoogleIdentity {
            subject: claims.sub,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const NONCE: &str = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8";

    #[test]
    fn validates_google_id_token_against_local_public_keys() {
        let json = include_str!("../../tests/fixtures/google-id-token.json");
        let fixture: serde_json::Value = serde_json::from_str(json).unwrap();
        let jwks = fixture["jwks"].to_string();
        let keys = GoogleTokenKeys::from_trusted_jwks(jwks.as_bytes()).unwrap();
        let valid = fixture["valid"].as_str().unwrap();
        let identity = keys.verify(valid, "client", NONCE, 1600).unwrap();
        assert_eq!(identity.issuer(), ISSUER);
        assert_eq!(identity.subject(), "Fixture-01");

        for name in [
            "wrong_issuer",
            "wrong_azp",
            "multiple_audiences",
            "unexpected_algorithm",
            "unexpected_header",
        ] {
            let token = fixture[name].as_str().unwrap();
            assert!(keys.verify(token, "client", NONCE, 1600).is_err(), "{name}");
        }
        assert!(keys.verify(valid, "other", NONCE, 1600).is_err());
        assert!(keys.verify(valid, "client", NONCE, 1800).is_err());
        assert!(keys.verify(valid, "client", NONCE, 1400).is_err());
        let wrong_nonce = "ZAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8";
        assert!(keys.verify(valid, "client", wrong_nonce, 1600).is_err());

        let (message, signature) = valid.rsplit_once('.').unwrap();
        let mut bad_signature = decode(signature).unwrap();
        bad_signature[0] ^= 1;
        let corrupted = format!("{message}.{}", BASE64URL_NOPAD.encode(&bad_signature));
        assert!(keys.verify(&corrupted, "client", NONCE, 1600).is_err());

        let key = &fixture["jwks"]["keys"][0];
        let duplicates = serde_json::json!({ "keys": [key, key] });
        let jwks = duplicates.to_string();
        let keys = GoogleTokenKeys::from_trusted_jwks(jwks.as_bytes()).unwrap();
        assert!(keys.verify(valid, "client", NONCE, 1600).is_err());
    }
}
