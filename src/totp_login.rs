use super::*;
use axum::{http::header, response::IntoResponse};
use ring::digest::{digest, SHA256};
use rustmon::authentication::{
    new_opaque_secret, opaque_digest,
    totp::{new_recovery_code, recovery_digest, TotpStorageKey},
    TotpSecret,
};
use std::time::{SystemTime, UNIX_EPOCH};
use zeroize::Zeroizing;

pub fn load_key() -> Option<TotpStorageKey> {
    let encoded = Zeroizing::new(std::env::var("TOTP_STORAGE_KEY").unwrap_or_default());
    if encoded.is_empty() {
        return None;
    }
    assert_eq!(encoded.len(), 43, "invalid TOTP_STORAGE_KEY length");
    let oidc = Zeroizing::new(std::env::var("GOOGLE_OIDC_STATE_KEY").unwrap_or_default());
    assert!(
        encoded.as_str() != oidc.as_str(),
        "TOTP and Google OIDC require independent keys"
    );
    let raw = Zeroizing::new(
        data_encoding::BASE64URL_NOPAD
            .decode(encoded.as_bytes())
            .expect("invalid TOTP_STORAGE_KEY"),
    );
    let key = raw
        .as_slice()
        .try_into()
        .expect("invalid TOTP_STORAGE_KEY length");
    Some(TotpStorageKey::new(key).expect("TOTP storage encryption"))
}

fn principal(user: &User) -> Result<(&'static str, &str)> {
    if user.actor == identity::LOCAL_ACCOUNT {
        return Ok(("local", "hwadmin"));
    }
    for (provider, prefix) in [("ldap", "ldap/"), ("google", "google/")] {
        if let Some(subject) = user.actor.strip_prefix(prefix) {
            return Ok((provider, subject));
        }
    }
    Err(Code::FORBIDDEN)
}

async fn fresh_session(a: &App, h: &HeaderMap) -> Result<[u8; 32]> {
    let token = identity::bearer(h).ok_or(Code::UNAUTHORIZED)?;
    let row = if let Some(raw) = token.strip_prefix("g.") {
        let key = opaque_digest(raw).map_err(|_| Code::UNAUTHORIZED)?;
        a.db.query_one(
            "SELECT EXISTS(SELECT 1 FROM google_oidc_sessions WHERE digest=$1
             AND expires_at>clock_timestamp()+interval '25 minutes')",
            &[&key.as_slice()],
        ).await
    } else if token.starts_with("s.") {
        a.db.query_one(
            "SELECT EXISTS(SELECT 1 FROM directory_sessions WHERE digest=sha256(convert_to($1,'UTF8'))
             AND expires>clock_timestamp()+interval '25 minutes')",
            &[&token],
        ).await
    } else {
        return Err(Code::FORBIDDEN);
    }.map_err(db_err)?;
    if !row.get::<_, bool>(0) {
        return Err(Code::FORBIDDEN);
    }
    digest(&SHA256, token.as_bytes())
        .as_ref()
        .try_into()
        .map_err(|_| Code::INTERNAL_SERVER_ERROR)
}

pub async fn status(
    State(a): Shared,
    Extension(user): Extension<User>,
) -> Result<impl IntoResponse> {
    let (provider, subject) = principal(&user)?;
    let row = a.db.query_one(
        "SELECT p.totp_enabled,EXISTS(SELECT 1 FROM totp_factors WHERE provider=$1 AND subject=$2)
         FROM authentication_policy p WHERE p.singleton",
        &[&provider, &subject],
    ).await.map_err(db_err)?;
    Ok((
        [(header::CACHE_CONTROL, "no-store")],
        Json(serde_json::json!({
            "configured": a.totp.is_some(),
            "enabled": row.get::<_, bool>(0),
            "enrolled": row.get::<_, bool>(1),
        })),
    ))
}

