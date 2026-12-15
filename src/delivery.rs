//! Legacy webhook and independent Cardbook delivery leases.
use super::*;
use std::process::Stdio;
use tokio::{io::AsyncWriteExt, process::Command, time::sleep};

const CLAIM: &str = r#"
WITH candidate AS (
 SELECT notification FROM webhook_queue
 WHERE channel=$1 AND due<=now()
 ORDER BY due,notification LIMIT 1 FOR UPDATE SKIP LOCKED
), leased AS (
 UPDATE webhook_queue q SET attempts=attempts+1,due=now()+interval '30 seconds'
 FROM candidate c WHERE q.notification=c.notification
 RETURNING q.notification,q.attempts
)
SELECT l.notification,l.attempts,jsonb_build_object(
 'id',n.id,'time',n.ts,'state',n.state,'previous',n.previous,
 'site',c.site,'host',c.host,'service',c.service)
FROM leased l JOIN notifications n ON n.id=l.notification JOIN checks c ON c.id=n.check_id
"#;

fn valid(url: &str) -> bool {
    let Ok(uri) = url.parse::<axum::http::Uri>() else {
        return false;
    };
    let Some(host) = uri.host() else { return false };
    !host.is_empty()
        && !url.contains(['@', '?', '#', '{', '}', '\\'])
        && (uri.scheme_str() == Some("https")
            || (uri.scheme_str() == Some("http") && host == "127.0.0.1"))
}

pub async fn start(app: Arc<App>) {
    let mut channels = Vec::new();
    for (key, var) in [
        ("whatsapp", "WHATSAPP_URL"),
        ("telegram_chat_id", "TELEGRAM_URL"),
        ("email", "SMTP_URL"),
    ] {
        let url = std::env::var(var).unwrap_or_default();
        if url.is_empty() {
            continue;
        }
        let from = std::env::var("SMTP_FROM").unwrap_or_default();
        if key == "email" {
            assert!(
                relay(&url) && mailbox(&from),
                "invalid SMTP relay or sender"
            );
        } else {
            assert!(
                valid(&url) && !url.contains('"'),
                "invalid channel destination"
            );
        }
        channels.push(key);
        tokio::spawn(async move {
            let db = ingestion::connect().await;
            loop {
                match contact(&db, key, &url, &from).await {
                    Ok(true) => continue,
                    Ok(false) => {}
                    Err(e) => {
                        db_err(e);
                    }
                }
                sleep(Duration::from_secs(1)).await;
            }
        });
    }
    app.db.execute("INSERT INTO delivery_channels(enabled) VALUES($1) ON CONFLICT(singleton) DO UPDATE SET enabled=excluded.enabled",&[&channels]).await.expect("configure Cardbook channels");
    let url = std::env::var("WEBHOOK_URL").unwrap_or_default();
    let id = std::env::var("WEBHOOK_ID").unwrap_or_default();
    let channel = if url.is_empty() && id.is_empty() {
        None
    } else {
        assert!(
            valid(&url) && rustmon::valid_id(&id),
            "invalid webhook settings"
        );
        Some(id)
    };
    app.db.execute("INSERT INTO webhook_config(channel) VALUES($1) ON CONFLICT(singleton) DO UPDATE SET channel=excluded.channel",&[&channel]).await.expect("configure webhook");
    if let Some(key) = channel {
        tokio::spawn(async move {
            let db = ingestion::connect().await;
            loop {
                match deliver(&db, &url, &key).await {
                    Ok(true) => continue,
                    Ok(false) => {}
                    Err(e) => {
                        db_err(e);
                    }
                }
                sleep(Duration::from_secs(1)).await;
            }
        });
    }
}

fn relay(url: &str) -> bool {
    let Some((scheme, addr)) = url.split_once("://") else {
        return false;
    };
    addr.parse::<axum::http::uri::Authority>().is_ok_and(|a| {
        !addr.contains('@')
            && !a.host().is_empty()
            && (scheme == "smtps" || (scheme == "smtp" && a.host() == "127.0.0.1"))
    })
}

fn mailbox(s: &str) -> bool {
    s.len() <= 254
        && s.split_once('@')
            .is_some_and(|(l, r)| !l.is_empty() && !r.is_empty() && !r.contains('@'))
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"@._+-".contains(&b))
}

async fn transmit(key: &str, url: &str, from: &str, to: &str, id: i64, text: &str) -> Option<bool> {
    let mut cmd = Command::new("curl");
    cmd.args([
        "-q",
        "--silent",
        "--globoff",
        "--noproxy",
        "*",
        "--connect-timeout",
        "3",
        "--max-time",
        "8",
        "--output",
        "/dev/null",
        "--write-out",
        "%{response_code}",
    ]);
    let input = if key == "email" {
        if !mailbox(to) {
            return None;
        }
        cmd.args([
            "--url",
            url,
            "--mail-from",
            from,
            "--mail-rcpt",
            to,
            "--upload-file",
            "-",
        ]);
        format!("From: {from}\r\nTo: {to}\r\nSubject: HWMonitoring #{id}\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n{text}\r\n")
    } else {
        let body = if key == "whatsapp" {
            serde_json::json!({"phone":to,"message":text})
        } else {
            serde_json::json!({"chat_id":to,"text":text})
        };
        // Keep bot URLs and contact payloads out of process arguments.
        cmd.args([
            "--config",
            "-",
            "--header",
            "Content-Type: application/json",
            "--header",
            &format!("Idempotency-Key: contact-{id}"),
        ]);
        format!(
            "url = \"{url}\"\ndata-binary = {}\n",
            serde_json::to_string(&body.to_string()).ok()?
        )
    };
    let mut child = cmd
        .env_clear()
        .kill_on_drop(true)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .ok()?;
    child.stdin.take()?.write_all(input.as_bytes()).await.ok()?;
    let out = child.wait_with_output().await.ok()?;
    let code = std::str::from_utf8(&out.stdout).ok()?.parse::<u16>().ok()?;
    Some(out.status.success() && (200..300).contains(&code))
}

