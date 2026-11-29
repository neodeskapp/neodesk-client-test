//! Add a computer and quick support, the client half.
//!
//! An invite reaches the client as the name of the downloaded file
//! (Windows), as a `neodesk://join|support/...` link, as
//! `--join <link or code>` on the command line, or typed into the first
//! start screen. A join code makes this client a member of the server for
//! good (see [`join`]). A support code starts quick support mode: one
//! session, incoming only, nothing installed, with its own config folder and
//! its own IPC names, so an installed NeoDesk on the same computer is left
//! alone (see [`support`]).
//!
//! The UI reads [`state_json`] and calls [`redeem_join`], [`redeem_support`],
//! [`consent`] and [`end_support`]. In quick support a supporter's session
//! gets only what the person allowed ([`quick_support_allows`]), and the
//! files they send or take show in the state as it happens.

// Only the Flutter FFI calls the UI part of this module.
#![cfg_attr(not(feature = "flutter"), allow(dead_code))]

mod caller;
#[cfg_attr(not(windows), allow(dead_code))]
mod cli_output;
mod device_key;
mod feedback;
mod grants;
mod http;
pub(crate) mod install_file;
mod join;
mod link;
pub mod companion;
pub(crate) mod companion_policy;
mod support;
pub(crate) mod unattended;

pub use caller::{caller_check_of, CallerCheck, Helper};
pub use unattended::Unattended;

use std::{
    sync::{
        atomic::{AtomicBool, AtomicI64, Ordering},
        mpsc, Arc, Mutex,
    },
    time::Duration,
};

use hbb_common::{
    config::{self, Config},
    log, password_security,
};
use serde::Serialize;
use serde_json::{json, Value};

use crate::core_main::CoreMainAction;
pub use grants::Grants;
pub use http::OnboardError;
pub use join::{DeviceIdentity, Joined, ServerSettings};
pub use link::{Console, Invite, Kind};

/// Inherited by the processes a quick support process starts (connection
/// manager and the like), so they run in the same mode.
const QUICK_SUPPORT_ENV: &str = "NEODESK_QUICK_SUPPORT";
/// Names the config folder and the windows of quick support mode.
const QUICK_SUPPORT_APP_NAME: &str = "NeoDesk Quick Support";
/// Set once a quick support config folder has an ID of its own.
const OPTION_OWN_ID: &str = "neodesk-quick-support-id";
/// Config option with the console a join came from; a bare code goes there.
const OPTION_CONSOLE: &str = "neodesk-console";
/// How long after the last input event a supporter counts as using the computer.
const INPUT_ACTIVE_FOR_MS: i64 = 2_000;
/// The chat lines the state keeps.
const CHAT_LINES_KEPT: usize = 200;
/// The file lines the state keeps.
const FILE_LINES_KEPT: usize = 200;

static QUICK_SUPPORT: AtomicBool = AtomicBool::new(false);
static LAST_INPUT_MS: AtomicI64 = AtomicI64::new(0);
/// The offer to keep the app runs its install (A277).
static COMPANION_INSTALLING: AtomicBool = AtomicBool::new(false);
/// The client's own name, before quick support mode renames the app.
static FULL_APP_NAME: std::sync::OnceLock<String> = std::sync::OnceLock::new();
/// The argument the offer's install starts this program with.
const INSTALL_COMPANION_ARG: &str = "--install-companion";
/// The same argument of a version before the rename.
const INSTALL_COMPANION_ARG_OLD: &str = "--install-receiver";

/// Where onboarding stands, as the UI shows it. The names are the ones of
/// the UI's `OnboardingPhase`.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Phase {
    #[default]
    NotSetUp,
    Joining,
    Joined,
    JoinFailed,
    SupportWaiting,
    SupportConsent,
    SupportConnecting,
    SupportInSession,
    SupportEnded,
    SupportExpired,
}

/// The state the UI reads.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct State {
    pub phase: Phase,
    /// The console's host.
    pub server: Option<String>,
    pub supporter_name: Option<String>,
    pub company: Option<String>,
    /// An [`OnboardError::code`], or "declined".
    pub error: Option<String>,
    /// The error in plain words, with the server's reason when it gave one.
    pub error_text: Option<String>,
    /// The server's own words when it refused this computer.
    pub error_reason: Option<String>,
    /// While joining: 0 checks the invite, 1 takes over the settings, 2 hands
    /// the device token to the service.
    pub join_step: u8,
    /// After a join: this computer's ID, and the name and folder the invite
    /// gave it.
    pub device_id: Option<String>,
    pub device_name: Option<String>,
    pub folder_id: Option<i64>,
    /// The link or code being redeemed, for Try again.
    pub link: Option<String>,
    /// The quick support file this app was started from (Windows).
    pub file_name: Option<String>,
    /// The chat with the supporter in a quick support session, oldest first.
    pub messages: Vec<ChatLine>,
    /// While the supporter's connection waits for the person to accept in
    /// the connection manager: the name it gave. The quick support window
    /// then says so instead of "has not connected yet".
    pub asking: Option<String>,
    /// What the supporter sent to this computer or took from it in a quick
    /// support session, oldest first.
    pub files: Vec<FileLine>,
    /// When the supporter's first session in this quick support began, and
    /// when quick support ended after it. Milliseconds since 1970.
    pub session_started: Option<i64>,
    pub session_ended: Option<i64>,
    /// The console's feedback questions for the end screen, empty when it
    /// asks none (see [`feedback`]).
    pub feedback: Vec<Value>,
    /// "sending", "sent" or "failed" once the person sent their answers.
    pub feedback_state: Option<String>,
}

/// A file transfer of a quick support session, as it started.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FileLine {
    /// The supporter sent it to this computer; otherwise they took it.
    pub to_this_computer: bool,
    /// The file or folder on this computer.
    pub path: String,
    /// The file's name when it is one file, else empty.
    pub name: String,
    pub count: usize,
    /// Bytes in all.
    pub size: i64,
    /// Milliseconds since 1970.
    pub time: i64,
}

impl FileLine {
    fn of(to_this_computer: bool, path: &str, files: &[(String, i64)]) -> Self {
        let name = match files {
            [(name, _)] if !name.is_empty() => name.clone(),
            [_] => path
                .rsplit(['/', '\\'])
                .find(|part| !part.is_empty())
                .unwrap_or_default()
                .to_owned(),
            _ => String::new(),
        };
        Self {
            to_this_computer,
            path: path.to_owned(),
            name,
            count: files.len(),
            size: files.iter().map(|(_, size)| (*size).max(0)).sum(),
            time: hbb_common::get_time(),
        }
    }
}

/// A chat line of a quick support session.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ChatLine {
    pub from_supporter: bool,
    pub text: String,
    /// Milliseconds since 1970.
    pub time: i64,
}

impl State {
    fn add_chat(&mut self, from_supporter: bool, text: String) {
        self.messages.push(ChatLine {
            from_supporter,
            text,
            time: hbb_common::get_time(),
        });
        if self.messages.len() > CHAT_LINES_KEPT {
            self.messages.remove(0);
        }
    }

    fn add_file(&mut self, line: FileLine) {
        self.files.push(line);
        if self.files.len() > FILE_LINES_KEPT {
            self.files.remove(0);
        }
    }

    /// Records `err` as the error, in code and words.
    pub fn fail(&mut self, err: &OnboardError) {
        let server = self.server.clone().unwrap_or_default();
        self.error = Some(err.code().to_owned());
        self.error_text = Some(err.message(&server));
        self.error_reason = match err {
            OnboardError::Refused(reason) if !reason.trim().is_empty() => {
                Some(reason.trim().to_owned())
            }
            _ => None,
        };
    }

    pub fn clear_error(&mut self) {
        self.error = None;
        self.error_text = None;
        self.error_reason = None;
    }
}

