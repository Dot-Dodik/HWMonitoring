use super::*;
use axum::{extract::Request, middleware::Next, response::Response};
use std::collections::HashMap;

pub struct Directory {
    url: String,
    base: String,
    users: HashMap<String, Role>,
    slots: tokio::sync::Semaphore,
}

impl Directory {
    pub fn load() -> Option<Self> {
        let url = std::env::var("LDAP_URL").unwrap_or_default();
        if url.is_empty() {
            return None;
        }
        let authority = url.strip_prefix("ldaps://").expect("LDAPS required");
        assert!(
            !authority.is_empty() && !authority.contains(['/', '@', '#', '?']),
            "invalid LDAPS endpoint"
        );
        let base = std::env::var("LDAP_BASE_DN").expect("LDAP_BASE_DN");
        assert!(!base.trim().is_empty());
        let mut users = HashMap::new();
        for pair in std::env::var("LDAP_ROLES").expect("LDAP_ROLES").split(',') {
            let (user, name) = pair.split_once('=').expect("expected uid=role");
            let role = match name {
                "admin" => Role::Admin,
                "operator" => Role::Operator,
                "viewer" => Role::Viewer,
                _ => panic!("invalid directory role"),
            };
            assert!(
                rustmon::valid_id(user)
                    && !user.eq_ignore_ascii_case(LOCAL_ACCOUNT)
                    && users.insert(user.to_ascii_lowercase(), role).is_none(),
                "invalid or duplicate directory user"
            );
        }
        Some(Self {
            url,
            base,
            users,
            slots: tokio::sync::Semaphore::new(8),
        })
    }
    async fn bind(&self, user: &str, password: &str) -> Result<Role> {
        let role = *self.users.get(user).ok_or(Code::UNAUTHORIZED)?;
        if password.is_empty() || password.len() > 1024 {
            return Err(Code::UNAUTHORIZED);
        }
        let _permit = self
            .slots
            .try_acquire()
            .map_err(|_| Code::TOO_MANY_REQUESTS)?;
        let (connection, mut ldap) = ldap3::LdapConnAsync::new(&self.url)
            .await
            .map_err(|_| Code::SERVICE_UNAVAILABLE)?;
        ldap3::drive!(connection);
        let dn = format!("uid={user},{}", self.base);
        let bind = ldap
            .simple_bind(&dn, password)
            .await
            .map_err(|_| Code::SERVICE_UNAVAILABLE)?;
        if bind.rc != 0 {
            return Err(Code::UNAUTHORIZED);
        }
        Ok(role)
    }
}

#[derive(Clone)]
pub struct User {
    pub actor: String,
    pub role: Role,
}

impl Role {
    fn label(self) -> &'static str {
        match self {
            Self::Viewer => "viewer",
            Self::Operator => "operator",
            Self::Admin => "admin",
        }
    }
}
impl User {
    pub fn require(&self, minimum: Role) -> Result<&'static str> {
        if self.role < minimum {
            return Err(Code::FORBIDDEN);
        }
        Ok(self.role.label())
    }
}

pub(super) fn bearer(h: &HeaderMap) -> Option<&str> {
    h.get("authorization")?
        .to_str()
        .ok()?
        .strip_prefix("Bearer ")
}
async fn identify(a: &App, h: &HeaderMap) -> Result<User> {
    let key = bearer(h).ok_or(Code::UNAUTHORIZED)?;
    let role = if key == a.admin {
        Role::Admin
    } else if Some(key) == a.operator.as_deref() {
        Role::Operator
    } else if Some(key) == a.viewer.as_deref() {
        Role::Viewer
    } else {
        #[cfg(unix)]
        if key.starts_with("g.") {
            return google_login::identify(a, key).await;
        }
        if !key.starts_with("s.") || key.len() != 66 {
            return Err(Code::UNAUTHORIZED);
        }
        let row=a.db.query_opt("SELECT s.username FROM directory_sessions s JOIN authentication_policy p ON p.singleton AND p.revision=s.policy_revision WHERE s.digest=sha256(convert_to($1,'UTF8')) AND s.expires>now()", &[&key]).await.map_err(db_err)?.ok_or(Code::UNAUTHORIZED)?;
        let name: String = row.get(0);
        if name == LOCAL_ACCOUNT {
            return Ok(User {
                actor: LOCAL_ACCOUNT.to_owned(),
                role: Role::Admin,
            });
        }
        let directory = a.directory.as_ref().ok_or(Code::UNAUTHORIZED)?;
        let role = *directory.users.get(&name).ok_or(Code::FORBIDDEN)?;
        return Ok(User {
            actor: format!("ldap/{name}"),
            role,
        });
    };
    let policy =
        a.db.query_one(
            "SELECT totp_enabled FROM authentication_policy WHERE singleton",
            &[],
        )
        .await
        .map_err(db_err)?;
    if policy.get::<_, bool>(0) {
        return Err(Code::UNAUTHORIZED);
    }
    Ok(User {
        actor: format!("token/{}", role.label()),
        role,
    })
}

