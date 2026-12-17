use super::{Metric, Result, Snapshot};
use rustmon::bakery::Profile;
use std::{env, fs, io::Read, path::Path, sync::OnceLock, time::Duration};

static PROFILE: OnceLock<Profile> = OnceLock::new();

fn bytes(file: &Path) -> Result<Vec<u8>> {
    if !fs::symlink_metadata(file)?.is_file() {
        return Err("expected regular data file".into());
    }
    limited(fs::File::open(file)?)
}

pub(super) fn limited(input: impl Read) -> Result<Vec<u8>> {
    let mut data = Vec::new();
    input.take(4097).read_to_end(&mut data)?;
    if data.len() > 4096 {
        return Err("data exceeds 4096 bytes".into());
    }
    Ok(data)
}

// Called only during single-threaded startup, before the runtime or collectors start.
pub fn init() -> Result<()> {
    let Some(file) = env::var_os("AGENT_PROFILE") else {
        return Ok(());
    };
    let p: Profile = serde_json::from_slice(&bytes(Path::new(&file))?)?;
    if !p.valid() {
        return Err("invalid AGENT_PROFILE".into());
    }
    if !p.plugins.is_empty() && env::var_os("PLUGIN_DIR").is_none_or(|p| p.is_empty()) {
        return Err("set PLUGIN_DIR for selected plugins".into());
    }
    let interval = p.interval.to_string();
    let settings = [
        ("SITE", p.site.as_str()),
        ("MONITOR_HOST", p.host.as_str()),
        ("AGENT_MODE", p.mode.as_str()),
        ("AGENT_PROTOCOL", "2"),
        ("INTERVAL", interval.as_str()),
    ];
    for (name, value) in settings {
        if env::var_os(name).is_some_and(|v| v != value) {
            return Err(format!("profile conflicts with {name}").into());
        }
    }
    for (name, value) in settings {
        env::set_var(name, value);
    }
    PROFILE.set(p).map_err(|_| "duplicate profile".into())
}
fn read_metric(dir: &Path, name: &str) -> Result<Metric> {
    let path = dir.join(format!("metric-{name}.json"));
    let m: Metric = serde_json::from_slice(&bytes(&path)?)?;
    if m.id != format!("plugin.{name}")
        || fs::symlink_metadata(&path)?.modified()?.elapsed()? > Duration::from_secs(180)
    {
        return Err("unexpected id or expired metric".into());
    }
    Ok(m)
}
pub fn enrich(s: &mut Snapshot) {
    if let (Some(p), Some(dir)) = (PROFILE.get(), env::var_os("PLUGIN_DIR")) {
        append(s, &p.plugins, Path::new(&dir));
    }
}
fn append(s: &mut Snapshot, names: &[String], dir: &Path) {
    for name in names {
        if let Ok(m) = read_metric(dir, name) {
            s.metrics.push(m);
            if s.valid() && serde_json::to_vec(s).is_ok_and(|bytes| bytes.len() <= 16384) {
                continue;
            }
            s.metrics.pop();
        }
        // Keep built-in samples usable. A failed reader cannot signal removal.
        s.complete = false;
        eprintln!("plugin {name}: invalid, missing or expired sample");
    }
}
#[test]
fn isolate_bad_plugin() {
    let path = env::temp_dir().join(format!(
        "hwplugins-{}-{}",
        std::process::id(),
        super::buffer::now().unwrap()
    ));
    fs::create_dir(&path).unwrap();
    let file = path.join("metric-queue.json");
    fs::write(
        &file,
        br#"{"id":"plugin.queue","value":93,"unit":"percent","limits":{"warn":80,"crit":95}}"#,
    )
    .unwrap();
    let mut s = Snapshot {
        version: 2,
        site: "lab".into(),
        host: "web".into(),
        complete: true,
        metrics: vec![Metric::usage("Memory", 20.)],
    };
    append(&mut s, &["queue".into(), "absent".into()], &path);
    assert!(s.valid() && !s.complete);
    assert_eq!(s.metrics[1].state(), "WARN");
    fs::remove_file(&file).unwrap();
    fs::remove_dir(path).unwrap();
}

#[test]
fn local_profile_startup() {
    const CASE: &str = "RUSTMON_TEST_LOCAL_PROFILE";
    if let Ok(case) = env::var(CASE) {
        let result = init();
        if case == "conflict" || case == "missing_dir" {
            assert!(result.is_err());
            assert!(PROFILE.get().is_none());
            for key in ["SITE", "MONITOR_HOST", "AGENT_MODE", "AGENT_PROTOCOL"] {
                assert!(env::var_os(key).is_none());
            }
            if case == "conflict" {
                assert_eq!(env::var("INTERVAL").unwrap(), "60");
            }
        } else {
            result.unwrap();
            assert_eq!(PROFILE.get().unwrap().revision, 7);
            assert_eq!(env::var("SITE").unwrap(), "lab");
            assert_eq!(env::var("MONITOR_HOST").unwrap(), "node");
            assert_eq!(env::var("AGENT_MODE").unwrap(), case);
            assert_eq!(env::var("AGENT_PROTOCOL").unwrap(), "2");
            assert_eq!(env::var("INTERVAL").unwrap(), "30");
        }
        println!("profile case passed: {case}");
        return;
    }

    // Keep startup configuration and the OnceLock private to each child.
    let dir = env::temp_dir().join(format!("profile-test-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let file = dir.join("profile.json");
    for case in ["push", "pull", "hybrid", "conflict", "missing_dir"] {
        let mode = match case {
            "conflict" | "missing_dir" => "push",
            _ => case,
        };
        let profile = serde_json::json!({
            "version": 1, "site": "lab", "host": "node", "revision": 7,
            "plugins": ["queue"], "mode": mode, "interval": 30
        });
        fs::write(&file, profile.to_string()).unwrap();
        let mut child = std::process::Command::new(env::current_exe().unwrap());
        child.args(["--exact", "plugins::local_profile_startup", "--nocapture"]);
        child.env(CASE, case).env("AGENT_PROFILE", &file);
        for key in ["SITE", "MONITOR_HOST", "AGENT_MODE", "AGENT_PROTOCOL"] {
            child.env_remove(key);
        }
        child.env_remove("INTERVAL").env_remove("PLUGIN_DIR");
        if case != "missing_dir" {
            child.env("PLUGIN_DIR", &dir);
        }
        if case == "conflict" {
            child.env("INTERVAL", "60");
        }
        let output = child.output().unwrap();
        let stdout = String::from_utf8_lossy(&output.stdout);
        let stderr = String::from_utf8_lossy(&output.stderr);
        assert!(output.status.success(), "{case}: {stdout} {stderr}");
        assert!(stdout.contains(&format!("profile case passed: {case}")));
    }
    fs::remove_file(file).unwrap();
    fs::remove_dir(dir).unwrap();
}
