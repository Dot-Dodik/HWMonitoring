use super::*;
use axum::{
    http::{header, HeaderValue},
    response::IntoResponse,
};
use rustmon::authentication::{
    google::client::{GoogleClient, GoogleClientError},
    new_opaque_secret, opaque_digest, OidcAttempt, OidcAttemptCipher, OidcBinding,
};
use std::{sync::Mutex, time::Instant};
use tokio::sync::Semaphore;
use url::Url;
use zeroize::Zeroizing;

const BROWSER_COOKIE: &str = "__Host-hwmon-oidc";
const GRANT_COOKIE: &str = "__Host-hwmon-grant";
const ATTEMPT_TTL: i32 = 300;

pub struct GoogleLogin {
    provider: GoogleClient,
    cipher: OidcAttemptCipher,
    origin: String,
    starts: Mutex<(Instant, u16)>,
    exchanges: Semaphore,
}

impl GoogleLogin {
    pub fn load() -> Option<Self> {
        let client_id = std::env::var("GOOGLE_OIDC_CLIENT_ID").unwrap_or_default();
        if client_id.is_empty() {
            return None;
        }
        let secret = Zeroizing::new(
            std::env::var("GOOGLE_OIDC_CLIENT_SECRET").expect("GOOGLE_OIDC_CLIENT_SECRET"),
        );
        let redirect = Url::parse(
            &std::env::var("GOOGLE_OIDC_REDIRECT_URI").expect("GOOGLE_OIDC_REDIRECT_URI"),
        )
        .expect("invalid GOOGLE_OIDC_REDIRECT_URI");
        let origin = redirect.origin().ascii_serialization();
        let encoded =
            Zeroizing::new(std::env::var("GOOGLE_OIDC_STATE_KEY").expect("GOOGLE_OIDC_STATE_KEY"));
        assert_eq!(encoded.len(), 43, "invalid GOOGLE_OIDC_STATE_KEY length");
        let key = Zeroizing::new(
            data_encoding::BASE64URL_NOPAD
                .decode(encoded.as_bytes())
                .expect("invalid GOOGLE_OIDC_STATE_KEY"),
        );
        let key = key
            .as_slice()
            .try_into()
            .expect("invalid GOOGLE_OIDC_STATE_KEY length");
        let provider = GoogleClient::new(client_id, secret, redirect)
            .expect("invalid Google OIDC configuration");
        #[cfg(all(feature = "oidc-loopback-lab", target_os = "linux"))]
        let provider = match std::env::var("HWM_GOOGLE_OIDC_LOOPBACK_LAB") {
            Ok(port) => provider
                .with_loopback_lab(port.parse().expect("invalid OIDC lab port"))
                .expect(
                    "OIDC lab requires a capability-free loopback container with a read-only root",
                ),
            Err(std::env::VarError::NotPresent) => provider,
            Err(_) => panic!("invalid OIDC lab configuration"),
        };
        Some(Self {
            provider,
            cipher: OidcAttemptCipher::new(key).expect("Google OIDC state encryption"),
            origin,
            starts: Mutex::new((Instant::now(), 0)),
            exchanges: Semaphore::new(8),
        })
    }

    fn limit_start(&self) -> Result<()> {
        let mut window = self.starts.lock().map_err(|_| Code::SERVICE_UNAVAILABLE)?;
        if window.0.elapsed() >= Duration::from_secs(60) {
            *window = (Instant::now(), 0);
        }
        if window.1 >= 60 {
            return Err(Code::TOO_MANY_REQUESTS);
        }
        window.1 += 1;
        Ok(())
    }
}

fn no_store() -> HeaderMap {
    let mut headers = HeaderMap::new();
    headers.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    headers.insert(
        header::REFERRER_POLICY,
        HeaderValue::from_static("no-referrer"),
    );
    headers
}

fn cookie(headers: &HeaderMap, name: &str) -> Result<Zeroizing<String>> {
    let mut found = None;
    for value in headers.get_all(header::COOKIE).iter() {
        for pair in value.to_str().map_err(|_| Code::UNAUTHORIZED)?.split(';') {
            let Some((key, value)) = pair.trim().split_once('=') else {
                continue;
            };
            if key != name {
                continue;
            }
            if found.is_some() || opaque_digest(value).is_err() {
                return Err(Code::UNAUTHORIZED);
            }
            found = Some(Zeroizing::new(value.to_owned()));
        }
    }
    found.ok_or(Code::UNAUTHORIZED)
}