#[derive(Deserialize)]
pub struct Credentials {
    username: String,
    password: String,
    second_factor: Option<String>,
}

pub async fn login(
    State(a): Shared,
    Json(c): Json<Credentials>,
) -> Result<impl axum::response::IntoResponse> {
    let directory = a.directory.as_ref().ok_or(Code::NOT_FOUND)?;
    let name = c.username.to_ascii_lowercase();
    let role = tokio::time::timeout(Duration::from_secs(6), directory.bind(&name, &c.password))
        .await
        .map_err(|_| Code::GATEWAY_TIMEOUT)??;
    session(&a, &name, role, c.second_factor.as_deref()).await
}

async fn session(
    a: &App,
    name: &str,
    role: Role,
    factor: Option<&str>,
) -> Result<impl axum::response::IntoResponse> {
    let (provider, subject) = if name == LOCAL_ACCOUNT {
        ("local", "hwadmin")
    } else {
        ("ldap", name)
    };
    let policy =
        a.db.query_one(
            "SELECT revision,totp_enabled FROM authentication_policy WHERE singleton",
            &[],
        )
        .await
        .map_err(db_err)?;
    let revision: i64 = policy.get(0);
    let (generation, step, recovery): (Option<Vec<u8>>, Option<i64>, Option<Vec<u8>>) =
        if policy.get::<_, bool>(1) {
            #[cfg(unix)]
            {
                let proof = totp_login::prove(a, provider, subject, factor, revision).await?;
                (Some(proof.generation), proof.step, proof.recovery)
            }
            #[cfg(not(unix))]
            {
                let _ = factor;
                return Err(Code::SERVICE_UNAVAILABLE);
            }
        } else {
            (None, None, None)
        };
    let row = a.db.query_one(
        "WITH material AS (SELECT 's.'||replace(gen_random_uuid()::text||gen_random_uuid()::text,'-','') AS token)
         SELECT token,open_directory_session(sha256(convert_to(token,'UTF8')),$1,$2,$3,$4,$5,$6,$7)
         FROM material",
        &[&name, &provider, &subject, &generation, &step, &recovery, &revision],
    ).await.map_err(db_err)?;
    if !row.get::<_, bool>(1) {
        return Err(Code::UNAUTHORIZED);
    }
    let token: String = row.get(0);
    Ok((
        [("cache-control", "no-store")],
        Json(serde_json::json!({"token":token,"role":role.label()})),
    ))
}

pub async fn logout(State(a): Shared, h: HeaderMap) -> Result<Code> {
    let key = bearer(&h).ok_or(Code::UNAUTHORIZED)?;
    #[cfg(unix)]
    if key.starts_with("g.") {
        return google_login::logout(&a, key).await;
    }
    a.db.execute(
        "DELETE FROM directory_sessions WHERE digest=sha256(convert_to($1,'UTF8'))",
        &[&key],
    )
    .await
    .map_err(db_err)?;
    Ok(Code::NO_CONTENT)
}

pub async fn guard(State(a): Shared, mut req: Request, next: Next) -> Result<Response> {
    let user = identify(&a, req.headers()).await?;
    let ticket = if req.method() == axum::http::Method::POST {
        let path = req.uri().path();
        if path.len() > 256 {
            return Err(Code::URI_TOO_LONG);
        }
        Some(
            a.db.query_one(
                "INSERT INTO access_audit(actor,role,action) VALUES($1,$2,$3) RETURNING id",
                &[&user.actor, &user.role.label(), &path],
            )
            .await
            .map_err(db_err)?
            .get::<_, i64>(0),
        )
    } else {
        None
    };
    req.extensions_mut().insert(user);
    let response = next.run(req).await;
    if let Some(id) = ticket {
        let status = i32::from(response.status().as_u16());
        if a.db
            .execute(
                "UPDATE access_audit SET status=$1 WHERE id=$2",
                &[&status, &id],
            )
            .await
            .is_err()
        {
            eprintln!("audit outcome unavailable for {id}");
        }
    }
    Ok(response)
}
pub async fn authentication_options(State(a): Shared) -> Result<impl axum::response::IntoResponse> {
    let row =
        a.db.query_one(
            "SELECT totp_enabled FROM authentication_policy WHERE singleton",
            &[],
        )
        .await
        .map_err(db_err)?;
    Ok((
        [("cache-control", "no-store")],
        Json(serde_json::json!({ "totp_enabled": row.get::<_, bool>(0) })),
    ))
}