/// The state shared between a running flow and the UI.
#[derive(Clone, Default)]
pub struct SharedState(Arc<Mutex<State>>);

impl SharedState {
    pub fn update(&self, change: impl FnOnce(&mut State)) {
        change(&mut self.0.lock().unwrap());
    }

    pub fn get(&self) -> State {
        self.0.lock().unwrap().clone()
    }
}

lazy_static::lazy_static! {
    static ref STATE: SharedState = SharedState::default();
    static ref PENDING: Mutex<Option<Invite>> = Mutex::new(None);
    static ref SUPPORT: Mutex<Option<mpsc::Sender<support::Command>>> = Mutex::new(None);
    static ref JOINING: Mutex<Option<String>> = Mutex::new(None);
    static ref GRANTS: Mutex<Grants> = Mutex::new(Grants::default());
    /// What the app installs when the person keeps it after quick support:
    /// the Companion of the session's server with the session's admission.
    static ref OFFER: Mutex<Option<install_file::InstallFile>> = Mutex::new(None);
}

/// True in a quick support process.
pub fn is_quick_support() -> bool {
    QUICK_SUPPORT.load(Ordering::Relaxed)
}

/// True while a supporter's session follows quick support's rules: in a
/// quick support process, and while the installed Companion's service runs
/// a support session ([`companion`]).
pub fn in_support_session() -> bool {
    is_quick_support() || companion::SESSION.load(Ordering::Relaxed)
}

/// The key of the signed client config (custom.txt or the config compiled
/// in) that makes this client the Companion: the app on a supported
/// computer with one home window (Get help, Messages, My tickets) and no
/// settings or outgoing connections. The Companion MSI writes it too
/// (lead/receiver-app/MSI-CONTRACT.md).
const COMPANION_KEY: &str = "companion";
/// The same key before the rename. Still read: configs and install-time
/// files written before carry it, and the server writes both.
const COMPANION_KEY_OLD: &str = "receiver";
/// A debug build turns Companion mode on with NEODESK_COMPANION=1, to run
/// and test it without a signed config.
const COMPANION_ENV: &str = "NEODESK_COMPANION";
/// The same variable before the rename.
const COMPANION_ENV_OLD: &str = "NEODESK_RECEIVER";

/// True when this client is the Companion. A quick support process started
/// from it (Get help) is quick support, not the Companion.
pub fn is_companion() -> bool {
    let hard = config::HARD_SETTINGS.read().unwrap();
    companion_mode(
        companion_value(&hard),
        companion_env().as_deref(),
        cfg!(debug_assertions),
        is_quick_support(),
    )
}

/// The config's Companion value: `companion`, or `receiver` of a config
/// from before the rename.
fn companion_value(hard: &std::collections::HashMap<String, String>) -> Option<&str> {
    let new = hard.get(COMPANION_KEY).map(String::as_str);
    let old = hard.get(COMPANION_KEY_OLD).map(String::as_str);
    if is_yes(new) {
        new
    } else {
        old.or(new)
    }
}

/// NEODESK_COMPANION, or NEODESK_RECEIVER when it is not set.
fn companion_env() -> Option<String> {
    std::env::var(COMPANION_ENV)
        .or_else(|_| std::env::var(COMPANION_ENV_OLD))
        .ok()
}

fn is_yes(value: Option<&str>) -> bool {
    value.map_or(false, |v| {
        let v = v.trim();
        v.eq_ignore_ascii_case("y") || v == "1"
    })
}

/// Companion mode for the config's Companion value, the NEODESK_COMPANION
/// variable, whether this is a debug build and whether this process is
/// quick support.
fn companion_mode(config: Option<&str>, env: Option<&str>, debug: bool, quick: bool) -> bool {
    if quick {
        return false;
    }
    is_yes(config) || (debug && is_yes(env))
}

/// What a process of this app starts as.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StartMode {
    /// NeoDesk Desktop: makes connections and takes them.
    Desktop,
    /// Desktop's outgoing-only mode (`conn-type` outgoing).
    OutgoingOnly,
    /// An app that only takes connections, without the Companion's home
    /// window (`conn-type` incoming): the Companion's package before it is
    /// installed, and incoming-only bundles.
    IncomingOnly,
    /// The installed Companion (`companion=Y`, or `receiver=Y` of a config
    /// from before the rename).
    Companion,
    /// A quick support session: started from a quick support file or link.
    QuickSupport,
}

/// What decides the mode a process starts in.
pub(crate) struct StartFacts<'a> {
    /// The program's path as it was started (argv[0]).
    pub exe: Option<&'a str>,
    /// The file name the portable packer passes on (Windows).
    pub packed: Option<&'a str>,
    /// The arguments after the program.
    pub args: &'a [String],
    /// NEODESK_QUICK_SUPPORT=1: a quick support process started this one.
    pub quick_env: bool,
    /// The hard settings of the signed config and the install-time file.
    pub hard: &'a std::collections::HashMap<String, String>,
    /// NEODESK_COMPANION (debug builds only).
    pub companion_env: Option<&'a str>,
    pub debug: bool,
    /// File names carry invites on Windows only.
    pub windows: bool,
    /// Whether the installed Companion runs this support invite itself: a
    /// link of its own server.
    pub companion_takes: &'a dyn Fn(&Invite) -> bool,
}

/// The mode a process starts in, with the invite it was started with and
/// the name of the invite's file.
pub(crate) fn start_mode(facts: &StartFacts) -> (StartMode, Option<Invite>, Option<String>) {
    let config_mode = |quick: bool| {
        if quick {
            return StartMode::QuickSupport;
        }
        let companion_value = companion_value(facts.hard);
        if companion_mode(companion_value, facts.companion_env, facts.debug, false) {
            return StartMode::Companion;
        }
        match facts.hard.get("conn-type").map(|v| v.trim()) {
            Some("incoming") => StartMode::IncomingOnly,
            Some("outgoing") => StartMode::OutgoingOnly,
            _ => StartMode::Desktop,
        }
    };
    // The offer's install runs as the app itself, not as quick support
    if matches!(
        facts.args.first().map(String::as_str),
        Some(INSTALL_COMPANION_ARG | INSTALL_COMPANION_ARG_OLD)
    ) {
        return (config_mode(false), None, None);
    }
    let started = started_file(facts.exe, facts.packed);
    let mut pending = None;
    if facts.windows {
        if let Some(exe) = started {
            pending = link::parse_file_name(exe);
        }
    }
    let file_name = pending
        .as_ref()
        .and(started)
        .map(|exe| exe.rsplit(['/', '\\']).next().unwrap_or(exe).to_owned());
    if let Some(text) = invite_argument(facts.args) {
        match link::parse(text) {
            Ok(invite) if facts.args[0] == "--join" || invite.kind == Some(Kind::Support) => {
                pending = Some(invite)
            }
            _ => {}
        }
    }
    // The installed Companion runs a support link of its own server with
    // its own ID, in its service (companion.rs)
    let companion_link = pending.as_ref().map_or(false, |invite| {
        invite.kind == Some(Kind::Support) && (facts.companion_takes)(invite)
    });
    let quick = facts.quick_env
        || (!companion_link
            && pending.as_ref().map_or(false, |invite| invite.kind == Some(Kind::Support)));
    (config_mode(quick), pending, file_name)
}

/// The IPC path a quick support process uses instead of `path`: the same
/// name under `neodesk-qs` instead of `neodesk`.
pub fn namespaced_ipc_path(path: &str) -> String {
    path.replacen(config::EXE_NAME, &format!("{}-qs", config::EXE_NAME), 1)
}

/// The `--join` value, or a support link as the only argument.
fn invite_argument(args: &[String]) -> Option<&str> {
    match args {
        [flag, value, ..] if flag == "--join" => Some(value.as_str()),
        [value] if crate::common::is_supported_uni_link(value) => Some(value.as_str()),
        _ => None,
    }
}

