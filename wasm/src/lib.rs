//! Telephony-only unified-log reader for Unidentified (GPL-3.0-or-later).
//!
//! Wraps mandiant/macos-UnifiedLogs so `www/index.html` can read the `system_logs.logarchive/*.tracev3` files of an
//! iPhone sysdiagnose in the browser. Format strings live in the archive's `dsc/` (~190 MB) and `UUIDText` (~160 MB)
//! files, far too much for a phone's browser tab, so this reader resolves none of them: for every entry of CommCenter's
//! user id whose subsystem is `com.apple.telephony.*` or CommCenter's own, or whose category starts with `ARI`/`QMI`, it
//! emits the entry's *raw items* instead — the dynamic strings (which carry CommCenter's `cellMonitorUpdate:<…>`
//! text) and the binary blobs (the ARI/QMI baseband packets that the Baseband for iOS profile makes public).
//!
//! Output is NDJSON, one object per entry: `{"ct":<Mach continuous time, ns>,"b":"<boot UUID>","p":process,
//! "s":subsystem,"c":category,"m":"<string items joined by space>","d":["<base64 blob>", …]}`. Wall-clock time is
//! *not* resolved here: in a sysdiagnose tarball the `timesync/` files come after the tracev3 files, so the caller
//! streams tracev3 files through `ul_parse` as they arrive, feeds the timesync files with `ul_add_timesync`, fetches
//! the parsed table with `ul_timesync_json` and applies the (simple) conversion itself — see `resolve_wall_ms`.

use std::cell::RefCell;
use std::collections::HashMap;
use std::ops::ControlFlow;
use std::path::PathBuf;
use std::rc::Rc;

use base64::{engine::general_purpose::STANDARD as B64, Engine as _};
use macos_unifiedlogs::cache::{StringCatalog, StringStorage};
use macos_unifiedlogs::chunks::firehose::item::{fill_private_data, parse_items_data, RawItemValue};
use macos_unifiedlogs::filesystem::InMemoryProvider;
use macos_unifiedlogs::log_entry::{ItemsData, LogEntry};
use macos_unifiedlogs::timesync::{parse_timesync_file, RawTimesyncBoot, TimestampResolver};
use macos_unifiedlogs::tracev3::{visit_tracev3, OversizeCache};
use uuid::Uuid;

/// Everything that persists across tracev3 files: timesync records, the oversize cache (large messages are stored
/// in separate chunks, occasionally in a different file) and the (empty) string storage.
pub struct Engine {
    pub boots: Vec<RawTimesyncBoot>,
    /// Always empty: with no timesync data the parser reports the raw continuous time unchanged.
    resolver: TimestampResolver,
    oversize: OversizeCache<'static>,
    storage: StringStorage<InMemoryProvider>,
    pub entries_seen: u64,
    pub entries_kept: u64,
    /// Output of all files so far.
    given: usize,
    /// Bytes of the last tracev3 file that could not be read (damaged, or over a limit). 0 = read to its end.
    pub unread: usize,
}

impl Default for Engine {
    fn default() -> Self {
        Self::new()
    }
}

impl Engine {
    pub fn new() -> Self {
        Engine {
            boots: Vec::new(),
            resolver: TimestampResolver::new(HashMap::new()),
            oversize: OversizeCache::new(),
            storage: StringStorage::new(InMemoryProvider::default()),
            entries_seen: 0,
            entries_kept: 0,
            given: 0,
            unread: 0,
        }
    }

    /// Feed one `timesync/*.timesync` file. Returns the number of boot records known so far.
    pub fn add_timesync(&mut self, data: &[u8]) -> usize {
        if let Ok((_, boots)) = parse_timesync_file(data) {
            self.boots.extend(boots.into_values());
        }
        self.boots.len()
    }

    /// The parsed timesync table as JSON (`[{boot_uuid, timebase_numerator, timebase_denominator, boot_time, records:[{kernel_time, walltime}]}]`).
    pub fn timesync_json(&self) -> String {
        serde_json::to_string(&self.boots).unwrap_or_else(|_| "[]".to_string())
    }