pub async fn authentication_policy(
    State(a): Shared,
    Extension(user): Extension<User>,
) -> Result<impl axum::response::IntoResponse> {
    user.require(Role::Admin)?;
    let row =
        a.db.query_one(
            "SELECT revision,google_oidc_enabled,totp_enabled FROM authentication_policy",
            &[],
        )
        .await
        .map_err(db_err)?;
    Ok((
        [("cache-control", "no-store")],
        Json(serde_json::json!({
            "revision": row.get::<_, i64>(0),
            "google_oidc_enabled": row.get::<_, bool>(1),
            "totp_enabled": row.get::<_, bool>(2)
        })),
    ))
}

#[cfg(unix)]
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AuthenticationPolicyChange {
    revision: i64,
    google_oidc_enabled: bool,
    totp_enabled: bool,
    password: String,
    second_factor: Option<String>,
}

#[cfg(unix)]
pub(super) struct VerifiedAdmin<'a> {
    pub(super) digest: [u8; 32],
    pub(super) username: &'a str,
    pub(super) provider: &'static str,
    pub(super) subject: &'a str,
    pub(super) revision: i64,
    pub(super) generation: Option<Vec<u8>>,
    pub(super) step: Option<i64>,
    pub(super) recovery: Option<Vec<u8>>,
}

#[cfg(unix)]
pub(super) async fn verify_admin<'a>(
    a: &App,
    user: &'a User,
    headers: &HeaderMap,
    password: String,
    factor: Option<&str>,
    expected: Option<i64>,
) -> Result<VerifiedAdmin<'a>> {
    use ring::digest::{digest, SHA256};

    user.require(Role::Admin)?;
    let token = bearer(headers)
        .filter(|token| token.starts_with("s."))
        .ok_or(Code::FORBIDDEN)?;
    let (provider, subject, username) = if user.actor == LOCAL_ACCOUNT {
        ("local", "hwadmin", LOCAL_ACCOUNT)
    } else if let Some(uid) = user.actor.strip_prefix("ldap/") {
        ("ldap", uid, uid)
    } else {
        return Err(Code::FORBIDDEN);
    };
    let row =
        a.db.query_one(
            "SELECT revision,totp_enabled FROM authentication_policy WHERE singleton",
            &[],
        )
        .await
        .map_err(db_err)?;
    let revision: i64 = row.get(0);
    if expected.is_some_and(|expected| expected != revision) {
        return Err(Code::CONFLICT);
    }
    if provider == "local" {
        local_password(a, password, false).await?;
    } else {
        let directory = a.directory.as_ref().ok_or(Code::FORBIDDEN)?;
        let role = tokio::time::timeout(
            Duration::from_secs(6),
            directory.bind(subject, &password),
        )
        .await
        .map_err(|_| Code::GATEWAY_TIMEOUT)??;
        if role != Role::Admin {
            return Err(Code::FORBIDDEN);
        }
    }
    let proof = if row.get::<_, bool>(1) {
        Some(
            totp_login::prove(
                a,
                provider,
                subject,
                factor,
                revision,
            )
            .await?,
        )
    } else {
        None
    };
    let (generation, step, recovery) = proof.map_or((None, None, None), |p| {
        (Some(p.generation), p.step, p.recovery)
    });
    let digest = digest(&SHA256, token.as_bytes()).as_ref().try_into().map_err(|_| Code::INTERNAL_SERVER_ERROR)?;
    Ok(VerifiedAdmin { digest, username, provider, subject, revision, generation, step, recovery })
}

#[cfg(unix)]
pub async fn change_authentication_policy(
    State(a): Shared,
    Extension(user): Extension<User>,
    h: HeaderMap,
    Json(change): Json<AuthenticationPolicyChange>,
) -> Result<impl axum::response::IntoResponse> {
    let admin = verify_admin(&a, &user, &h, change.password, change.second_factor.as_deref(), Some(change.revision)).await?;
    if change.google_oidc_enabled && a.google.is_none() {
        return Err(Code::CONFLICT);
    }
    if change.totp_enabled {
        // Keep the local recovery account and the initiating Admin usable.
        totp_login::require_enrolled(&a, "local", "hwadmin").await?;
        if admin.provider != "local" {
            totp_login::require_enrolled(&a, admin.provider, admin.subject).await?;
        }
    }
    let row =
        a.db.query_one(
            "SELECT change_authentication_policy($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)",
            &[
                &admin.digest.as_slice(),
                &admin.username,
                &admin.provider,
                &admin.subject,
                &admin.revision,
                &change.google_oidc_enabled,
                &change.totp_enabled,
                &admin.generation,
                &admin.step,
                &admin.recovery,
            ],
        )
        .await
        .map_err(db_err)?;
    let revision: i64 = row.get::<_, Option<i64>>(0).ok_or(Code::CONFLICT)?;
    Ok((
        [("cache-control", "no-store")],
        Json(serde_json::json!({
            "revision": revision,
            "google_oidc_enabled": change.google_oidc_enabled,
            "totp_enabled": change.totp_enabled
        })),
    ))
}

