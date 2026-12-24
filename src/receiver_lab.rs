use rustmon::{
    agent_pki::Fingerprint,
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
    site: String,
    ca: PathBuf,
    ca_pin: String,
    leaf: PathBuf,
    leaf_pin: String,
}

fn default_bind() -> SocketAddr {
    SocketAddr::from(([127, 0, 0, 1], 8001))
}

fn pin(value: &str) -> Option<Fingerprint> {
    data_encoding::HEXLOWER
        .decode(value.as_bytes())
        .ok()?
        .try_into()
        .ok()
}

impl LabConfig {
    fn parse(value: &str) -> Option<Self> {
        if value.len() > 4096 {
            return None;
        }
        let config: Self = serde_json::from_str(value).ok()?;
        if !config.bind.ip().is_loopback()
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
        let db = super::ingestion::connect().await;
        db.batch_execute("SET statement_timeout = '4s'")
            .await
            .map_err(|_| std::io::Error::other("receiver database setup failed"))?;
        let receiver = AgentReceiver::new(
            ReceiverConfig {
                site: self.site,
                ca: self.ca,
                ca_pin: pin(&self.ca_pin).expect("validated CA pin"),
                leaf: self.leaf,
                leaf_pin: pin(&self.leaf_pin).expect("validated receiver pin"),
                name: self.bind.ip().to_string(),
            },
            Arc::new(db),
        )?;
        let listener = TcpListener::bind(self.bind).await?;
        println!("Agent receiver lab listening on {}", listener.local_addr()?);
        let (_stop, shutdown) = oneshot::channel();
        receiver.run(listener, shutdown).await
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
        fixture["bind"] = "::1:8002".into();
        assert!(LabConfig::parse(&fixture.to_string()).is_none());
        fixture["bind"] = "[::1]:8002".into();
        assert!(LabConfig::parse(&fixture.to_string()).is_some());
        fixture["bind"] = "0.0.0.0:8001".into();
        assert!(LabConfig::parse(&fixture.to_string()).is_none());
        fixture["bind"] = "127.0.0.1:8001".into();
        fixture["ca_pin"] = "not-a-pin".into();
        assert!(LabConfig::parse(&fixture.to_string()).is_none());
    }
}