/// The file the person started: the packed exe whose name the portable
/// packer passes on, or else this exe.
fn started_file<'a>(exe: Option<&'a str>, packed: Option<&'a str>) -> Option<&'a str> {
    packed.filter(|name| !name.trim().is_empty()).or(exe)
}

fn packed_file_name() -> Option<String> {
    #[cfg(windows)]
    return std::env::var(crate::common::PORTABLE_APPNAME_RUNTIME_ENV_KEY).ok();
    #[cfg(not(windows))]
    None
}

/// Decides the mode of this process from its file name, its arguments and
/// what its parent passed on. Runs before anything reads the config, since
/// quick support mode has its own config folder.
pub fn init_process_mode() {
    let args: Vec<String> = std::env::args().collect();
    // The offer's install runs as the client itself, not as quick support
    if matches!(
        args.get(1).map(String::as_str),
        Some(INSTALL_COMPANION_ARG | INSTALL_COMPANION_ARG_OLD)
    ) {
        return;
    }
    let packed = packed_file_name();
    let hard = config::HARD_SETTINGS.read().unwrap().clone();
    let env = companion_env();
    let companion_takes = |invite: &Invite| {
        companion::installed()
            && invite
                .console
                .as_ref()
                .map_or(false, |c| companion::takes_link_of(&c.host_port()))
    };
    let (mode, pending, file_name) = start_mode(&StartFacts {
        exe: args.first().map(String::as_str),
        packed: packed.as_deref(),
        args: args.get(1..).unwrap_or(&[]),
        quick_env: std::env::var(QUICK_SUPPORT_ENV).map_or(false, |v| v == "1"),
        hard: &hard,
        companion_env: env.as_deref(),
        debug: cfg!(debug_assertions),
        windows: cfg!(windows),
        companion_takes: &companion_takes,
    });
    let quick = mode == StartMode::QuickSupport;
    if quick {
        enter_quick_support_mode();
    } else if mode == StartMode::Companion {
        // The Companion takes connections and never makes one
        config::HARD_SETTINGS
            .write()
            .unwrap()
            .insert("conn-type".to_owned(), "incoming".to_owned());
    }
    if let Some(invite) = &pending {
        STATE.update(|s| {
            s.server = invite.console.as_ref().map(|c| c.host.clone());
            s.link = invite.deep_link();
            s.file_name = file_name;
            if quick {
                s.phase = Phase::SupportConnecting;
            }
        });
    }
    *PENDING.lock().unwrap() = pending;
}

fn enter_quick_support_mode() {
    companion::forget_install_file();
    FULL_APP_NAME.get_or_init(crate::get_app_name);
    std::env::set_var(QUICK_SUPPORT_ENV, "1");
    *config::APP_NAME.write().unwrap() = QUICK_SUPPORT_APP_NAME.to_owned();
    keep_quick_support_settings(&mut config::HARD_SETTINGS.write().unwrap());
    QUICK_SUPPORT.store(true, Ordering::Relaxed);
    use_own_id();
}

/// The hard settings of a quick support process: incoming only, nothing
/// installed.
fn keep_quick_support_settings(hard: &mut std::collections::HashMap<String, String>) {
    hard.insert("conn-type".to_owned(), "incoming".to_owned());
    hard.insert("disable-installation".to_owned(), "Y".to_owned());
}

/// Takes the app name of a signed client config (custom.txt, the config
/// compiled in, the generic Companion's). The UI loads that config again
/// once the process runs; in a quick support process the name only becomes
/// the app's own name (for the offer's install) and the process keeps the
/// name of quick support's config folder, so it never reads or writes the
/// config of an app installed on this computer.
pub(crate) fn take_config_app_name(name: &str) {
    take_config_app_name_in(name, is_quick_support(), &config::APP_NAME, &FULL_APP_NAME);
}

/// After a signed client config was loaded again: a quick support process
/// keeps its own hard settings over the config's.
pub(crate) fn keep_quick_support_mode() {
    if is_quick_support() {
        keep_quick_support_settings(&mut config::HARD_SETTINGS.write().unwrap());
    }
}

fn take_config_app_name_in(
    name: &str,
    quick: bool,
    app_name: &std::sync::RwLock<String>,
    full: &std::sync::OnceLock<String>,
) {
    if quick {
        full.get_or_init(|| name.to_owned());
    } else {
        *app_name.write().unwrap() = name.to_owned();
    }
}

/// Gives the quick support config an ID of its own. The ID a client derives
/// from the machine is the one an installed NeoDesk on this computer has.
fn use_own_id() {
    use hbb_common::rand::Rng;
    if Config::get_option(OPTION_OWN_ID) == "Y" {
        return;
    }
    let id = hbb_common::rand::thread_rng()
        .gen_range(100_000_000..1_000_000_000u32)
        .to_string();
    Config::set_id(&id);
    Config::set_option(OPTION_OWN_ID.to_owned(), "Y".to_owned());
}

/// True for a Windows setup file that carries a join code, so double-clicking
/// it shows the install page like `...install.exe`.
pub fn is_setup_file(exe: &str) -> bool {
    let packed = packed_file_name();
    let exe = started_file(Some(exe), packed.as_deref()).unwrap_or(exe);
    !is_quick_support()
        && link::parse_file_name(exe).map_or(false, |invite| invite.kind == Some(Kind::Join))
}

/// The `neodesk://join/...` link of the setup file's invite, which the
/// installer hands to the installed client when it starts it.
#[cfg_attr(not(windows), allow(dead_code))]
pub fn pending_join_deep_link() -> Option<String> {
    let pending = PENDING.lock().unwrap();
    let invite = pending.as_ref()?;
    if invite.kind != Some(Kind::Join) {
        return None;
    }
    invite.deep_link()
}

/// Starts what the file name asked for, once the server runs: a quick
/// support session, or a join when the client runs without installing.
pub fn start_pending() {
    let Some(invite) = PENDING.lock().unwrap().clone() else {
        return;
    };
    let Some(console) = invite.console.clone() else {
        return;
    };
    match invite.kind {
        Some(Kind::Support) if is_quick_support() => start_support(console, invite.code),
        Some(Kind::Join) if !is_quick_support() => {
            std::thread::spawn(move || {
                let _ = join_now(Some(console), &invite.code);
            });
        }
        _ => {}
    }
}

/// Records that a supporter's input arrived.
#[inline]
pub fn note_input() {
    LAST_INPUT_MS.store(hbb_common::get_time(), Ordering::Relaxed);
}

fn input_active() -> bool {
    let last = LAST_INPUT_MS.load(Ordering::Relaxed);
    last > 0 && hbb_common::get_time() - last < INPUT_ACTIVE_FOR_MS
}

/// True while a supporter has a file transfer session open on this
/// computer in quick support.
fn files_open() -> bool {
    in_support_session()
        && crate::server::AUTHED_CONNS
            .lock()
            .unwrap()
            .iter()
            .any(|conn| conn.conn_type == crate::server::AuthConnType::FileTransfer)
}

/// Whether a supporter's session may have the permission of the `enable-*`
/// option `option`: in quick support only what the person allowed, always
/// otherwise. The connection asks before it gives a permission.
pub fn quick_support_allows(option: &str) -> bool {
    !in_support_session() || GRANTS.lock().unwrap().allow(option)
}

/// Keeps a file transfer the supporter started, for the session bar. Called
/// by the connection for each one, sent (`to_this_computer`) or taken.
pub fn note_file_transfer(to_this_computer: bool, path: &str, files: &[(String, i64)]) {
    if in_support_session() {
        STATE.update(|s| s.add_file(FileLine::of(to_this_computer, path, files)));
    }
}

