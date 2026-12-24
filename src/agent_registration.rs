//! Internal enrollment handler. No listener, route, or default activation.
use crate::agent_pki::{self, Fingerprint};
use data_encoding::BASE64;
use ring::digest::{digest, SHA256};
use serde::{Deserialize, Serialize};
use std::{io, path::PathBuf, sync::Arc, time::Duration};
use tokio::{sync::Semaphore, time::timeout};
use tokio_postgres::Client;

const BODY_LIMIT: usize = 16 * 1024;
const CSR_LIMIT: usize = 8192;
const DB_TIMEOUT: Duration = Duration::from_secs(5);

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RegisterRequest {
    uuid: String,
    csr: String,
    host_name: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RenewRequest {
    csr: String,
}

#[derive(Serialize)]
pub(crate) struct RenewResponse {
    agent_cert: String,
}

#[derive(Serialize)]
pub struct RegisterResponse {
    pub root_cert: String,
    pub agent_cert: String,
    pub connection_mode: &'static str,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RegisterError {
    BadRequest,
    Denied,
    Busy,
    Unavailable,
}

fn token_digest(header: &str) -> Option<Fingerprint> {
    let token = header.strip_prefix("CMK-TOKEN ")?;
    let hex = token.strip_prefix("e.")?;
    if hex.len() != 64
        || !hex
            .bytes()
            .all(|b| b.is_ascii_digit() || matches!(b, b'a'..=b'f'))
    {
        return None;
    }
    digest(&SHA256, token.as_bytes()).as_ref().try_into().ok()
}

fn request(body: &[u8]) -> Result<RegisterRequest, RegisterError> {
    if body.len() > BODY_LIMIT {
        return Err(RegisterError::BadRequest);
    }
    let request: RegisterRequest =
        serde_json::from_slice(body).map_err(|_| RegisterError::BadRequest)?;
    if !crate::valid_id(&request.host_name)
        || !agent_pki::valid_agent_uuid(&request.uuid)
        || request.csr.is_empty()
        || request.csr.len() > CSR_LIMIT
    {
        return Err(RegisterError::BadRequest);
    }
    Ok(request)
}

fn certificate_pem(der: &[u8]) -> String {
    let encoded = BASE64.encode(der);
    let mut pem = String::from("-----BEGIN CERTIFICATE-----\n");
    for chunk in encoded.as_bytes().chunks(64) {
        pem.push_str(std::str::from_utf8(chunk).expect("base64 is ASCII"));
        pem.push('\n');
    }
    pem.push_str("-----END CERTIFICATE-----\n");
    pem
}

/// Site, CA path and fingerprint come only from trusted startup configuration.
/// The caller must use one shared authority per site, behind bounded HTTPS.
pub struct EnrollmentAuthority {
    site: String,
    ca: PathBuf,
    pin: Fingerprint,
    slots: Arc<Semaphore>,
}

impl EnrollmentAuthority {
    pub fn new(site: String, ca: PathBuf, pin: Fingerprint) -> io::Result<Self> {
        agent_pki::verify(&ca, &site, pin)?;
        Ok(Self {
            site,
            ca,
            pin,
            slots: Arc::new(Semaphore::new(4)),
        })
    }

    /// Validate the token before expensive CSR signing. The SQL function then
    /// rechecks every binding under its lock and commits the single-use token.
    /// Never retry an ambiguous DB timeout: a committed response may be lost.
    pub async fn register(
        &self,
        db: &Client,
        path_site: &str,
        authorization: &str,
        body: &[u8],
    ) -> Result<RegisterResponse, RegisterError> {
        if path_site != self.site {
            return Err(RegisterError::Denied);
        }
        let digest = token_digest(authorization).ok_or(RegisterError::Denied)?;
        let request = request(body)?;
        let permit = self
            .slots
            .clone()
            .try_acquire_owned()
            .map_err(|_| RegisterError::Busy)?;
        let allowed = timeout(
            DB_TIMEOUT,
            db.query_one(
                "SELECT EXISTS(SELECT 1 FROM agent_enrollments e
                 JOIN monitored_hosts h ON h.id=e.host_id
                 WHERE e.site=$1 AND e.host=$2 AND h.site=e.site AND h.host=e.host
                 AND h.revision=e.host_revision AND h.status='enabled'
                 AND h.mode IN ('pull','hybrid') AND e.token_digest=$3
                 AND e.ca_pin=$4 AND e.expires_at>clock_timestamp())",
                &[
                    &self.site,
                    &request.host_name,
                    &digest.as_slice(),
                    &self.pin.as_slice(),
                ],
            ),
        )
        .await
        .map_err(|_| RegisterError::Unavailable)?
        .map_err(|_| RegisterError::Unavailable)?
        .get::<_, bool>(0);
        if !allowed {
            return Err(RegisterError::Denied);
        }

        let ca = self.ca.clone();
        let site = self.site.clone();
        let pin = self.pin;
        let uuid = request.uuid.clone();
        let csr = request.csr;
        // Keep the permit inside the blocking job if the HTTP request is
        // cancelled, so abandoned jobs do not bypass the signing limit.
        let (_permit, certificate, response) = tokio::task::spawn_blocking(move || {
            let root =
                agent_pki::public_root(&ca, &site, pin).map_err(|_| RegisterError::Unavailable)?;
            let certificate = agent_pki::issue_agent_csr(&ca, &site, pin, &uuid, csr.as_bytes())
                .map_err(|_| RegisterError::BadRequest)?;
            let response = RegisterResponse {
                root_cert: certificate_pem(&root),
                agent_cert: certificate_pem(&certificate),
                connection_mode: "pull",
            };
            Ok::<_, RegisterError>((permit, certificate, response))
        })
        .await
        .map_err(|_| RegisterError::Unavailable)??;

        let consumed = timeout(
            DB_TIMEOUT,
            db.query_one(
                "SELECT consume_agent_enrollment($1,$2,$3,$4::text::uuid,$5,$6)",
                &[
                    &self.site,
                    &request.host_name,
                    &digest.as_slice(),
                    &request.uuid,
                    &self.pin.as_slice(),
                    &certificate,
                ],
            ),
        )
        .await
        .map_err(|_| RegisterError::Unavailable)?
        .map_err(|_| RegisterError::Unavailable)?
        .get::<_, bool>(0);
        if !consumed {
            return Err(RegisterError::Denied);
        }
        Ok(response)
    }

    /// The receiver supplies the leaf authenticated by its TLS session.
    pub(crate) async fn renew(
        &self,
        db: &Client,
        uuid: &str,
        peer: &[u8],
        body: &[u8],
    ) -> Result<RenewResponse, RegisterError> {
        if !agent_pki::valid_agent_uuid(uuid) || peer.is_empty() {
            return Err(RegisterError::Denied);
        }
        if body.len() > BODY_LIMIT {
            return Err(RegisterError::BadRequest);
        }
        let request: RenewRequest =
            serde_json::from_slice(body).map_err(|_| RegisterError::BadRequest)?;
        if request.csr.is_empty() || request.csr.len() > CSR_LIMIT {
            return Err(RegisterError::BadRequest);
        }
        let previous = digest(&SHA256, peer);
        let allowed = timeout(
            DB_TIMEOUT,
            db.query_one(
                "SELECT EXISTS(SELECT 1 FROM agent_registrations r
                 JOIN monitored_hosts h ON h.id=r.host_id
                 WHERE r.site=$1 AND r.agent_uuid=$2::text::uuid AND r.ca_pin=$3
                   AND r.leaf_pin=$4 AND r.revoked_at IS NULL
                   AND (r.site,r.host,r.host_revision)=(h.site,h.host,h.revision)
                   AND h.status='enabled' AND h.mode IN ('pull','hybrid'))",
                &[&self.site, &uuid, &self.pin.as_slice(), &previous.as_ref()],
            ),
        )
        .await
        .map_err(|_| RegisterError::Unavailable)?
        .map_err(|_| RegisterError::Unavailable)?
        .get::<_, bool>(0);
        if !allowed {
            return Err(RegisterError::Denied);
        }
        let permit = self
            .slots
            .clone()
            .try_acquire_owned()
            .map_err(|_| RegisterError::Busy)?;
        let peer_key = x509_parser::parse_x509_certificate(peer)
            .map_err(|_| RegisterError::Denied)?
            .1
            .public_key()
            .raw
            .to_vec();
        let ca = self.ca.clone();
        let site = self.site.clone();
        let pin = self.pin;
        let identity = uuid.to_owned();
        let (_permit, certificate) = tokio::task::spawn_blocking(move || {
            let certificate =
                agent_pki::issue_agent_csr(&ca, &site, pin, &identity, request.csr.as_bytes())
                    .map_err(|_| RegisterError::BadRequest)?;
            let (_, leaf) = x509_parser::parse_x509_certificate(&certificate)
                .map_err(|_| RegisterError::Unavailable)?;
            if leaf.public_key().raw == peer_key {
                return Err(RegisterError::BadRequest);
            }
            Ok((permit, certificate))
        })
        .await
        .map_err(|_| RegisterError::Unavailable)??;

        let rotated = timeout(
            DB_TIMEOUT,
            db.query_one(
                "SELECT rotate_agent_leaf($1,$2::text::uuid,$3,$4,$5)",
                &[
                    &self.site,
                    &uuid,
                    &self.pin.as_slice(),
                    &previous.as_ref(),
                    &certificate,
                ],
            ),
        )
        .await
        .map_err(|_| RegisterError::Unavailable)?
        .map_err(|_| RegisterError::Unavailable)?
        .get::<_, bool>(0);
        if !rotated {
            return Err(RegisterError::Denied);
        }
        Ok(RenewResponse {
            agent_cert: certificate_pem(&certificate),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strict_token_and_request() {
        let header = format!("CMK-TOKEN e.{}", "a".repeat(64));
        assert!(token_digest(&header).is_some());
        for invalid in [
            header.replace("CMK-TOKEN", "Basic"),
            format!("{header} "),
            header.replace("e.", "s."),
            header.to_uppercase(),
            "CMK-TOKEN e.short".to_owned(),
        ] {
            assert!(token_digest(&invalid).is_none());
        }
        assert!(request(&vec![b'x'; BODY_LIMIT + 1]).is_err());
        assert!(request(br#"{"uuid":"invalid","host_name":"host","csr":"x"}"#).is_err());
        assert!(request(
            br#"{"uuid":"12345678-1234-4234-8234-123456789abc","host_name":"host","csr":"x","site":"other"}"#
        )
        .is_err());
        assert!(request(
            br#"{"uuid":"12345678-1234-4234-8234-123456789abc","host_name":"host","csr":"x"}"#
        )
        .is_ok());
    }
}
