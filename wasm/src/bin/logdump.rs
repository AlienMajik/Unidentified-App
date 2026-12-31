//! Native test driver: `logdump <system_logs.logarchive>` prints the same NDJSON the browser build produces.
use std::fs;
use std::path::Path;
use unidentified_unifiedlog::Engine;

fn main() {
    let dir = std::env::args().nth(1).expect("usage: logdump <system_logs.logarchive dir>");
    let root = Path::new(&dir);
    let mut eng = Engine::new();
    if let Ok(rd) = fs::read_dir(root.join("timesync")) {
        for f in rd.flatten() {
            if let Ok(b) = fs::read(f.path()) {
                eng.add_timesync(&b);
            }
        }
    }
    let mut files = Vec::new();
    collect(root, &mut files);
    files.sort();
    for p in files {
        let data = fs::read(&p).unwrap_or_default();
        let out = eng.parse_tracev3(&data, &p.to_string_lossy());
        // add a wall-clock "t" (ms) to every line, the way the browser does it from the timesync table
        for line in out.lines() {
            let mut v: serde_json::Value = match serde_json::from_str(line) { Ok(v) => v, Err(_) => continue };
            let ct = v["ct"].as_f64().unwrap_or(0.0);
            let boot = v["b"].as_str().and_then(|s| s.parse::<uuid::Uuid>().ok());
            let t = boot.and_then(|b| eng.resolve_wall_ms(&b, ct));
            v["t"] = match t { Some(t) => serde_json::json!(t.round()), None => serde_json::Value::Null };
            println!("{v}");
        }
    }
    eprintln!("entries seen: {}, kept: {}", eng.entries_seen, eng.entries_kept);
}

fn collect(dir: &Path, out: &mut Vec<std::path::PathBuf>) {
    if let Ok(rd) = fs::read_dir(dir) {
        for f in rd.flatten() {
            let p = f.path();
            if p.is_dir() {
                collect(&p, out);
            } else if p.extension().is_some_and(|x| x == "tracev3") {
                out.push(p);
            }
        }
    }
}