/// The state as JSON for the UI, with `inputActive` and `quickSupport`. In
/// the installed Companion's window it is the state of the session in the
/// service.
pub fn state_json() -> String {
    if companion::forwards_to_service() {
        if let Some(state) = companion::ask_service(json!({ "do": "state" })) {
            return state.to_string();
        }
    }
    local_state_json()
}

/// The state of this process as JSON.
fn local_state_json() -> String {
    let mut value = serde_json::to_value(STATE.get()).unwrap_or(Value::Null);
    value["inputActive"] = Value::Bool(input_active());
    value["filesOpen"] = Value::Bool(files_open());
    value["quickSupport"] = Value::Bool(is_quick_support());
    value["companionSession"] = Value::Bool(companion::SESSION.load(Ordering::Relaxed));
    value["offerCompanion"] = Value::Bool(can_offer_companion());
    value["companionInstalling"] = Value::Bool(COMPANION_INSTALLING.load(Ordering::Relaxed));
    value["hasServer"] = Value::Bool(has_server());
    value["unattended"] = unattended_line();
    value.to_string()
}

/// The home window's line about unattended access (A279), in the process
/// that holds the Companion's policy; null elsewhere.
fn unattended_line() -> Value {
    if !is_companion() {
        return Value::Null;
    }
    let local_offset = chrono::Local::now().offset().local_minus_utc();
    unattended::home_line_json(
        &companion::unattended_policy(),
        hbb_common::get_time() / 1000,
        local_offset,
    )
}

/// Whether every connection to this computer has to come through the relay:
/// on the Companion, so that each caller has a relay session the server can
/// vouch for (A279).
pub fn relay_only() -> bool {
    is_companion()
}

/// True when this client already has an ID server.
fn has_server() -> bool {
    !crate::common::get_custom_rendezvous_server(Config::get_option(
        config::keys::OPTION_CUSTOM_RENDEZVOUS_SERVER,
    ))
    .is_empty()
}

/// Leaves a failed join: the screens show the first start again, or Home
/// once the computer has a server (set up by hand).
pub fn dismiss_failed_join() {
    STATE.update(|s| {
        if s.phase == Phase::JoinFailed {
            s.phase = Phase::NotSetUp;
            s.clear_error();
        }
    });
}

/// The console of an earlier join, where a bare code goes.
fn known_console() -> Option<Console> {
    Console::from_base(&Config::get_option(OPTION_CONSOLE))
}

/// The port the console listens on since server 3.6.0, before that 5000.
const CONSOLE_PORT: u16 = 3375;

/// Where to try a bare code again when the console of an earlier join no
/// longer answers on its port: the same host on [`CONSOLE_PORT`] (L508).
/// The server updated and its console moved; the join then stores the
/// address the console gives. A console without its own port (behind a
/// proxy on 443 or 80) did not move.
fn moved_console(known: &Console) -> Option<Console> {
    match known.port {
        Some(port) if port != CONSOLE_PORT => Some(Console {
            port: Some(CONSOLE_PORT),
            ..known.clone()
        }),
        _ => None,
    }
}

fn block_on<F: std::future::Future>(future: F) -> Option<F::Output> {
    match hbb_common::tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
    {
        Ok(runtime) => Some(runtime.block_on(future)),
        Err(err) => {
            log::error!("Onboarding could not start a runtime: {err}");
            None
        }
    }
}

/// Redeems a join code from a link or code. For a support link it starts
/// quick support instead. Runs the request on its own thread.
pub fn redeem_join(text: String) {
    match link::parse(&text) {
        Ok(invite) if invite.kind == Some(Kind::Support) => redeem_support(text),
        Ok(invite) => {
            // The screens see at once that this join runs, also when an
            // earlier one failed and its screen is still up.
            STATE.update(|s| {
                s.link = Some(text.trim().to_owned());
                s.phase = Phase::Joining;
                s.join_step = 0;
                s.clear_error();
            });
            std::thread::spawn(move || {
                let _ = join_now(invite.console, &invite.code);
            });
        }
        Err(_) => STATE.update(|s| {
            s.phase = Phase::JoinFailed;
            s.fail(&OnboardError::NotALink);
        }),
    }
}

/// Joins the console with `code` and takes over its settings. Blocks; runs
/// outside any async runtime. With the join, the console that answered.
fn join_now(console: Option<Console>, code: &str) -> Result<(Joined, Console), OnboardError> {
    // The join of this code that runs tells the screens how it ends
    let Some(_run) = JoinRun::start(code) else {
        return Err(OnboardError::WrongState);
    };
    let result = join_with(console, code);
    STATE.update(|s| match &result {
        Ok((joined, _)) => {
            s.phase = Phase::Joined;
            s.clear_error();
            s.device_name = Some(joined.device_name.clone()).filter(|n| !n.is_empty());
            s.folder_id = joined.folder_id;
        }
        Err(err) => {
            s.phase = Phase::JoinFailed;
            s.fail(err);
        }
    });
    result
}

/// A join of a code that runs. A link can arrive twice at once, and the
/// same code is joined once at a time. The code is free again once that
/// join ended, also after it joined: a code kept after a join refused the
/// next join of it without a word, and the screen waited for ever (L524).
struct JoinRun(String);

impl JoinRun {
    fn start(code: &str) -> Option<Self> {
        let mut joining = JOINING.lock().unwrap();
        if joining.as_deref() == Some(code) {
            return None;
        }
        *joining = Some(code.to_owned());
        Some(JoinRun(code.to_owned()))
    }
}

impl Drop for JoinRun {
    fn drop(&mut self) {
        let mut joining = JOINING.lock().unwrap();
        if joining.as_deref() == Some(self.0.as_str()) {
            *joining = None;
        }
    }
}

fn join_with(console: Option<Console>, code: &str) -> Result<(Joined, Console), OnboardError> {
    let from_invite = console.is_some();
    let console = console.or_else(known_console).ok_or(OnboardError::NeedsServer)?;
    STATE.update(|s| {
        s.phase = Phase::Joining;
        s.join_step = 0;
        s.server = Some(console.host.clone());
        s.clear_error();
    });
    // The server process's ID, which it signs the join with (L483)
    let device_id = crate::ipc::get_id();
    let from_server_process = block_on(crate::ipc::pairing_proof(
        crate::hbbs_http::pairing_proof::JOIN_PATH,
    ))
    .flatten();
    let (device, proof) = DeviceIdentity::for_join(device_id, from_server_process);
    let redeem = |console: Console| {
        block_on(async {
            let http = http::Http::new(console).await?;
            join::redeem_join(&http, code, &device, &proof).await
        })
        .unwrap_or(Err(OnboardError::Server(0)))
    };
    let (joined, answered) = redeem_at(console, from_invite, redeem)?;
    STATE.update(|s| s.join_step = 1);
    apply_join(&joined, &device.device_id);
    STATE.update(|s| {
        s.join_step = 2;
        s.device_id = Some(device.device_id.clone());
    });
    log::info!("Joined {} as device {}", joined.console, device.device_id);
    Ok((joined, answered))
}

/// Redeems the code at `console`, and for a code without a console of its
/// own (`from_invite` false) once more where the console moved
/// ([`moved_console`]) when it does not answer. With the join, the console
/// that answered (L525).
fn redeem_at(
    console: Console,
    from_invite: bool,
    mut redeem: impl FnMut(Console) -> Result<Joined, OnboardError>,
) -> Result<(Joined, Console), OnboardError> {
    match redeem(console.clone()) {
        Err(OnboardError::Unreachable) if !from_invite => {
            let Some(moved) = moved_console(&console) else {
                return Err(OnboardError::Unreachable);
            };
            log::info!(
                "{} does not answer, trying {} for the code",
                console.base(),
                moved.base()
            );
            let mut joined = redeem(moved.clone())?;
            if joined.console.is_empty() {
                joined.console = moved.base();
            }
            Ok((joined, moved))
        }
        result => result.map(|joined| (joined, console)),
    }
}