    /// Continuous time → wall-clock milliseconds since the epoch (same arithmetic as the parser's TimestampResolver;
    /// the JavaScript side carries an identical copy). None when the boot is unknown.
    pub fn resolve_wall_ms(&self, boot_uuid: &Uuid, ct: f64) -> Option<f64> {
        let boot = self.boots.iter().find(|b| &b.boot_uuid == boot_uuid)?;
        let adj = if boot.timebase_numerator == 125 && boot.timebase_denominator == 3 { 125.0 / 3.0 } else { 1.0 };
        let (mut kt, mut wt) = (0u64, boot.boot_time);
        for r in &boot.records {
            if (r.kernel_time as f64) > ct {
                break;
            }
            kt = r.kernel_time;
            wt = r.walltime;
        }
        Some(((ct - kt as f64) * adj + wt as f64) / 1_000_000.0)
    }

    /// Parse one tracev3 file and return the telephony entries as NDJSON.
    pub fn parse_tracev3(&mut self, data: &[u8], name: &str) -> String {
        let resolver = &self.resolver;
        let catalog = StringCatalog::new(&self.storage);
        let mut out = String::new();
        let mut seen = 0u64;
        let mut kept = 0u64;
        let room = MAX_OUT.min(MAX_ALL_OUT.saturating_sub(self.given));
        self.oversize.lost.set(0);
        let flow = visit_tracev3(data, resolver, &catalog, &self.oversize, Rc::new(PathBuf::from(name)), |e: LogEntry| {
            seen += 1;
            if !wanted(&e) {
                return ControlFlow::Continue(());
            }
            if out.len() > room {
                return ControlFlow::Break(());
            }
            kept += 1;
            emit(&e, &mut out);
            ControlFlow::Continue(())
        });
        self.unread = self.oversize.lost.get().max(usize::from(flow.is_break()));
        self.entries_seen += seen;
        self.entries_kept += kept;
        self.given = self.given.saturating_add(out.len());
        out
    }
}

/// CommCenter's user, `_wireless`. The system notes the user of the process that writes an entry; an installed app runs
/// as 501 and cannot choose another, while subsystem and category are whatever text the app likes.
const WIRELESS_UID: u32 = 25;

/// Most output of one file. A small file can name the same large message any number of times.
const MAX_OUT: usize = 64 << 20;
/// Most output of all files together; a real capture gives up to 32 MB.
const MAX_ALL_OUT: usize = 512 << 20;

fn wanted(e: &LogEntry) -> bool {
    if e.euid != WIRELESS_UID {
        return false;
    }
    // Process names live in the UUIDText files we do not load, so match on user, subsystem and category. CommCenter logs
    // under com.apple.CommCenter (cellMonitorUpdate, cellChanged, signal replies) and com.apple.telephony.* (ARI/QMI).
    let sub = e.subsystem.unwrap_or("");
    let cat = e.category.unwrap_or("");
    sub.starts_with("com.apple.telephony") || sub.starts_with("com.apple.CommCenter") || sub.starts_with("com.apple.CoreTelephony")
        || cat.starts_with("ARI") || cat.starts_with("QMI")
}

fn emit(e: &LogEntry, out: &mut String) {
    let mut texts: Vec<String> = Vec::new();
    let mut blobs: Vec<String> = Vec::new();
    match e.items() {
        ItemsData::Regular { data, flags, private_data_context, .. } => {
            let (mut items, remaining) = match parse_items_data(data, *flags) {
                Ok((remaining, d)) => (d.items, remaining),
                Err(_) => (Vec::new(), &[][..]),
            };
            if let Some(ctx) = private_data_context {
                fill_private_data(&mut items, ctx.private_data, ctx.private_strings_offset, ctx.private_data_virtual_offset);
            } else if !remaining.is_empty() {
                fill_private_data(&mut items, remaining, 0, 0);
            }
            for it in &items {
                match it.value {
                    RawItemValue::Str(s) => texts.push(s.to_string()),
                    RawItemValue::Bytes(b) => blobs.push(B64.encode(b)),
                    RawItemValue::I64(n) => texts.push(n.to_string()),
                    RawItemValue::U64(n) => texts.push(n.to_string()),
                    RawItemValue::Private { .. } => texts.push("<private>".to_string()),
                    _ => {}
                }
            }
        }
        ItemsData::Simpledump { message, .. } => texts.push((*message).to_string()),
        _ => {}
    }
    let process = e.process.map(|p| p.rsplit('/').next().unwrap_or(p)).unwrap_or("");
    let obj = serde_json::json!({
        "ct": e.time,
        "b": e.boot_uuid.to_string(),
        "p": process,
        "s": e.subsystem.unwrap_or(""),
        "c": e.category.unwrap_or(""),
        "m": texts.join(" "),
        "d": blobs,
    });
    out.push_str(&obj.to_string());
    out.push('\n');
}