fn set_cookie(headers: &mut HeaderMap, name: &str, value: &str, ttl: i32) -> Result<()> {
    let value = format!("{name}={value}; Path=/; Max-Age={ttl}; Secure; HttpOnly; SameSite=Lax");
    let value = HeaderValue::from_str(&value).map_err(|_| Code::INTERNAL_SERVER_ERROR)?;
    headers.append(header::SET_COOKIE, value);
    Ok(())
}

fn redirect(headers: &mut HeaderMap, target: &str) -> Result<()> {
    let target = HeaderValue::from_str(target).map_err(|_| Code::INTERNAL_SERVER_ERROR)?;
    headers.insert(header::LOCATION, target);
    Ok(())
}

async fn enabled(a: &App) -> Result<bool> {
    if a.google.is_none() {
        return Ok(false);
    }
    let row =
        a.db.query_one(
            "SELECT google_oidc_enabled,totp_enabled FROM authentication_policy WHERE singleton",
            &[],
        )
        .await
        .map_err(db_err)?;
    Ok(row.get::<_, bool>(0) && (!row.get::<_, bool>(1) || a.totp.is_some()))
}

pub async fn status(State(a): Shared) -> Result<impl IntoResponse> {
    Ok((
        no_store(),
        Json(serde_json::json!({ "enabled": enabled(&a).await? })),
    ))
}

pub async fn start(State(a): Shared) -> Result<impl IntoResponse> {
    let login = a.google.as_ref().ok_or(Code::NOT_FOUND)?;
    if !enabled(&a).await? {
        return Err(Code::NOT_FOUND);
    }
    login.limit_start()?;
    let attempt = OidcAttempt::new().map_err(|_| Code::SERVICE_UNAVAILABLE)?;
    let browser = new_opaque_secret().map_err(|_| Code::SERVICE_UNAVAILABLE)?;
    let (binding, sealed) = login
        .cipher
        .seal(&attempt, &browser)
        .map_err(|_| Code::SERVICE_UNAVAILABLE)?;
    let row =
        a.db.query_one(
            "SELECT stage_oidc_attempt($1,$2,$3,$4)",
            &[
                &binding.state_digest.as_slice(),
                &binding.browser_digest.as_slice(),
                &sealed,
                &ATTEMPT_TTL,
            ],
        )
        .await
        .map_err(db_err)?;
    if !row.get::<_, bool>(0) {
        return Err(Code::NOT_FOUND);
    }
    let mut headers = no_store();
    redirect(
        &mut headers,
        login.provider.authorization_url(&attempt).as_str(),
    )?;
    set_cookie(&mut headers, BROWSER_COOKIE, &browser, ATTEMPT_TTL)?;
    Ok((Code::SEE_OTHER, headers))
}

#[derive(Deserialize)]
pub struct GoogleCallback {
    state: String,
    code: String,
}

