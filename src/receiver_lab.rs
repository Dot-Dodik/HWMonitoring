use super::{db_err, Code, Role, Shared, User};
use axum::{
    extract::{Path, State},
    response::IntoResponse,
    Extension, Json,
};
use rustmon::{
    agent_pki::Fingerprint,
    agent_pull::PullNetworkPolicy,
    agent_receiver::{AgentReceiver, ReceiverConfig},
};
use serde::Deserialize;
use std::{net::SocketAddr, path::PathBuf, sync::Arc};
use tokio::{net::TcpListener, sync::oneshot};

const CONFIG_ENV: &str = "HWMON_AGENT_RECEIVER_LAB";

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct LabConfig {
    #[serde(default = "default_bind")]
    bind: SocketAddr,
    #[serde(default)]
    published_ip: Option<std::net::Ipv4Addr>,
    #[serde(default)]
    private_cidrs: Vec<String>,
    site: String,
    ca: PathBuf,
    ca_pin: String,
    leaf: PathBuf,
    leaf_pin: String,
}

fn default_bind() -> SocketAddr {
    SocketAddr::from(([127, 0, 0, 1], 8001))
}

pub(super) fn pin(value: &str) -> Option<Fingerprint> {
    data_encoding::HEXLOWER
        .decode(value.as_bytes())
        .ok()?
        .try_into()
        .ok()
}

pub(super) struct EnrollmentSite {
    site: String,
    pin: Fingerprint,
    receiver: SocketAddr,
    receiver_pin: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct EnrollmentRequest {
    revision: i64,
    ttl_seconds: i32,
}

pub(super) async fn enrollment_status(
    State(app): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
) -> super::Result<impl IntoResponse> {
    user.require(Role::Operator)?;
    let site = app.enrollment.as_ref().ok_or(Code::NOT_FOUND)?;
    let row = app
        .db
        .query_opt(
            "SELECT h.revision,
                    CASE
                        WHEN h.status<>'enabled' OR h.mode NOT IN ('pull','hybrid') THEN 'disabled'
                        WHEN r.revoked_at IS NOT NULL THEN 'revoked'
                        WHEN r.agent_uuid IS NOT NULL
                             AND (r.site,r.host,r.host_revision,r.ca_pin)
                                 IS DISTINCT FROM (h.site,h.host,h.revision,$3::bytea) THEN 'stale'
                        WHEN r.agent_uuid IS NOT NULL THEN 'registered'
                        WHEN EXISTS (
                            SELECT 1 FROM agent_enrollments e
                            WHERE e.host_id=h.id AND e.host_revision=h.revision
                              AND e.site=h.site AND e.host=h.host AND e.ca_pin=$3
                              AND e.expires_at>clock_timestamp()
                        ) THEN 'pending'
                        ELSE 'unregistered'
                    END,
                    r.agent_uuid::text,encode(r.leaf_pin,'hex'),r.certificate_der,
                    CASE WHEN h.mode='pull' AND h.dynamic_pull_endpoint IS NOT NULL
                              AND r.host_revision<h.revision AND r.site=h.site
                              AND r.host=h.host AND r.ca_pin=$3
                         THEN r.host_revision END
             FROM monitored_hosts h LEFT JOIN agent_registrations r ON r.host_id=h.id
             WHERE h.id=$1 AND h.site=$2",
            &[&id, &site.site, &site.pin.as_slice()],
        )
        .await
        .map_err(db_err)?
        .ok_or(Code::NOT_FOUND)?;

    let mut status: &str = row.get(1);
    let mut expires_at = None;
    if status == "registered" {
        let certificate: &[u8] = row.get(4);
        match x509_parser::parse_x509_certificate(certificate) {
            Ok(([], leaf)) => {
                expires_at = Some(leaf.validity().not_after.timestamp());
                if !leaf.validity().is_valid() {
                    status = "invalid";
                }
            }
            _ => status = "invalid",
        }
    }
    let mut data = serde_json::json!({"status": status, "expires_at": expires_at});
    if user.require(Role::Admin).is_ok() {
        if status == "stale" {
            data["stale_revision"] = serde_json::json!(row.get::<_, Option<i64>>(5));
        }
        data["receiver"] = serde_json::json!(site.receiver.to_string());
        data["receiver_pin"] = serde_json::json!(site.receiver_pin);
        data["revision"] = serde_json::json!(row.get::<_, i64>(0));
        data["uuid"] = serde_json::json!(row.get::<_, Option<&str>>(2));
        data["leaf_pin"] = serde_json::json!(row.get::<_, Option<&str>>(3));
    }
    Ok(([("cache-control", "no-store")], Json(data)))
}

pub(super) async fn issue_enrollment(
    State(app): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
    Json(input): Json<EnrollmentRequest>,
) -> super::Result<impl IntoResponse> {
    user.require(Role::Admin)?;
    let site = app.enrollment.as_ref().ok_or(Code::NOT_FOUND)?;
    if id <= 0 || input.revision <= 0 || !(1..=900).contains(&input.ttl_seconds) {
        return Err(Code::BAD_REQUEST);
    }

    // Lock the exact host row before invoking the shared staging transaction.
    let token = app
        .db
        .query_opt(
            "WITH target AS MATERIALIZED (
                SELECT site, host, revision FROM monitored_hosts
                WHERE id=$1 AND revision=$2 AND site=$3 FOR UPDATE
             )
             SELECT stage_agent_enrollment(site,host,revision,$4,$5) FROM target",
            &[
                &id,
                &input.revision,
                &site.site,
                &site.pin.as_slice(),
                &input.ttl_seconds,
            ],
        )
        .await
        .map_err(db_err)?
        .and_then(|row| row.get::<_, Option<String>>(0))
        .ok_or(Code::CONFLICT)?;

