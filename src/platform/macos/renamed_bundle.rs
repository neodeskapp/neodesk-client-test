//! The app bundles of the names before the rename on a Mac (hbb_common
//! config/app_rename.rs): NeoDesk Desktop was "NeoDesk Client.app", NeoDesk
//! Companion was "NeoDesk Support Agent.app" (the console's install script)
//! or "NeoDesk Client.app" (the Support Agent's tarball dragged in by hand).
//! All of them have the bundle id the new app has, so the launchd jobs
//! (`sk.neode.neodesk_service`, `sk.neode.neodesk_server`) keep their labels
//! and only their program paths change.
//!
//! - The new app's first start ends the old bundle's processes of the
//!   person and moves the old bundle to the Trash when the person may.
//! - Launchd plists that start another bundle count as not installed, so
//!   the daemon install (the admin prompt the app already shows) writes
//!   them for the new bundle, restarts the jobs and removes the old bundle
//!   as root ([`root_cleanup_script`]).
//!
//! This file uses nothing but std, so its tests also run on their own:
//! `rustc --edition 2021 --test src/platform/macos/renamed_bundle.rs`.

/// Where macOS apps are installed.
pub const APPLICATIONS: &str = "/Applications";

/// The bundle path of the app `name`: `/Applications/<name>.app`.
pub fn bundle_of(name: &str) -> String {
    format!("{APPLICATIONS}/{name}.app")
}

/// The bundle a launchd plist starts its program from: the
/// `/Applications/<name>.app` of its first path there. None for a plist
/// without one.
pub fn plist_bundle(plist: &str) -> Option<String> {
    let start = plist.find(&format!("{APPLICATIONS}/"))?;
    let rest = &plist[start..];
    let end = rest.find(".app")? + ".app".len();
    let bundle = &rest[..end];
    // The bundle is the folder right below /Applications
    let name = &bundle[APPLICATIONS.len() + 1..];
    (!name.contains('/') && !name.contains('<') && name.len() > ".app".len())
        .then(|| bundle.to_owned())
}

/// Whether launchd plists (daemon, agent) start the bundle `bundle`.
pub fn plists_start(plists: &[&str], bundle: &str) -> bool {
    plists
        .iter()
        .all(|plist| plist_bundle(plist).as_deref() == Some(bundle))
}

/// The old bundles the app `app_name` replaces, given the bundle the
/// launchd plists start (`plist_bundle`): the bundle of its old name, and
/// for the Companion also "NeoDesk Client.app" when the plists start it (the
/// Support Agent's tarball installed by hand). Never the app's own bundle.
pub fn renamed_bundles(
    app_name: &str,
    old_name: Option<&str>,
    plist_bundle: Option<&str>,
) -> Vec<String> {
    let own = bundle_of(app_name);
    let mut out = Vec::new();
    if let Some(old) = old_name {
        out.push(bundle_of(old));
    }
    if let Some(started) = plist_bundle {
        let known_old = ["NeoDesk Client", "NeoDesk Support Agent"]
            .iter()
            .any(|name| bundle_of(name) == started);
        if known_old && !out.iter().any(|b| b == started) {
            out.push(started.to_owned());
        }
    }
    out.retain(|bundle| *bundle != own);
    out
}

/// A shell string in single quotes.
pub fn sh_quote(text: &str) -> String {
    format!("'{}'", text.replace('\'', "'\\''"))
}