pub async fn callback(
    State(a): Shared,
    headers: HeaderMap,
    Query(query): Query<GoogleCallback>,
) -> Result<impl IntoResponse> {
    let login = a.google.as_ref().ok_or(Code::NOT_FOUND)?;
    if !enabled(&a).await? {
        return Err(Code::NOT_FOUND);
    }
    let browser = cookie(&headers, BROWSER_COOKIE)?;
    let binding = OidcBinding::new(&query.state, &browser).map_err(|_| Code::UNAUTHORIZED)?;
    let _permit = login
        .exchanges
        .try_acquire()
        .map_err(|_| Code::TOO_MANY_REQUESTS)?;
    let row =
        a.db.query_opt(
            "SELECT sealed,policy_revision FROM consume_oidc_attempt($1,$2)",
            &[
                &binding.state_digest.as_slice(),
                &binding.browser_digest.as_slice(),
            ],
        )
        .await
        .map_err(db_err)?
        .ok_or(Code::UNAUTHORIZED)?;
    let sealed: Vec<u8> = row.get(0);
    let revision: i64 = row.get(1);
    let secrets = login
        .cipher
        .open(&binding, &sealed)
        .map_err(|_| Code::UNAUTHORIZED)?;
    let code = Zeroizing::new(query.code);
    let identity = login
        .provider
        .exchange(&code, &secrets)
        .await
        .map_err(|error| match error {
            GoogleClientError::Token => Code::UNAUTHORIZED,
            GoogleClientError::Configuration | GoogleClientError::Provider => {
                Code::SERVICE_UNAVAILABLE
            }
        })?;
    let grant = new_opaque_secret().map_err(|_| Code::SERVICE_UNAVAILABLE)?;
    let digest = opaque_digest(&grant).map_err(|_| Code::SERVICE_UNAVAILABLE)?;
    let row =
        a.db.query_one(
            "SELECT stage_google_grant($1,$2,$3,$4,$5)",
            &[
                &digest.as_slice(),
                &binding.browser_digest.as_slice(),
                &identity.issuer(),
                &identity.subject(),
                &revision,
            ],
        )
        .await
        .map_err(db_err)?;
    if !row.get::<_, bool>(0) {
        return Err(Code::UNAUTHORIZED);
    }
    let mut headers = no_store();
    redirect(&mut headers, "/#google-login")?;
    set_cookie(&mut headers, BROWSER_COOKIE, &browser, 60)?;
    set_cookie(&mut headers, GRANT_COOKIE, &grant, 60)?;
    Ok((Code::SEE_OTHER, headers))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct GoogleFinish {
    second_factor: Option<String>,
}

pub async fn finish(
    State(a): Shared,
    headers: HeaderMap,
    answer: Option<Json<GoogleFinish>>,
) -> Result<impl IntoResponse> {
    let login = a.google.as_ref().ok_or(Code::NOT_FOUND)?;
    if headers
        .get(header::ORIGIN)
        .and_then(|value| value.to_str().ok())
        != Some(login.origin.as_str())
    {
        return Err(Code::FORBIDDEN);
    }
    let browser = cookie(&headers, BROWSER_COOKIE)?;
    let grant = cookie(&headers, GRANT_COOKIE)?;
    let binding = OidcBinding::new(&grant, &browser).map_err(|_| Code::UNAUTHORIZED)?;
    let row =
        a.db.query_opt(
            "SELECT g.subject,g.policy_revision,p.totp_enabled FROM google_oidc_grants g
         JOIN authentication_policy p ON p.singleton AND p.revision=g.policy_revision
         JOIN google_oidc_identities i USING (issuer,subject)
         WHERE g.digest=$1 AND g.browser_digest=$2 AND g.expires_at>clock_timestamp()
           AND p.google_oidc_enabled AND i.enabled AND i.revision=g.identity_revision",
            &[
                &binding.state_digest.as_slice(),
                &binding.browser_digest.as_slice(),
            ],
        )
        .await
        .map_err(db_err)?
        .ok_or(Code::UNAUTHORIZED)?;
    let (generation, step, recovery) = if row.get::<_, bool>(2) {
        let subject: String = row.get(0);
        let revision: i64 = row.get(1);
        let answer = answer
            .as_ref()
            .and_then(|Json(body)| body.second_factor.as_deref());
        let proof = totp_login::prove(&a, "google", &subject, answer, revision).await?;
        (Some(proof.generation), proof.step, proof.recovery)
    } else {
        (None, None, None)
    };
    let session = new_opaque_secret().map_err(|_| Code::SERVICE_UNAVAILABLE)?;
    let digest = opaque_digest(&session).map_err(|_| Code::SERVICE_UNAVAILABLE)?;
    let row =
        a.db.query_one(
            "SELECT consume_google_grant($1,$2,$3,$4,$5,$6)",
            &[
                &binding.state_digest.as_slice(),
                &binding.browser_digest.as_slice(),
                &digest.as_slice(),
                &generation,
                &step,
                &recovery,
            ],
        )
        .await
        .map_err(db_err)?;
    if !row.get::<_, bool>(0) {
        return Err(Code::UNAUTHORIZED);
    }
    let mut headers = no_store();
    set_cookie(&mut headers, BROWSER_COOKIE, "", 0)?;
    set_cookie(&mut headers, GRANT_COOKIE, "", 0)?;
    Ok((
        headers,
        Json(serde_json::json!({ "token": format!("g.{}", session.as_str()) })),
    ))
}

pub async fn identify(a: &App, key: &str) -> Result<User> {
    if a.google.is_none() {
        return Err(Code::UNAUTHORIZED);
    }
    let value = key.strip_prefix("g.").ok_or(Code::UNAUTHORIZED)?;
    let digest = opaque_digest(value).map_err(|_| Code::UNAUTHORIZED)?;
    let row =
        a.db.query_opt(
            "SELECT subject,role FROM google_session_identity($1)",
            &[&digest.as_slice()],
        )
        .await
        .map_err(db_err)?
        .ok_or(Code::UNAUTHORIZED)?;
    let subject: String = row.get(0);
    let role = match row.get::<_, &str>(1) {
        "operator" => Role::Operator,
        "viewer" => Role::Viewer,
        _ => return Err(Code::FORBIDDEN),
    };
    Ok(User {
        actor: format!("google/{subject}"),
        role,
    })
}

pub async fn logout(a: &App, key: &str) -> Result<Code> {
    let value = key.strip_prefix("g.").ok_or(Code::UNAUTHORIZED)?;
    let digest = opaque_digest(value).map_err(|_| Code::UNAUTHORIZED)?;
    a.db.execute(
        "DELETE FROM google_oidc_sessions WHERE digest=$1",
        &[&digest.as_slice()],
    )
    .await
    .map_err(db_err)?;
    Ok(Code::NO_CONTENT)
}

fn valid_subject(value: &str) -> bool {
    (1..=255).contains(&value.len()) && value.bytes().all(|byte| byte.is_ascii_graphic())
}

#[derive(Deserialize)]
pub struct IdentityQuery {
    subject: String,
}

pub async fn identity_entry(
    State(a): Shared,
    Extension(user): Extension<User>,
    Query(query): Query<IdentityQuery>,
) -> Result<impl IntoResponse> {
    user.require(Role::Admin)?;
    if !valid_subject(&query.subject) {
        return Err(Code::BAD_REQUEST);
    }
    let row =
        a.db.query_opt(
            "SELECT role,enabled,revision FROM google_oidc_identities
         WHERE issuer='https://accounts.google.com' AND subject=$1",
            &[&query.subject],
        )
        .await
        .map_err(db_err)?
        .ok_or(Code::NOT_FOUND)?;
    Ok((
        no_store(),
        Json(serde_json::json!({
            "subject": query.subject, "role": row.get::<_, String>(0),
            "enabled": row.get::<_, bool>(1), "revision": row.get::<_, i64>(2)
        })),
    ))
}

#[derive(Deserialize)]
#[serde(rename_all = "lowercase")]
enum GoogleRole {
    Viewer,
    Operator,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct IdentityChange {
    subject: String,
    revision: Option<i64>,
    role: GoogleRole,
    enabled: bool,
    password: String,
    second_factor: Option<String>,
}

pub async fn save_identity(
    State(a): Shared,
    Extension(user): Extension<User>,
    headers: HeaderMap,
    Json(change): Json<IdentityChange>,
) -> Result<impl IntoResponse> {
    if !valid_subject(&change.subject) || change.revision.is_some_and(|revision| revision < 1) {
        return Err(Code::BAD_REQUEST);
    }
    let admin = identity::verify_admin(
        &a,
        &user,
        &headers,
        change.password,
        change.second_factor.as_deref(),
        None,
    )
    .await?;
    let role = match change.role {
        GoogleRole::Viewer => "viewer",
        GoogleRole::Operator => "operator",
    };
    let row =
        a.db.query_one(
            "SELECT save_google_identity($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)",
            &[
                &admin.digest.as_slice(),
                &admin.username,
                &admin.provider,
                &admin.subject,
                &admin.revision,
                &change.subject,
                &change.revision,
                &role,
                &change.enabled,
                &admin.generation,
                &admin.step,
                &admin.recovery,
            ],
        )
        .await
        .map_err(db_err)?;
    let revision: i64 = row.get::<_, Option<i64>>(0).ok_or(Code::CONFLICT)?;
    Ok((
        no_store(),
        Json(serde_json::json!({
            "subject": change.subject, "role": role, "enabled": change.enabled, "revision": revision
        })),
    ))
}