async fn contact(
    db: &Client,
    key: &str,
    url: &str,
    from: &str,
) -> std::result::Result<bool, tokio_postgres::Error> {
    let Some(row) = db
        .query_opt(
            r#"
    WITH leased AS (
      UPDATE contact_queue SET attempts=attempts+1,due=now()+interval '30 seconds'
      WHERE id=(SELECT id FROM contact_queue WHERE channel=$1 AND due<=now()
        ORDER BY due,id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *,contact_queue AS job
    )
    SELECT l.id,l.attempts,CASE WHEN h.status='enabled' AND b.revision=l.revision
      THEN b.contacts->l.person->>l.channel END,
      contact_message(l.job)
    FROM leased l
    JOIN host_cardbook b ON b.host_id=l.host_id JOIN monitored_hosts h ON h.id=l.host_id
    "#,
            &[&key],
        )
        .await?
    else {
        return Ok(false);
    };
    let (id, attempt, to, text): (i64, i32, Option<String>, Option<String>) =
        (row.get(0), row.get(1), row.get(2), row.get(3));
    let to = to.filter(|_| text.is_some());
    let text = text.unwrap_or_default();
    let sent = if let Some(dest) = to.as_deref().filter(|_| attempt <= 5) {
        tokio::time::timeout(
            Duration::from_secs(10),
            transmit(key, url, from, dest, id, &text),
        )
        .await
        .ok()
        .flatten()
        .unwrap_or(false)
    } else {
        false
    };
    let retry = !sent && to.is_some() && attempt < 5;
    db.execute("UPDATE contact_queue SET delivered=CASE WHEN $3 THEN now() END,
        due=CASE WHEN $4 THEN now()+interval '1 second'*power(2,attempts) END WHERE id=$1 AND attempts=$2",
        &[&id,&attempt,&sent,&retry]).await?;
    Ok(true)
}

async fn post(url: &str, key: &str, id: i64, data: Value) -> Option<i32> {
    let mut child = Command::new("curl")
        .args([
            "-q",
            "--silent",
            "--globoff",
            "--noproxy",
            "*",
            "--connect-timeout",
            "3",
            "--max-time",
            "8",
            "--output",
            "/dev/null",
            "--write-out",
            "%{http_code}",
            "--header",
            "Content-Type: application/json",
            "--header",
            &format!("Idempotency-Key: {key}-{id}"),
            "--data-binary",
            "@-",
            "--url",
            url,
        ])
        .kill_on_drop(true)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .ok()?;
    child
        .stdin
        .take()?
        .write_all(data.to_string().as_bytes())
        .await
        .ok()?;
    let out = child.wait_with_output().await.ok()?;
    if !out.status.success() {
        return None;
    }
    std::str::from_utf8(&out.stdout).ok()?.parse().ok()
}

async fn deliver(
    db: &Client,
    url: &str,
    key: &str,
) -> std::result::Result<bool, tokio_postgres::Error> {
    let Some(row) = db.query_opt(CLAIM, &[&key]).await? else {
        return Ok(false);
    };
    let (id, attempts, payload): (i64, i32, Value) = (row.get(0), row.get(1), row.get(2));
    let code = if attempts > 5 {
        0
    } else {
        tokio::time::timeout(Duration::from_secs(10), post(url, key, id, payload))
            .await
            .ok()
            .flatten()
            .unwrap_or(0)
    };
    let success = (200..300).contains(&code);
    db.execute(
        "UPDATE webhook_queue SET response=$3,
         delivered=CASE WHEN $4 THEN now() END,
         due=CASE WHEN NOT $4 AND attempts<5 THEN now()+interval '1 second' * power(2,attempts) END
         WHERE notification=$1 AND attempts=$2",
        &[&id, &attempts, &code, &success],
    )
    .await?;
    Ok(true)
}

pub async fn summary(State(a): Shared, Extension(user): Extension<User>) -> Result<Json<Value>> {
    user.require(Role::Admin)?;
    let row=a.db.query_one("SELECT jsonb_build_object('channel',c.channel,
        'pending',count(q.notification) FILTER(WHERE due IS NOT NULL),
        'sent',count(delivered),'failed',count(q.notification) FILTER(WHERE delivered IS NULL AND due IS NULL))
        FROM webhook_config c LEFT JOIN webhook_queue q ON q.channel=c.channel GROUP BY c.channel",&[]).await.map_err(db_err)?;
    Ok(Json(row.get(0)))
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn destination() {
        assert!(relay("smtps://mail.example.invalid:465"));
        assert!(!relay("smtp://mail.example.invalid"));
        assert!(!mailbox("a@example.invalid\r\nBcc: b@example.invalid"));
        assert!(valid("http://127.0.0.1:9090/hook"));
        assert!(valid("https://example.invalid/alerts"));
        for url in [
            "http://example.invalid",
            "https://user@example.invalid",
            "https://example.invalid/?a=b",
            "file:///tmp/no",
        ] {
            assert!(!valid(url));
        }
    }
}