/// The lines the daemon install runs as root for the old bundles: for each
/// that is there and has the bundle id `bundle_id`, its processes end and it
/// is removed. Bundles of another app are left alone.
pub fn root_cleanup_script(bundles: &[String], bundle_id: &str) -> String {
    let mut out = String::new();
    for bundle in bundles {
        let b = sh_quote(bundle);
        let id = sh_quote(bundle_id);
        let macos = sh_quote(&format!("{bundle}/Contents/MacOS/"));
        out.push_str(&format!(
            "if [ -d {b} ] && [ \"$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' {b}/Contents/Info.plist 2>/dev/null)\" = {id} ]; then /usr/bin/pkill -f {macos} || true; rm -rf {b}; fi;"
        ));
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    const DAEMON: &str = r#"<plist version="1.0"><dict>
    <key>Label</key><string>sk.neode.neodesk_service</string>
    <key>ProgramArguments</key><array>
        <string>/bin/sh</string><string>-c</string>
        <string>/Applications/NeoDesk Client.app/Contents/MacOS/service</string>
    </array>
    <key>WorkingDirectory</key><string>/Applications/NeoDesk Client.app/Contents/MacOS/</string>
</dict></plist>"#;

    fn agent(bundle: &str, exe: &str) -> String {
        format!(
            "<array><string>{bundle}/Contents/MacOS/{exe}</string><string>--server</string></array>"
        )
    }

    #[test]
    fn a_plist_names_the_bundle_it_starts() {
        assert_eq!(
            plist_bundle(DAEMON).as_deref(),
            Some("/Applications/NeoDesk Client.app")
        );
        assert_eq!(
            plist_bundle(&agent("/Applications/NeoDesk Desktop.app", "NeoDesk Desktop")).as_deref(),
            Some("/Applications/NeoDesk Desktop.app")
        );
        assert_eq!(plist_bundle("<string>/usr/bin/true</string>"), None);
        assert_eq!(plist_bundle("<string>/Applications/Foo/Bar.app</string>"), None);
    }

    #[test]
    fn plists_of_the_old_bundle_are_not_the_new_apps() {
        let new = bundle_of("NeoDesk Desktop");
        let old_agent = agent("/Applications/NeoDesk Client.app", "NeoDesk Client");
        assert!(!plists_start(&[DAEMON, &old_agent], &new));
        let new_daemon = DAEMON.replace("NeoDesk Client", "NeoDesk Desktop");
        let new_agent = agent(&new, "NeoDesk Desktop");
        assert!(plists_start(&[&new_daemon, &new_agent], &new));
        // One of the two still at the old bundle: not installed
        assert!(!plists_start(&[&new_daemon, &old_agent], &new));
    }

    #[test]
    fn the_old_bundles_are_the_old_names_and_never_the_apps_own() {
        assert_eq!(
            renamed_bundles("NeoDesk Desktop", Some("NeoDesk Client"), None),
            ["/Applications/NeoDesk Client.app"]
        );
        assert_eq!(
            renamed_bundles(
                "NeoDesk Desktop",
                Some("NeoDesk Client"),
                Some("/Applications/NeoDesk Client.app")
            ),
            ["/Applications/NeoDesk Client.app"]
        );
        // The Companion: the console's install script's bundle, and the
        // Support Agent's tarball as NeoDesk Client.app when it runs the jobs
        assert_eq!(
            renamed_bundles("NeoDesk Companion", Some("NeoDesk Support Agent"), None),
            ["/Applications/NeoDesk Support Agent.app"]
        );
        assert_eq!(
            renamed_bundles(
                "NeoDesk Companion",
                Some("NeoDesk Support Agent"),
                Some("/Applications/NeoDesk Client.app")
            ),
            [
                "/Applications/NeoDesk Support Agent.app",
                "/Applications/NeoDesk Client.app"
            ]
        );
        // A bundle of another app the jobs start is not taken
        assert_eq!(
            renamed_bundles(
                "NeoDesk Companion",
                Some("NeoDesk Support Agent"),
                Some("/Applications/Other.app")
            ),
            ["/Applications/NeoDesk Support Agent.app"]
        );
        assert!(renamed_bundles(
            "NeoDesk Desktop",
            None,
            Some("/Applications/NeoDesk Desktop.app")
        )
        .is_empty());
        assert!(renamed_bundles("Acme Remote", None, None).is_empty());
    }

    #[test]
    fn the_root_cleanup_checks_the_bundle_id_before_it_removes() {
        let script = root_cleanup_script(
            &["/Applications/NeoDesk Client.app".to_owned()],
            "sk.neode.neodesk",
        );
        assert_eq!(
            script,
            "if [ -d '/Applications/NeoDesk Client.app' ] && [ \"$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' '/Applications/NeoDesk Client.app'/Contents/Info.plist 2>/dev/null)\" = 'sk.neode.neodesk' ]; then /usr/bin/pkill -f '/Applications/NeoDesk Client.app/Contents/MacOS/' || true; rm -rf '/Applications/NeoDesk Client.app'; fi;"
        );
        assert_eq!(sh_quote("it's"), "'it'\\''s'");
        assert_eq!(root_cleanup_script(&[], "sk.neode.neodesk"), "");
    }
}