    Ok((
        [("cache-control", "no-store")],
        Json(serde_json::json!({"token": token, "ttl_seconds": input.ttl_seconds})),
    ))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct RevokeRequest {
    revision: i64,
    stale_revision: Option<i64>,
    leaf_pin: String,
}

pub(super) async fn revoke_enrollment(
    State(app): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
    Json(input): Json<RevokeRequest>,
) -> super::Result<Code> {
    user.require(Role::Admin)?;
    let site = app.enrollment.as_ref().ok_or(Code::NOT_FOUND)?;
    let leaf_pin = pin(&input.leaf_pin).ok_or(Code::BAD_REQUEST)?;
    if id <= 0 || input.revision <= 0 {
        return Err(Code::BAD_REQUEST);
    }
    let changed = app
        .db
        .execute(
            "WITH target AS MATERIALIZED (
                SELECT id,host,mode,status,dynamic_pull_endpoint FROM monitored_hosts
                WHERE id=$1 AND revision=$2 AND site=$3 FOR UPDATE
             )
             UPDATE agent_registrations r
             SET revoked_at=clock_timestamp(),revoked_by=$6
             FROM target t
             WHERE r.host_id=t.id AND r.host=t.host
               AND (($7::bigint IS NULL AND r.host_revision=$2)
                    OR (r.host_revision=$7 AND $7<$2 AND t.status='enabled'
                        AND t.mode='pull' AND t.dynamic_pull_endpoint IS NOT NULL))
               AND r.site=$3 AND r.ca_pin=$4 AND r.leaf_pin=$5
               AND r.revoked_at IS NULL",
            &[
                &id,
                &input.revision,
                &site.site,
                &site.pin.as_slice(),
                &leaf_pin.as_slice(),
                &user.actor,
                &input.stale_revision,
            ],
        )
        .await
        .map_err(db_err)?;
    if changed != 1 {
        return Err(Code::CONFLICT);
    }
    Ok(Code::NO_CONTENT)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct RecoverRequest {
    revision: i64,
    leaf_pin: String,
    ttl_seconds: i32,
}

pub(super) async fn recover_enrollment(
    State(app): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
    Json(input): Json<RecoverRequest>,
) -> super::Result<impl IntoResponse> {
    user.require(Role::Admin)?;
    let site = app.enrollment.as_ref().ok_or(Code::NOT_FOUND)?;
    let leaf_pin = pin(&input.leaf_pin).ok_or(Code::BAD_REQUEST)?;
    if id <= 0 || input.revision <= 0 || !(1..=900).contains(&input.ttl_seconds) {
        return Err(Code::BAD_REQUEST);
    }
    let token = app
        .db
        .query_one(
            "SELECT recover_agent_enrollment($1,$2,$3,$4,$5,$6,$7)",
            &[
                &id,
                &site.site,
                &input.revision,
                &site.pin.as_slice(),
                &leaf_pin.as_slice(),
                &input.ttl_seconds,
                &user.actor,
            ],
        )
        .await
        .map_err(db_err)?
        .get::<_, Option<String>>(0)
        .ok_or(Code::CONFLICT)?;
    Ok((
        [("cache-control", "no-store")],
        Json(serde_json::json!({"token": token, "ttl_seconds": input.ttl_seconds})),
    ))
}

impl LabConfig {
    pub(super) fn enrollment_site(&self) -> EnrollmentSite {
        let mut receiver = self.bind;
        if let Some(ip) = self.published_ip {
            receiver.set_ip(ip.into());
        }
        EnrollmentSite {
            receiver,
            receiver_pin: self.leaf_pin.clone(),
            site: self.site.clone(),
            pin: pin(&self.ca_pin).expect("validated CA pin"),
        }
    }

    fn parse(value: &str) -> Option<Self> {
        if value.len() > 4096 {
            return None;
        }
        let config: Self = serde_json::from_str(value).ok()?;
        if !config.valid_bind()
            || !rustmon::valid_id(&config.site)
            || !config.ca.is_absolute()
            || !config.leaf.is_absolute()
        {
            return None;
        }
        pin(&config.ca_pin)?;
        pin(&config.leaf_pin)?;
        Some(config)
    }