/// The line `--join` prints: the console that answered, the device's name
/// when the invite gave one, and the ID.
fn joined_line(answered: &Console, device_name: &str, id: &str) -> String {
    let name = if device_name.is_empty() {
        String::new()
    } else {
        format!(" as {device_name}")
    };
    format!("This computer joined {}{name}. ID: {id}", answered.host_port())
}

/// Takes over the server settings of a join, in the server process when one
/// runs, and hands it the device token.
fn apply_join(joined: &Joined, device_id: &str) {
    let mut options = crate::ipc::get_options();
    for (key, value) in join::option_changes(&joined.server) {
        if value.is_empty() {
            options.remove(key);
        } else {
            options.insert(key.to_owned(), value);
        }
    }
    if !joined.console.is_empty() {
        options.insert(OPTION_CONSOLE.to_owned(), joined.console.clone());
    }
    if let Err(err) = crate::ipc::set_options(options) {
        log::warn!("Join settings not saved: {err}");
    }
    let api = crate::get_api_server(
        joined.server.api_server.clone(),
        joined.server.id_server.clone(),
    );
    let payload = json!({
        "token": joined.device_token,
        "device_id": device_id,
        "api": api.trim_end_matches('/'),
    })
    .to_string();
    if crate::ipc::set_config(crate::ipc::IPC_JOINED_DEVICE_TOKEN, payload.clone()).is_err() {
        // The service of an installed client keeps the device token; its
        // window never keeps one of its own (L442)
        if Config::holds_secrets() {
            store_device_token(&payload);
        } else {
            log::warn!("The service did not take the device token of the join");
        }
    }
}

/// Keeps the device token of a join or a pairing in this process, which runs
/// the sync loop.
/// Called by the IPC server for [`crate::ipc::IPC_JOINED_DEVICE_TOKEN`].
pub fn store_device_token(payload: &str) {
    let Some(handed) = read_device_token(payload, &Config::get_id()) else {
        log::warn!("Ignored a device token for another device or without server");
        return;
    };
    crate::hbbs_http::neodesk::record_enrollment_answer(
        handed.status,
        Some(&handed.token),
        &handed.device_id,
        &handed.api,
    );
}

/// A device token another process of this client handed over.
#[derive(Debug, PartialEq, Eq)]
struct HandedToken {
    status: &'static str,
    token: String,
    device_id: String,
    api: String,
}

/// Reads a handed-over device token for `this_device`. A join sends no
/// status, its device is approved; a pairing sends "approved" or "pending".
fn read_device_token(payload: &str, this_device: &str) -> Option<HandedToken> {
    let value = serde_json::from_str::<Value>(payload).ok()?;
    let text = |key: &str| {
        value
            .get(key)
            .and_then(Value::as_str)
            .unwrap_or("")
            .trim()
            .to_owned()
    };
    let (token, device_id, api) = (text("token"), text("device_id"), text("api"));
    if token.is_empty() || api.is_empty() || device_id != this_device {
        return None;
    }
    let status = match text("status").as_str() {
        "" | "approved" => "approved",
        "pending" => "pending",
        _ => return None,
    };
    Some(HandedToken {
        status,
        token,
        device_id,
        api,
    })
}

/// Starts quick support for a link or code. Outside quick support mode it
/// starts a quick support process for the link. An empty text in a quick
/// support process tries the invite it was started with again.
pub fn redeem_support(text: String) {
    if text.trim().is_empty() && is_quick_support() {
        if let Some(invite) = PENDING.lock().unwrap().clone() {
            if let (Some(Kind::Support), Some(console)) = (invite.kind, invite.console) {
                start_support(console, invite.code);
            }
        }
        return;
    }
    let invite = match link::parse(&text) {
        Ok(invite) if invite.kind == Some(Kind::Join) => return redeem_join(text),
        Ok(invite) => invite,
        Err(_) => return STATE.update(|s| s.fail(&OnboardError::NotALink)),
    };
    let Some(console) = invite.console.clone().or_else(known_console) else {
        return STATE.update(|s| s.fail(&OnboardError::NeedsServer));
    };
    // The installed Companion runs a link of its own server in its service
    if companion::forwards_to_service() {
        if let Some(link) = companion::own_support_link(&text) {
            STATE.update(|s| {
                s.phase = Phase::SupportConnecting;
                s.server = Some(console.host.clone());
                s.link = Some(text.trim().to_owned());
                s.clear_error();
            });
            if companion::ask_service(json!({ "do": "start", "link": link }))
                .and_then(|a| a.get("ok").and_then(Value::as_bool))
                != Some(true)
            {
                STATE.update(|s| s.fail(&OnboardError::Unreachable));
            }
            return;
        }
    }
    if is_quick_support() {
        STATE.update(|s| s.link = Some(text.trim().to_owned()));
        return start_support(console, invite.code);
    }
    let link = format!("{}/s/{}", console.base(), invite.code);
    match std::env::current_exe() {
        Ok(exe) => {
            if let Err(err) = std::process::Command::new(exe).arg("--join").arg(&link).spawn() {
                log::error!("Quick support could not start: {err}");
            }
        }
        Err(err) => log::error!("Quick support could not start: {err}"),
    }
}

/// What the session needs from this process: the quick support app, or
/// the installed Companion's service.
fn host() -> &'static dyn support::SupportHost {
    if is_quick_support() {
        &AppHost
    } else {
        &companion::ServiceHost
    }
}

/// Runs a quick support session on a thread of its own, unless one runs.
fn start_support(console: Console, code: String) {
    let mut running = SUPPORT.lock().unwrap();
    if running.is_some() {
        return;
    }
    if !is_quick_support() {
        companion::SESSION.store(true, Ordering::Relaxed);
    }
    STATE.update(|s| {
        s.messages.clear();
        s.files.clear();
        s.session_started = None;
        s.session_ended = None;
        s.feedback.clear();
        s.feedback_state = None;
    });
    *GRANTS.lock().unwrap() = Grants::default();
    let (tx, rx) = mpsc::channel();
    *running = Some(tx);
    std::thread::spawn(move || {
        support::run(console, code, host(), &STATE, &rx, support::Timing::default());
        *SUPPORT.lock().unwrap() = None;
        companion::SESSION.store(false, Ordering::Relaxed);
    });
}

/// The person's answer on the consent screen, with what they ticked besides
/// the screen, the mouse and the keyboard.
pub fn consent(allow: bool, grants: Grants) {
    if companion::forwards_to_service() {
        companion::ask_service(json!({
            "do": "consent",
            "allow": allow,
            "clipboard": grants.clipboard,
            "file_transfer": grants.file_transfer,
        }));
        return;
    }
    if let Some(tx) = SUPPORT.lock().unwrap().as_ref() {
        tx.send(support::Command::Consent(allow, grants)).ok();
    }
}

/// Ends the quick support session, for Stop and when the app closes. Once
/// the person allowed it, the supporter is cut off here at once, even while
/// the session waits for an answer of the console.
pub fn end_support() {
    if companion::forwards_to_service() {
        companion::ask_service(json!({ "do": "end" }));
        return;
    }
    if let Some(tx) = SUPPORT.lock().unwrap().as_ref() {
        if matches!(
            STATE.get().phase,
            Phase::SupportWaiting | Phase::SupportInSession
        ) {
            support::stop(host(), &STATE);
        }
        tx.send(support::Command::End).ok();
    }
}