pub async fn audit(State(a): Shared, Extension(user): Extension<User>) -> Result<Json<Value>> {
    user.require(Role::Admin)?;
    let row=a.db.query_one("SELECT coalesce(jsonb_agg(e ORDER BY id DESC),'[]') FROM (SELECT * FROM access_audit ORDER BY id DESC LIMIT 100)e",&[]).await.map_err(db_err)?;
    Ok(Json(row.get(0)))
}

/* The slash keeps this principal outside the directory UID namespace. */
pub(super) const LOCAL_ACCOUNT: &str = "local/hwadmin";
static HASH_SLOTS: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(2);

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct LocalLogin {
    username: String,
    password: String,
    confirmation: Option<String>,
    second_factor: Option<String>,
}

pub async fn local_status(State(a): Shared) -> Result<impl axum::response::IntoResponse> {
    let setup: bool =
        a.db.query_one("SELECT NOT EXISTS (SELECT FROM local_admin)", &[])
            .await
            .map_err(db_err)?
            .get(0);
    Ok((
        [("cache-control", "no-store")],
        Json(serde_json::json!({"setup":setup})),
    ))
}

pub async fn local_login(
    State(a): Shared,
    h: HeaderMap,
    Json(c): Json<LocalLogin>,
) -> Result<impl axum::response::IntoResponse> {
    if c.username != "hwadmin" || c.password.len() > 1024 {
        return Err(Code::UNAUTHORIZED);
    }
    let setup = c.confirmation.is_some();
    if let Some(confirm) = c.confirmation {
        if bearer(&h) != Some(a.admin.as_str()) {
            return Err(Code::UNAUTHORIZED);
        }
        if confirm != c.password
            || c.password.trim().chars().count() < 15
            || c.password == a.admin
            || c.password == a.agent
        {
            return Err(Code::BAD_REQUEST);
        }
    }
    local_password(&a, c.password, setup).await?;
    session(&a, LOCAL_ACCOUNT, Role::Admin, c.second_factor.as_deref()).await
}

async fn local_password(a: &App, password: String, setup: bool) -> Result<()> {
    use ring::pbkdf2;
    use ring::rand::{SecureRandom, SystemRandom};
    use std::num::NonZeroU32;

    if password.len() > 1024 {
        return Err(Code::UNAUTHORIZED);
    }
    let permit = HASH_SLOTS
        .try_acquire()
        .map_err(|_| Code::TOO_MANY_REQUESTS)?;
    let row =
        a.db.query_opt("SELECT salt, verifier FROM local_admin", &[])
            .await
            .map_err(db_err)?;
    let (salt, expected): (Vec<u8>, Option<Vec<u8>>) = match (setup, row) {
        (true, None) => {
            let mut salt = vec![0; 16];
            SystemRandom::new()
                .fill(&mut salt)
                .map_err(|_| Code::INTERNAL_SERVER_ERROR)?;
            (salt, None)
        }
        (true, Some(_)) => return Err(Code::CONFLICT),
        (false, None) => return Err(Code::UNAUTHORIZED),
        (false, Some(row)) => (row.get(0), Some(row.get(1))),
    };
    let result: Result<_> = tokio::task::spawn_blocking(move || {
        let algo = pbkdf2::PBKDF2_HMAC_SHA256;
        let iterations = NonZeroU32::new(600_000).unwrap();
        let password = password.as_bytes();
        if let Some(expected) = expected {
            pbkdf2::verify(algo, iterations, &salt, password, &expected)
                .map_err(|_| Code::UNAUTHORIZED)?;
            Ok(None)
        } else {
            let mut hash = [0u8; 32];
            pbkdf2::derive(algo, iterations, &salt, password, &mut hash);
            Ok(Some((salt, hash)))
        }
    })
    .await
    .map_err(|_| Code::INTERNAL_SERVER_ERROR)?;
    if result.is_err() {
        tokio::time::sleep(Duration::from_secs(1)).await;
    }
    drop(permit);
    if let Some((salt, hash)) = result? {
        let inserted =
            a.db.execute(
                "INSERT INTO local_admin(salt, verifier) VALUES ($1,$2) ON CONFLICT DO NOTHING",
                &[&salt, &&hash[..]],
            )
            .await
            .map_err(db_err)?;
        if inserted != 1 {
            return Err(Code::CONFLICT);
        }
    }
    Ok(())
}
