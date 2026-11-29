The NeoDesk apps have new names. NeoDesk Client is now **NeoDesk Desktop**, and the Support Agent, the receiver app and NeoDesk Quick Support are now one app, **NeoDesk Companion**, with its own [`companion-v*` releases](https://github.com/neodeskapp/neodesk-client/releases). This candidate updates NeoDesk Client 1.5.0 in place on Windows, macOS and Linux: the computer keeps its ID, its server and its settings. It also lets staff the server vouches for connect without asking, when the organization's policy allows it.

## The new names

| Before | Now |
|---|---|
| NeoDesk Client | NeoDesk Desktop |
| NeoDesk Support Agent, receiver app, NeoDesk Quick Support | NeoDesk Companion |

- The file names of Desktop's packages stay as they were (`neodesk-1.6.0-rc.1-windows-x86_64.msi` and so on), and so do the Linux package `neodesk`, the program `/usr/bin/neodesk` and the service `neodesk.service`.
- The macOS bundle identifier stays `sk.neode.neodesk`.
- The Companion's releases are tagged `companion-v*` (before: `support-v*`) and continue its numbers: [companion-v0.0.13](https://github.com/neodeskapp/neodesk-client/releases/tag/companion-v0.0.13) comes out with this candidate.

## Updating from 1.5.0

Tested on GitHub's runners from the released 1.5.0 packages, with a NeoDesk server 3.6.0 in the same job.

- **Windows, MSI:** run the new MSI, or let NeoDesk's own update do it. It replaces NeoDesk Client: the app moves to `C:\Program Files\NeoDesk Desktop`, the service is now "NeoDesk Desktop", the Start menu folder, shortcuts and the entry in Settings › Apps say NeoDesk Desktop, and the old folder, service and entry are gone. A desktop shortcut you had left out stays left out. `neodesk://` links open the new app.
- **Windows, exe install:** the new exe installs over the old one in the same way, with `--silent-install` too.
- **macOS:** the app is now `NeoDesk Desktop.app`. The update inside 1.5.0 can't install it, because 1.5.0 looks for `NeoDesk Client.app` in the disk image. Download the dmg, drag NeoDesk Desktop to Applications and start it once. The builds are not notarised, and macOS asks for Screen Recording, Accessibility and Input Monitoring again after every update.
- **Linux:** nothing to do. apt, dnf and zypper update the package `neodesk` as usual, and the launcher entry now says NeoDesk Desktop.
- **Everywhere:** the settings folder named after the app is copied to the new name at the first start (on Linux the service's settings move from `/root/.config/neodeskclient` to `/root/.config/neodeskdesktop`). The old folder stays, so 1.5.0 started again still finds its settings.

## What's new since 1.5.0

### Staff the server vouches for

- When the organization's policy allows unattended access, a helper the server confirms for this computer and this session connects without the person clicking Allow, also at the lock screen. The computer checks the rule with its own copy of the policy first. The person sees a notification with the helper's name and company.
- NeoDesk Desktop follows the organization's session approval too: with "ask always" every session needs the person's Allow, and a login with a password is refused.
- Both need a server newer than 3.6.0 that answers the caller check; with 3.6.0 nothing changes.

### Packages

- The Linux packages no longer look for libraries in a folder of the build machine first.
- Stable releases can also be packaged for the AUR, Chocolatey and Scoop, and their winget manifests submitted. The pushes wait for their keys; nothing is published there yet.
- `packaging/flatpak` has the metainfo, desktop file and icon a Flathub build needs.

## What still works from before

- Quick support files named `NeoDesk-QuickSupport-<server>-<code>.exe` start a quick support session as before; `NeoDesk-Companion-<server>-<code>.exe` does too.
- An install-time file with `receiver=Y` from an earlier silent install is read as before; new ones say `companion=Y`.
- The MSI properties stay SERVER, KEY, API, TOKEN and GROUP.
- Consoles of NeoDesk 3.6.0 keep building Companion bundles: `support-build.yml` stays, with the old artifact and file names.

## Known issues

- On macOS the old `NeoDesk Client.app` and its launch items stay after the update. Move the old app to the Trash after NeoDesk Desktop has started once.
- The builds for macOS are not notarised, so macOS warns at the first start and asks for the privacy permissions again after each update.
- On Linux and macOS, the computer's key, the stored permanent password and the two-factor secret are still in the signed-in person's own config file. On Windows they stay in NeoDesk's service.
- The MSI is in English only.
