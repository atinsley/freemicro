# FreeMicro.app

FreeMicro as one Mac app: it sits in the menu bar, it runs the pad service
itself, and you can change common settings from its menus. The full pad
editor opens in a window of its own.

## Build and install

```sh
./.venv/bin/pip install briefcase      # once
./scripts/build_app.sh                 # builds, signs, installs ~/Applications/FreeMicro.app
open ~/Applications/FreeMicro.app
```

The bundle carries its own Python, from Briefcase's support package. Nothing
depends on pipx or Homebrew Python at runtime. The app is named `app` in
`[tool.briefcase]`, so its bundle identifier is `com.freemicro.app`. Its
startup module is the two-line shim in `packaging/app/`, which runs
`freemicro.app_main`.

To regenerate the icon, run `python3 packaging/make_icon.py`.

### Keeping permissions across rebuilds

By default the app is ad-hoc signed, and an ad-hoc signature changes with
every build. macOS may then ask for Input Monitoring and Accessibility again.
To avoid that, create a stable identity once:

1. Open Keychain Access.
2. Choose Certificate Assistant → Create a Certificate….
3. Name it **FreeMicro Local**, with Identity Type *Self Signed Root* and
   Certificate Type *Code Signing*.

`build_app.sh` uses this identity whenever it exists. You can pick a
different one with `FREEMICRO_SIGN_IDENTITY`.

## First launch

On first launch, the app does three things:

1. **Retires the old agents.** `com.freemicro.daemon`, and the on-connect
   agent if it's installed, are booted out. Each plist is kept as
   `*.plist.bak`.
2. **Installs the login item.** It adds `~/Library/LaunchAgents/com.freemicro.app.plist`,
   so the app starts at login. Quitting exits cleanly, so launchd leaves it
   alone until the next login; a crash is restarted. Use **Open at Login**
   in the menu to turn this off or on.
3. **Starts the pad service.** It runs as a child process,
   `FreeMicro --daemon`. If the service crashes, the app restarts it with a
   backoff of 1 s, 2 s, 4 s and so on, up to 60 s. The service logs to
   `~/.freemicro/logs/daemon.log`; open it with **Show Log**.

Then grant the permissions. Because the service is the app's child, macOS
attributes everything to **FreeMicro**:

| Permission | Used for | Where |
|---|---|---|
| Input Monitoring | reading the pad | Privacy & Security → Input Monitoring |
| Accessibility | sending keys and scrolling | Privacy & Security → Accessibility |
| Automation | switching apps (asked on first use) | Privacy & Security → Automation |

After granting, choose **Restart Pad Service**.

## The menu

| Menu | What it changes in `~/.freemicro/keymap.json` |
|---|---|
| Keys ▸ *key* | That key's binding under **All apps**. You can pick a preset, or any action already used elsewhere in your keymap. |
| Keys ▸ In *profile* ▸ *key* | A per-app override. **Same as all apps** removes the override. |
| Dial | Scroll direction and speed. Writes both `ENC_CW` and `ENC_CC`. |
| Stick | `joystick.mode` (flick directions or mouse pointer) and `invert_y`. |
| Lighting | LED control, rainbow while MIC is held, low-battery alert, and brightness for every state. |

Every change goes through the same validated, merge-only save the web editor
uses. The previous file is kept as `keymap.json.bak`, and the running service
reloads the file within a second.

**Configure Pad…** opens the full editor in a native window. While it's open,
the pad service is paused, because the editor's live preview needs the pad to
itself. The service resumes when you close the window.

## Command line inside the app

```sh
~/Applications/FreeMicro.app/Contents/MacOS/FreeMicro --cli doctor
```

`--cli` accepts any `freemicro` subcommand, which then runs with the app's
own Python.

## Going back to the CLI setup

1. Quit FreeMicro.
2. Turn off **Open at Login**, or delete `~/Library/LaunchAgents/com.freemicro.app.plist`.
3. Rename `com.freemicro.daemon.plist.bak` back to `com.freemicro.daemon.plist`.
4. Run:

```sh
launchctl bootstrap gui/$UID ~/Library/LaunchAgents/com.freemicro.daemon.plist
```