/// Sends the person's feedback (`answers`: a JSON object of answers by
/// question id) to the console of the session that ended. The end screen
/// follows `feedbackState`; after "failed" it may send again.
pub fn send_feedback(answers: String) {
    if companion::forwards_to_service() {
        companion::ask_service(json!({ "do": "feedback", "answers": answers }));
        return;
    }
    let Some(channel) = feedback::current() else {
        return;
    };
    if matches!(
        STATE.get().feedback_state.as_deref(),
        Some("sending") | Some("sent")
    ) {
        return;
    }
    let answers: Value = serde_json::from_str(&answers).unwrap_or(Value::Null);
    let Some(body) = feedback::body(&channel.questions, &answers) else {
        return;
    };
    STATE.update(|s| s.feedback_state = Some("sending".to_owned()));
    std::thread::spawn(move || {
        let sent = send_feedback_now(&channel, &body);
        log::info!("Quick support feedback: {sent}");
        STATE.update(|s| s.feedback_state = Some(sent.to_owned()));
    });
}

/// Posts `body` to the console of `channel`: "sent" or "failed".
fn send_feedback_now(channel: &feedback::Channel, body: &Value) -> &'static str {
    let Ok(runtime) = hbb_common::tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
    else {
        return "failed";
    };
    runtime.block_on(async {
        let Ok(http) = http::Http::new(channel.console.clone()).await else {
            return "failed";
        };
        match http.post(feedback::PATH, body, Some(&channel.token)).await {
            Ok(answer) => feedback::sent_state(&answer),
            Err(_) => "failed",
        }
    })
}

/// The install-time file the offer after quick support installs: the
/// Companion of the session's server, its key and API, the console, and the
/// one-time admission that lets the server take the computer (A277).
fn offer_install_file(console: &Console, redeemed: &support::Redeemed) -> install_file::InstallFile {
    let server = &redeemed.server;
    install_file::InstallFile {
        companion: true,
        server: server.id_server.trim().to_owned(),
        key: server.key.trim().to_owned(),
        api: server.api_server.trim().to_owned(),
        console: Some(redeemed.console.trim())
            .filter(|c| !c.is_empty())
            .map(str::to_owned)
            .unwrap_or_else(|| console.base()),
        admission: redeemed.offer_admission.clone(),
        ..Default::default()
    }
}

/// Whether the end screen of quick support offers to keep the app: the
/// console allowed it, on Windows, and no NeoDesk is installed here.
fn can_offer_companion() -> bool {
    if !is_quick_support() || !cfg!(windows) || OFFER.lock().unwrap().is_none() {
        return false;
    }
    #[cfg(windows)]
    {
        static INSTALLED: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
        let full = FULL_APP_NAME.get().cloned().unwrap_or_else(crate::get_app_name);
        !*INSTALLED.get_or_init(|| crate::platform::windows::neodesk_installed(&full))
    }
    #[cfg(not(windows))]
    false
}

/// Install on the offer after quick support: installs the Companion from
/// this file with the session's server and admission, after the person
/// allowed it in Windows' prompt. Once it is installed its window opens and
/// this app quits; otherwise the offer stays.
pub fn install_companion() {
    if !can_offer_companion() || COMPANION_INSTALLING.swap(true, Ordering::Relaxed) {
        return;
    }
    let Some(file) = OFFER.lock().unwrap().clone() else {
        COMPANION_INSTALLING.store(false, Ordering::Relaxed);
        return;
    };
    std::thread::spawn(move || {
        #[cfg(windows)]
        {
            let full = FULL_APP_NAME.get().cloned().unwrap_or_else(crate::get_app_name);
            match run_companion_install(&file, &full) {
                Ok(exe) => {
                    log::info!("The Companion is installed at {}", exe.display());
                    let mut open = std::process::Command::new(&exe);
                    open.env_remove(QUICK_SUPPORT_ENV)
                        .env_remove(crate::common::PORTABLE_APPNAME_RUNTIME_ENV_KEY);
                    if let Err(err) = open.spawn() {
                        log::warn!("The Companion's window did not start: {err}");
                    }
                    std::thread::sleep(Duration::from_secs(1));
                    std::process::exit(0);
                }
                Err(err) => log::error!("The Companion was not installed: {err}"),
            }
        }
        #[cfg(not(windows))]
        let _ = file;
        COMPANION_INSTALLING.store(false, Ordering::Relaxed);
    });
}

/// Runs `--install-Companion` with the install-time file of the offer: this
/// program as the client (not quick support), which installs itself and
/// asks Windows for administrator rights for it. The installed program.
#[cfg(windows)]
fn run_companion_install(
    file: &install_file::InstallFile,
    app_name: &str,
) -> hbb_common::ResultType<std::path::PathBuf> {
    use hbb_common::rand::Rng;
    let dir = std::env::temp_dir().join(format!(
        "neodesk-companion-{:016x}",
        hbb_common::rand::thread_rng().gen::<u64>()
    ));
    std::fs::create_dir(&dir)?;
    let request = dir.join("request.txt");
    let ran = std::fs::write(&request, file.render()).and_then(|_| {
        std::process::Command::new(std::env::current_exe()?)
            .arg(INSTALL_COMPANION_ARG)
            .arg(&request)
            .env_remove(QUICK_SUPPORT_ENV)
            .env_remove(crate::common::PORTABLE_APPNAME_RUNTIME_ENV_KEY)
            .status()
    });
    std::fs::remove_dir_all(&dir).ok();
    let status = ran?;
    if !status.success() {
        hbb_common::bail!("the install ended with {status}");
    }
    let exe = crate::platform::windows::install_exe_of(app_name);
    if !exe.exists() {
        hbb_common::bail!("{} is not there", exe.display());
    }
    Ok(exe)
}

/// `--install-Companion <file>`: installs this program as the Companion with
/// the offer's install-time file. Windows only.
pub fn install_companion_command(args: &[String]) -> Option<Option<CoreMainAction>> {
    if !matches!(
        args.first().map(String::as_str),
        Some(INSTALL_COMPANION_ARG | INSTALL_COMPANION_ARG_OLD)
    ) {
        return None;
    }
    #[cfg(windows)]
    {
        let done = args
            .get(1)
            .ok_or_else(|| hbb_common::anyhow::anyhow!("no request"))
            .and_then(|request| crate::platform::windows::install_companion_from(request));
        if let Err(err) = done {
            log::error!("The Companion was not installed: {err}");
            std::process::exit(1);
        }
    }
    Some(None)
}

/// Close on the installed Companion's end screen: the window shows its home
/// again. Nothing changes while a session runs.
pub fn dismiss_support() {
    if companion::forwards_to_service() {
        companion::ask_service(json!({ "do": "dismiss" }));
        return;
    }
    if SUPPORT.lock().unwrap().is_none() {
        STATE.update(|s| *s = State::default());
    }
}

/// Keeps a chat line the supporter sent, for the quick support screen.
/// Called by the connection for each chat message of its peer.
pub fn note_chat(text: &str) {
    if in_support_session() {
        STATE.update(|s| s.add_chat(true, text.to_owned()));
    }
}

/// Keeps a chat line the person sent from the connection window, for the
/// quick support end screen. Called by the connection for each line the
/// connection manager sends to its peer.
pub fn note_chat_from_here(text: &str) {
    if in_support_session() && !text.trim().is_empty() {
        STATE.update(|s| s.add_chat(false, text.to_owned()));
    }
}

/// The supporter's name as the console gave it when the code was redeemed,
/// for a connection the one-time password let in (`by_password`). The app
/// hands that password only to the console of this session, so such a
/// connection is the supporter. None outside quick support and for any
/// other connection.
pub fn supporter_for_password(by_password: bool) -> Option<String> {
    if !by_password || !in_support_session() {
        return None;
    }
    let state = STATE.get();
    if !matches!(state.phase, Phase::SupportWaiting | Phase::SupportInSession) {
        return None;
    }
    state
        .supporter_name
        .map(|name| name.trim().to_owned())
        .filter(|name| !name.is_empty())
}

/// Sends a chat line from the quick support screen to the supporter.
pub fn send_chat(text: String) {
    if is_quick_support() {
        chat_to_supporter(&STATE, text, send_to_sessions);
    }
}