    fn private_policy(&self) -> Option<PullNetworkPolicy> {
        if self.private_cidrs.is_empty() || self.bind.ip().is_loopback() {
            return None;
        }
        PullNetworkPolicy::parse(&self.private_cidrs, &[self.bind.port()])
            .filter(|policy| policy.allows(self.bind))
    }

    fn valid_bind(&self) -> bool {
        if let Some(ip) = self.published_ip {
            if !ip.is_private() || self.private_cidrs.is_empty() {
                return false;
            }
        }
        if self.private_cidrs.is_empty() {
            self.bind.ip().is_loopback()
        } else {
            self.private_policy().is_some()
        }
    }

    pub(super) fn load(role: &str) -> Option<Self> {
        let value = std::env::var_os(CONFIG_ENV)?;
        assert_ne!(role, "worker", "agent receiver requires an API server");
        Some(
            value
                .to_str()
                .and_then(Self::parse)
                .expect("invalid HWMON_AGENT_RECEIVER_LAB configuration"),
        )
    }

    pub(super) async fn run(self) -> std::io::Result<()> {
        let policy = self.private_policy();
        let db = super::ingestion::connect().await;
        db.batch_execute("SET statement_timeout = '4s'")
            .await
            .map_err(|_| std::io::Error::other("receiver database setup failed"))?;
        let name = self
            .published_ip
            .map_or_else(|| self.bind.ip().to_string(), |ip| ip.to_string());
        let receiver = AgentReceiver::new(
            ReceiverConfig {
                site: self.site,
                ca: self.ca,
                ca_pin: pin(&self.ca_pin).expect("validated CA pin"),
                leaf: self.leaf,
                leaf_pin: pin(&self.leaf_pin).expect("validated receiver pin"),
                name,
            },
            Arc::new(db),
        )?;
        let listener = TcpListener::bind(self.bind).await?;
        println!("Agent receiver lab listening on {}", listener.local_addr()?);
        let (_stop, shutdown) = oneshot::channel();
        match (policy, self.published_ip) {
            (Some(policy), Some(ip)) => {
                receiver.run_published(listener, shutdown, policy, ip).await
            }
            (Some(policy), None) => receiver.run_private(listener, shutdown, policy).await,
            (None, _) => receiver.run(listener, shutdown).await,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn receiver_accepts_only_explicit_loopback_and_valid_pins() {
        let mut fixture = serde_json::json!({
            "site": "lab",
            "ca": "/tmp/agent-lab/ca",
            "leaf": "/tmp/agent-lab/receiver",
            "ca_pin": "ab".repeat(32),
            "leaf_pin": "cd".repeat(32)
        });
        let config = LabConfig::parse(&fixture.to_string()).unwrap();
        assert_eq!(config.bind, default_bind());
        let site = config.enrollment_site();
        assert_eq!(site.receiver, default_bind());
        assert_eq!(site.receiver_pin, "cd".repeat(32));
        fixture["bind"] = "::1:8002".into();
        assert!(LabConfig::parse(&fixture.to_string()).is_none());
        fixture["bind"] = "[::1]:8002".into();
        assert!(LabConfig::parse(&fixture.to_string()).is_some());
        fixture["bind"] = "0.0.0.0:8001".into();
        assert!(LabConfig::parse(&fixture.to_string()).is_none());
        fixture["bind"] = "192.168.250.20:8001".into();
        assert!(LabConfig::parse(&fixture.to_string()).is_none());
        fixture["private_cidrs"] = serde_json::json!(["192.168.250.20/32", "192.168.250.10/32"]);
        assert!(LabConfig::parse(&fixture.to_string()).is_some());
        fixture["published_ip"] = "10.73.0.20".into();
        let config = LabConfig::parse(&fixture.to_string()).unwrap();
        let site = config.enrollment_site();
        assert_eq!(site.receiver.to_string(), "10.73.0.20:8001");
        assert_eq!(config.bind.to_string(), "192.168.250.20:8001");
        fixture["published_ip"] = serde_json::Value::Null;
        fixture["bind"] = "192.168.250.21:8001".into();
        assert!(LabConfig::parse(&fixture.to_string()).is_none());
        fixture["bind"] = "0.0.0.0:8001".into();
        assert!(LabConfig::parse(&fixture.to_string()).is_none());
        fixture["bind"] = "192.168.250.20:0".into();
        assert!(LabConfig::parse(&fixture.to_string()).is_none());
        fixture["bind"] = "127.0.0.1:8001".into();
        fixture["private_cidrs"] = serde_json::json!([]);
        fixture["ca_pin"] = "not-a-pin".into();
        assert!(LabConfig::parse(&fixture.to_string()).is_none());
    }
}