// ------------------------------------------------------------------ C ABI for the browser (no wasm-bindgen needed)

thread_local! {
    static ENGINE: RefCell<Engine> = RefCell::new(Engine::new());
    static OUT: RefCell<Vec<u8>> = const { RefCell::new(Vec::new()) };
}

/// Allocate `len` bytes the caller fills in (release with `ul_free`).
#[no_mangle]
pub extern "C" fn ul_alloc(len: usize) -> *mut u8 {
    let mut v: Vec<u8> = Vec::with_capacity(len.max(1));
    let p = v.as_mut_ptr();
    std::mem::forget(v);
    p
}

/// Release a buffer from `ul_alloc`.
///
/// # Safety
/// `ptr`/`len` must come from `ul_alloc(len)`.
#[no_mangle]
pub unsafe extern "C" fn ul_free(ptr: *mut u8, len: usize) {
    drop(Vec::from_raw_parts(ptr, len.max(1), len.max(1)));
}

/// Forget everything (timesync, oversize cache, counters).
#[no_mangle]
pub extern "C" fn ul_reset() {
    ENGINE.with(|e| *e.borrow_mut() = Engine::new());
}

/// Feed a timesync file; returns the number of boots known.
///
/// # Safety
/// `ptr`/`len` must describe readable memory.
#[no_mangle]
pub unsafe extern "C" fn ul_add_timesync(ptr: *const u8, len: usize) -> u32 {
    let data = std::slice::from_raw_parts(ptr, len);
    ENGINE.with(|e| e.borrow_mut().add_timesync(data) as u32)
}

/// Parse a tracev3 file; the NDJSON result is readable at the returned pointer for `ul_out_len()` bytes until the
/// next call.
///
/// # Safety
/// `ptr`/`len` and `name_ptr`/`name_len` must describe readable memory; the name must be UTF-8.
#[no_mangle]
pub unsafe extern "C" fn ul_parse(ptr: *const u8, len: usize, name_ptr: *const u8, name_len: usize) -> *const u8 {
    let data = std::slice::from_raw_parts(ptr, len);
    let name = std::str::from_utf8(std::slice::from_raw_parts(name_ptr, name_len)).unwrap_or("tracev3");
    let s = ENGINE.with(|e| e.borrow_mut().parse_tracev3(data, name));
    OUT.with(|o| {
        let mut o = o.borrow_mut();
        *o = s.into_bytes();
        o.as_ptr()
    })
}

/// Bytes of the file last given to `ul_parse` that could not be read: 0 when it was read to its end.
#[no_mangle]
pub extern "C" fn ul_unread() -> usize {
    ENGINE.with(|e| e.borrow().unread)
}

/// The parsed timesync table as JSON (pointer valid for `ul_out_len()` bytes until the next call).
#[no_mangle]
pub extern "C" fn ul_timesync_json() -> *const u8 {
    let s = ENGINE.with(|e| e.borrow().timesync_json());
    OUT.with(|o| {
        let mut o = o.borrow_mut();
        *o = s.into_bytes();
        o.as_ptr()
    })
}

#[no_mangle]
pub extern "C" fn ul_out_len() -> usize {
    OUT.with(|o| o.borrow().len())
}

#[no_mangle]
pub extern "C" fn ul_entries_seen() -> u64 {
    ENGINE.with(|e| e.borrow().entries_seen)
}

#[no_mangle]
pub extern "C" fn ul_entries_kept() -> u64 {
    ENGINE.with(|e| e.borrow().entries_kept)
}