/// Hands `text` to `send` and keeps it as the person's line once a session
/// took it.
fn chat_to_supporter(state: &SharedState, text: String, send: impl FnOnce(&str) -> bool) {
    if text.trim().is_empty() {
        return;
    }
    if send(&text) {
        state.update(|s| s.add_chat(false, text));
    }
}

/// Hands `text` to the remote sessions of this process, which send it to
/// their peer. False when no remote session runs.
fn send_to_sessions(text: &str) -> bool {
    let mut sent = false;
    for conn in crate::server::AUTHED_CONNS.lock().unwrap().iter() {
        if conn.conn_type == crate::server::AuthConnType::Remote {
            sent |= conn
                .sender
                .send(crate::ipc::Data::ChatMessage {
                    text: text.to_owned(),
                })
                .is_ok();
        }
    }
    sent
}

/// The options quick support sets: the one-time password, which the app
/// hands to the supporter through the console, and nothing else opens a
/// session. A connection without the password (the console lost it, or a
/// second Connect) waits for the person's click only when the server
/// vouches that it is a signed-in helper of the web console (A271, see
/// [`caller`]); the connection decides that, not the approve mode.
pub(crate) fn quick_support_options() -> [(&'static str, &'static str); 3] {
    [
        ("verification-method", "use-temporary-password"),
        ("approve-mode", "password"),
        ("temporary-password-length", "10"),
    ]
}

/// The helper behind a connection that came through the relay session
/// `relay_session` without a password, when the server vouches for it
/// (A271); None for every other caller, and outside quick support.
pub async fn vouched_caller(device_id: &str, check: &CallerCheck) -> Option<Helper> {
    if !in_support_session() {
        return None;
    }
    caller::vouched_caller(device_id, check).await
}

/// Whether the connection manager's Allow may let a connection in: in
/// quick support only one the server vouched for.
pub fn click_may_let_in(vouched: bool) -> bool {
    caller::click_may_let_in(in_support_session(), vouched)
}

/// The caller of a relayed login on the Companion that gets in without the
/// person's Allow: the server vouched for it and the device's rule allows
/// it now (A279, [`unattended`]). None keeps the Allow prompt.
pub async fn unattended_caller(check: &CallerCheck) -> Option<Unattended> {
    unattended::unattended_caller(check).await
}

/// Whether a login is let in by click only, whatever the approve mode
/// option says: on the Companion outside a Get help session.
pub fn click_only() -> bool {
    companion_policy::click_only(is_companion(), in_support_session())
}

/// Logs once that a relayed login without a password wasn't asked about
/// because it carries no caller secret, where this process would have asked
/// (the Companion, a Get help session, the full client with unattended
/// access). True when it logged.
pub fn note_login_without_secret(
    secured: bool,
    password_given: bool,
    secret: &str,
    relay_session: Option<&str>,
) -> bool {
    let would_ask = is_companion()
        || in_support_session()
        || full_client_approval() == companion_policy::FullClientApproval::Vouched;
    if !would_ask
        || !companion_policy::lacks_only_the_secret(secured, password_given, secret, relay_session)
    {
        return false;
    }
    log::info!("The caller's login carries no caller secret (an older app?): the server is not asked about it, and it needs Allow");
    true
}

/// Whether this process refuses a peer connection that ended its
/// handshake without encryption: the Companion and a Get help session do.
pub fn refuses_unencrypted(secured: bool) -> bool {
    companion_policy::unencrypted_refused(secured, is_companion(), in_support_session())
}

/// The organization's say about session approval on the full desktop
/// client; the Companion and quick support keep their own ways.
pub fn full_client_approval() -> companion_policy::FullClientApproval {
    if is_companion() || is_quick_support() {
        return companion_policy::FullClientApproval::AsToday;
    }
    unattended::full_client_approval_of(&companion::unattended_policy())
}

/// What the organization's policy does with a login on the full client
/// before its own approve mode (ask_always); None leaves it to the client's
/// settings.
pub fn policy_login(password_given: bool) -> Option<companion_policy::PolicyLogin> {
    companion_policy::policy_login(full_client_approval(), password_given)
}

pub use companion_policy::PolicyLogin;

/// What the caller hears when ask_always refuses its password.
pub const POLICY_PASSWORD_REFUSED: &str = "The organization of this computer requires the person at the computer to allow each session. Connect without a password and wait for them to accept.";

/// Whether the logon screen fallback may take a permanent password: never
/// on the Companion, which has none (A279).
pub fn logon_screen_password_allowed(option_on: bool, on_logon_screen: bool) -> bool {
    companion_policy::logon_screen_password_allowed(option_on, on_logon_screen, is_companion())
}

/// The notification at the start of an unattended session, shown by the
/// connection manager in the signed-in person's session.
pub fn show_unattended_notice(name: &str, company: &str) {
    unattended::show_notice(name, company);
}

/// The branding's company name, as the process that syncs it has it.
pub fn branding_company() -> String {
    hbb_common::config::LocalConfig::get_option(config::keys::OPTION_BRANDING_COMPANY_NAME)
        .trim()
        .to_owned()
}

/// The connections of this process that wait for the person to accept in
/// the connection manager, oldest first, with the name each gave.
#[derive(Default)]
pub(crate) struct Requests(Mutex<Vec<(i32, String)>>);

impl Requests {
    const fn new() -> Self {
        Self(Mutex::new(Vec::new()))
    }

    /// A connection asks (authorized false) or was let in (true).
    pub(crate) fn note(&self, conn_id: i32, name: &str, authorized: bool) {
        let mut list = self.0.lock().unwrap();
        list.retain(|(id, _)| *id != conn_id);
        if !authorized {
            list.push((conn_id, name.to_owned()));
        }
    }

    /// The connection closed.
    pub(crate) fn gone(&self, conn_id: i32) {
        self.0.lock().unwrap().retain(|(id, _)| *id != conn_id);
    }

    /// The name of the newest connection that still waits.
    pub(crate) fn newest(&self) -> Option<String> {
        self.0.lock().unwrap().last().map(|(_, name)| name.clone())
    }
}

static REQUESTS: Requests = Requests::new();

/// The connection `conn_id` asks the person (authorized false) or was let
/// in; the quick support window follows it.
pub fn note_request(conn_id: i32, name: &str, authorized: bool) {
    if in_support_session() {
        REQUESTS.note(conn_id, name, authorized);
    }
}

/// The connection `conn_id` was let in or closed.
pub fn request_gone(conn_id: i32) {
    REQUESTS.gone(conn_id);
}

/// The running app as quick support sees it. The server runs in this
/// process.
struct AppHost;

impl support::SupportHost for AppHost {
    fn device(&self) -> DeviceIdentity {
        DeviceIdentity::of_this_device(Config::get_id())
    }

    fn redeemed(&self, console: &Console, redeemed: &support::Redeemed) {
        *OFFER.lock().unwrap() = (!redeemed.offer_admission.is_empty())
            .then(|| offer_install_file(console, redeemed));
    }

    fn apply_server(&self, server: &ServerSettings) {
        // The one-time password goes to the supporter; without it the
        // person accepts by click only a caller the server vouches for.
        for (key, value) in quick_support_options() {
            Config::set_option(key.to_owned(), value.to_owned());
        }
        // An earlier session in this config folder stopped the service.
        Config::set_option("stop-service".to_owned(), "".to_owned());
        password_security::update_temporary_password();
        for (key, value) in join::option_changes(server) {
            Config::set_option(key.to_owned(), value);
        }
        crate::RendezvousMediator::restart();
    }

    fn set_grants(&self, grants: Grants) {
        *GRANTS.lock().unwrap() = grants;
    }

    fn password(&self) -> String {
        password_security::temporary_password()
    }