pub async fn enroll(
    State(a): Shared,
    Extension(user): Extension<User>,
    h: HeaderMap,
) -> Result<impl IntoResponse> {
    let key = a.totp.as_ref().ok_or(Code::NOT_FOUND)?;
    let (provider, subject) = principal(&user)?;
    let session = fresh_session(&a, &h).await?;
    let enrollment = new_opaque_secret().map_err(|_| Code::SERVICE_UNAVAILABLE)?;
    let generation = opaque_digest(&enrollment).map_err(|_| Code::SERVICE_UNAVAILABLE)?;
    let secret = TotpSecret::generate().map_err(|_| Code::SERVICE_UNAVAILABLE)?;
    let sealed = key
        .seal(provider, subject, &generation, &secret)
        .map_err(|_| Code::SERVICE_UNAVAILABLE)?;
    let row =
        a.db.query_one(
            "SELECT stage_totp_enrollment($1,$2,$3,$4,$5)",
            &[
                &provider,
                &subject,
                &generation.as_slice(),
                &session.as_slice(),
                &sealed.as_slice(),
            ],
        )
        .await
        .map_err(db_err)?;
    if !row.get::<_, bool>(0) {
        return Err(Code::CONFLICT);
    }
    let secret = secret.base32();
    Ok((
        [(header::CACHE_CONTROL, "no-store")],
        Json(serde_json::json!({ "enrollment": enrollment.as_str(), "secret": secret.as_str() })),
    ))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Confirmation {
    enrollment: String,
    code: String,
}

pub async fn confirm(
    State(a): Shared,
    Extension(user): Extension<User>,
    h: HeaderMap,
    Json(request): Json<Confirmation>,
) -> Result<impl IntoResponse> {
    let key = a.totp.as_ref().ok_or(Code::NOT_FOUND)?;
    let (provider, subject) = principal(&user)?;
    let session = fresh_session(&a, &h).await?;
    let generation = opaque_digest(&request.enrollment).map_err(|_| Code::UNAUTHORIZED)?;
    let row =
        a.db.query_opt(
            "SELECT r.sealed FROM totp_enrollment_requests r
         JOIN authentication_policy p ON p.singleton AND p.revision=r.policy_revision
         WHERE r.provider=$1 AND r.subject=$2 AND r.generation=$3 AND r.session_digest=$4
           AND r.expires_at>clock_timestamp() AND NOT p.totp_enabled",
            &[
                &provider,
                &subject,
                &generation.as_slice(),
                &session.as_slice(),
            ],
        )
        .await
        .map_err(db_err)?
        .ok_or(Code::UNAUTHORIZED)?;
    let sealed: Vec<u8> = row.get(0);
    let factor = key
        .open(provider, subject, &generation, &sealed)
        .map_err(|_| Code::SERVICE_UNAVAILABLE)?;
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_err(|_| Code::SERVICE_UNAVAILABLE)?
        .as_secs();
    let code = Zeroizing::new(request.code);
    let step = factor.verify(&code, now, None).ok_or(Code::UNAUTHORIZED)?;
    let step = i64::try_from(step).map_err(|_| Code::SERVICE_UNAVAILABLE)?;
    let mut recovery = Vec::with_capacity(8);
    let mut digests = Vec::with_capacity(8);
    for _ in 0..8 {
        let code = new_recovery_code().map_err(|_| Code::SERVICE_UNAVAILABLE)?;
        let digest = recovery_digest(&code).map_err(|_| Code::SERVICE_UNAVAILABLE)?;
        digests.push(digest.to_vec());
        recovery.push(code);
    }
    let row =
        a.db.query_one(
            "SELECT confirm_totp_enrollment($1,$2,$3,$4,$5,$6)",
            &[
                &provider,
                &subject,
                &generation.as_slice(),
                &session.as_slice(),
                &step,
                &digests,
            ],
        )
        .await
        .map_err(db_err)?;
    if !row.get::<_, bool>(0) {
        return Err(Code::CONFLICT);
    }
    let codes: Vec<_> = recovery.iter().map(|code| code.as_str()).collect();
    Ok((
        [(header::CACHE_CONTROL, "no-store")],
        Json(serde_json::json!({ "recovery_codes": codes })),
    ))
}

pub(super) struct Proof {
    pub(super) generation: Vec<u8>,
    pub(super) step: Option<i64>,
    pub(super) recovery: Option<Vec<u8>>,
}

pub(super) async fn prove(
    a: &App,
    provider: &str,
    subject: &str,
    answer: Option<&str>,
    revision: i64,
) -> Result<Proof> {
    let answer = answer
        .filter(|value| !value.is_empty())
        .ok_or(Code::PRECONDITION_REQUIRED)?;
    let row =
        a.db.query_opt(
            "SELECT generation,sealed,last_step FROM totp_factors WHERE provider=$1 AND subject=$2",
            &[&provider, &subject],
        )
        .await
        .map_err(db_err)?
        .ok_or(Code::UNAUTHORIZED)?;
    let generation: Vec<u8> = row.get(0);
    let sealed: Vec<u8> = row.get(1);
    let last_step: Option<i64> = row.get(2);
    let row =
        a.db.query_one(
            "SELECT reserve_totp_attempt($1,$2,$3)",
            &[&provider, &subject, &revision],
        )
        .await
        .map_err(db_err)?;
    if !row.get::<_, bool>(0) {
        return Err(Code::TOO_MANY_REQUESTS);
    }
    if answer.len() == 6 {
        let key = a.totp.as_ref().ok_or(Code::SERVICE_UNAVAILABLE)?;
        let factor = key
            .open(
                provider,
                subject,
                generation
                    .as_slice()
                    .try_into()
                    .map_err(|_| Code::SERVICE_UNAVAILABLE)?,
                &sealed,
            )
            .map_err(|_| Code::SERVICE_UNAVAILABLE)?;
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_err(|_| Code::SERVICE_UNAVAILABLE)?
            .as_secs();
        let step = factor
            .verify(
                answer,
                now,
                last_step.and_then(|step| u64::try_from(step).ok()),
            )
            .ok_or(Code::UNAUTHORIZED)?;
        return Ok(Proof {
            generation,
            step: Some(i64::try_from(step).map_err(|_| Code::SERVICE_UNAVAILABLE)?),
            recovery: None,
        });
    }
    let recovery = recovery_digest(answer).map_err(|_| Code::UNAUTHORIZED)?;
    Ok(Proof {
        generation,
        step: None,
        recovery: Some(recovery.to_vec()),
    })
}

pub(super) async fn require_enrolled(a: &App, provider: &str, subject: &str) -> Result<()> {
    let key = a.totp.as_ref().ok_or(Code::CONFLICT)?;
    let row =
        a.db.query_opt(
            "SELECT generation,sealed FROM totp_factors WHERE provider=$1 AND subject=$2",
            &[&provider, &subject],
        )
        .await
        .map_err(db_err)?
        .ok_or(Code::CONFLICT)?;
    let generation: Vec<u8> = row.get(0);
    let sealed: Vec<u8> = row.get(1);
    let generation = generation
        .as_slice()
        .try_into()
        .map_err(|_| Code::CONFLICT)?;
    key.open(provider, subject, generation, &sealed)
        .map_err(|_| Code::CONFLICT)?;
    Ok(())
}