    fn in_session(&self) -> bool {
        !crate::server::AUTHED_CONNS.lock().unwrap().is_empty()
    }

    fn asking(&self) -> Option<String> {
        REQUESTS.newest()
    }

    fn caller_channel(&self, channel: Option<caller::Channel>) {
        match channel {
            Some(channel) => caller::open(channel),
            None => caller::close(),
        }
    }

    fn shut_down(&self) {
        // Nobody is vouched for once the session ends here
        caller::close();
        Config::set_option("stop-service".to_owned(), "Y".to_owned());
        crate::hbbs_http::sync::disconnect(crate::Connection::alive_conns());
        password_security::update_temporary_password();
        crate::RendezvousMediator::restart();
    }
}

/// Handles `--join <link or code>` and a support link as the only argument.
/// None lets `core_main` go on.
pub fn core_main_hook(args: &[String]) -> Option<Option<CoreMainAction>> {
    if let Some(action) = install_companion_command(args) {
        return Some(action);
    }
    // A quick support file started on a computer with the installed
    // Companion: the Companion runs the session with the computer's own ID
    if is_quick_support() {
        let link = PENDING
            .lock()
            .unwrap()
            .as_ref()
            .filter(|invite| invite.kind == Some(Kind::Support))
            .and_then(Invite::deep_link);
        if link.map_or(false, |link| companion::hand_to_companion(&link)) {
            return Some(None);
        }
    }
    let text = invite_argument(args)?;
    let invite = match link::parse(text) {
        Ok(invite) => invite,
        Err(_) if args[0] == "--join" => exit_with(&OnboardError::NotALink, ""),
        Err(_) => return None,
    };
    match invite.kind {
        Some(Kind::Support) if !is_quick_support() && companion::installed() => {
            Some(open_in_companion(text))
        }
        Some(Kind::Support) => Some(start_quick_support_process(invite)),
        _ if args[0] == "--join" => Some(cli_join(invite)),
        _ => None,
    }
}

/// A support link of its own server opened in the installed Companion (a
/// browser link): the service runs the session and the Companion's window
/// shows it.
fn open_in_companion(text: &str) -> Option<CoreMainAction> {
    if let Some(link) = companion::own_support_link(text) {
        companion::ask_service(json!({ "do": "start", "link": link }));
    }
    if crate::check_process("", true) {
        // The window that runs comes up for the session
        return None;
    }
    Some(CoreMainAction::StartUi(Vec::new()))
}

/// Prints for the command line. On Windows, where the client has no console
/// of its own, see cli_output.rs (L521).
fn say(text: &str) {
    say_to(text, false);
}

fn say_to(text: &str, error: bool) {
    #[cfg(windows)]
    if cli_output::say(&mut cli_output::Process, text, error) == cli_output::Channel::MessageBox {
        crate::platform::message_box(text);
    }
    #[cfg(not(windows))]
    if error {
        eprintln!("{text}");
    } else {
        println!("{text}");
    }
}

fn exit_with(err: &OnboardError, server: &str) -> ! {
    say_to(&err.message(server), true);
    std::process::exit(1);
}

/// `--join` with a join link or code: joins, prints the result and exits.
fn cli_join(invite: Invite) -> Option<CoreMainAction> {
    #[cfg(any(target_os = "linux", target_os = "macos"))]
    let _user_main_ipc_scope = (crate::platform::is_installed() && crate::platform::is_root())
        .then(crate::ipc::UserMainIpcScope::new);
    let server = invite
        .console
        .clone()
        .or_else(known_console)
        .map(|c| c.host_port())
        .unwrap_or_default();
    match join_now(invite.console, &invite.code) {
        Ok((joined, answered)) => {
            say(&joined_line(&answered, &joined.device_name, &Config::get_id()));
            None
        }
        Err(err) => exit_with(&err, &server),
    }
}

/// A support link: runs this process as the quick support app, with the
/// server in this process. Without a screen (Linux without a display) the
/// person answers in the terminal.
fn start_quick_support_process(invite: Invite) -> Option<CoreMainAction> {
    let Some(console) = invite.console.clone().or_else(known_console) else {
        exit_with(&OnboardError::NeedsServer, "");
    };
    std::thread::spawn(|| crate::start_server(false, false));
    start_support(console, invite.code);
    if has_screen() {
        return Some(CoreMainAction::StartUi(Vec::new()));
    }
    run_in_terminal();
    None
}

fn has_screen() -> bool {
    #[cfg(target_os = "linux")]
    {
        let set = |name: &str| std::env::var(name).map_or(false, |v| !v.is_empty());
        set("DISPLAY") || set("WAYLAND_DISPLAY")
    }
    #[cfg(not(target_os = "linux"))]
    true
}

/// Quick support in a terminal: the consent question on stdin, then
/// "end" stops the session.
fn run_in_terminal() {
    use std::io::BufRead;
    let (lines_tx, lines_rx) = mpsc::channel::<String>();
    std::thread::spawn(move || {
        for line in std::io::stdin().lock().lines().map_while(Result::ok) {
            if lines_tx.send(line).is_err() {
                break;
            }
        }
    });
    let mut shown = State::default();
    loop {
        let state = STATE.get();
        if state != shown {
            print_terminal_state(&state, &shown);
            shown = state.clone();
        }
        match state.phase {
            Phase::SupportEnded | Phase::SupportExpired => return,
            Phase::SupportConnecting if state.error.is_some() => std::process::exit(1),
            _ => {}
        }
        // Lines typed before the question are kept for it.
        let takes_input = matches!(
            state.phase,
            Phase::SupportConsent | Phase::SupportWaiting | Phase::SupportInSession
        );
        if !takes_input {
            std::thread::sleep(Duration::from_millis(250));
            continue;
        }
        if let Ok(line) = lines_rx.recv_timeout(Duration::from_millis(250)) {
            let line = line.trim().to_ascii_lowercase();
            match state.phase {
                Phase::SupportConsent => {
                    consent(line == "y" || line == "yes", Grants::default())
                }
                _ if matches!(line.as_str(), "end" | "stop" | "q") => end_support(),
                _ => {}
            }
        }
    }
}

fn print_terminal_state(state: &State, before: &State) {
    let supporter = state.supporter_name.clone().unwrap_or_default();
    let server = state.server.clone().unwrap_or_default();
    let new_error = state.error.is_some() && state.error != before.error;
    if state.phase == before.phase && !new_error {
        return;
    }
    match (state.phase, state.error.as_deref()) {
        (Phase::SupportConnecting, None) => println!("Getting your support session ready ({server})"),
        (Phase::SupportConnecting, Some(_)) => {
            println!("{}", state.error_text.clone().unwrap_or_default())
        }
        (Phase::SupportConsent, _) => {
            let company = state
                .company
                .as_ref()
                .map(|c| format!(" from {c}"))
                .unwrap_or_default();
            println!("{supporter}{company} wants to see your screen to help you.");
            println!(
                "If you allow it, {supporter} can see your screen and use your mouse and keyboard. Copying text and sending files stay off."
            );
            println!("Allow? Type y and press Enter. Anything else declines.");
        }
        (Phase::SupportWaiting | Phase::SupportInSession, Some(_)) if new_error => {
            println!("{}", state.error_text.clone().unwrap_or_default())
        }
        (Phase::SupportWaiting, _) => {
            println!("Waiting for {supporter} to connect. Type end and press Enter to stop.")
        }
        (Phase::SupportInSession, _) => println!("{supporter} is connected."),
        (Phase::SupportEnded, Some("declined")) => println!("You declined. {supporter} has been told."),
        (Phase::SupportEnded, _) => println!("The session has ended."),
        (Phase::SupportExpired, _) => {
            println!("This link has expired. Support links work for one hour and only once.")
        }
        _ => {}
    }
}

#[cfg(test)]
mod tests;
