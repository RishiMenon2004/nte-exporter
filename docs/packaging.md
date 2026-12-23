# Building and releasing

PyInstaller turns the project into standalone programs. It can only build for the system
it runs on, so releases are built on GitHub Actions, one job per system.

## Build locally

On Windows, this creates the virtual environment, installs what's needed, and builds and
tests both programs:

```powershell
.\tools\build-windows.cmd
```

On any system, from an activated [development environment](development.md#set-up):

```bash
pip install -e ".[build,gui]"
python -m PyInstaller --clean --noconfirm "packaging/NTE History Exporter.spec"
python -m PyInstaller --clean --noconfirm "packaging/NTE History Exporter GUI.spec"
```

The results are in `dist/`:

| System | Command line | App |
| ------ | ------------ | --- |
| Windows | `nte-history-exporter.exe` | `nte-history-exporter-gui.exe` |
| Linux | `nte-history-exporter` | `nte-history-exporter-gui` |
| macOS | `nte-history-exporter` | `NTE History Exporter.app` |

On Linux, the app also needs `gir1.2-girepository-3.0` (its Ubuntu name) at build time.
Without it, PyInstaller only prints `Namespace GIRepository not available` warnings, but the
finished app hangs when its window closes.

### Test a build

Run the command-line build with `--help`. The app has no console, so it has
`--smoke-test`: it loads the page in a hidden window, then exits with 0 if the page reached
Python, or 1 if that failed or took over 60 seconds. On Windows run it with `start /wait`,
and on Linux without a display use `xvfb-run`.

### What's in a build

- **Included:** Python, the mapping files, the page in `gui/web/`, and pywebview's
  libraries.
- **Not included:** Npcap or libpcap, and the web engine. The user's system provides those;
  see [Installation](install.md).
- **Icons:** `packaging/icon.png` for the app and `packaging/icon_cli.png` for the command
  line. Keep them square, ideally 1024x1024. Linux programs can't have one.

## Release

1. Change the version in all of these:
   - `pyproject.toml`
   - `src/nte_history_exporter/__init__.py`
   - `src/nte_history_exporter/constants.py`
   - `tests/test_export_contract.py`
   - the example in `docs/export-format.md`
2. Push to `main`.

**Pushing a change to `pyproject.toml` on `main` starts the release.** If its version is
higher than the latest tag, `.github/workflows/release.yml` tests, builds and smoke-tests
everything, then publishes `v<version>`. If not, it stops without releasing. You can also
run it by hand from the Actions tab.

Release notes list every commit since the last release, including its description, so write
commit messages with that in mind.

### Test builds

Run the Release workflow on any other branch to publish a `dev-v<version>` pre-release.
Running it again replaces that pre-release. The app's update check ignores pre-releases.

### Release files

Two things depend on these names, so don't change them on their own:

- The README links to `nte-history-exporter.exe`, `-linux` and `-macos`, and
  `nte-history-exporter-gui.exe`, `-gui-linux` and `-gui-macos.zip`.
- The [updater](gui.md#updates) downloads the `-gui` files. On macOS it uses the versioned
  zip, `nte-history-exporter-gui-v<version>-x86_64-apple-darwin.zip`.

The macOS app is zipped with `ditto` on the machine that built it, because uploading it
unzipped would lose the permissions and links it needs.

## Wiki

The [GitHub wiki](https://github.com/RishiMenon2004/nte-exporter/wiki) is generated from
`docs/` whenever a change to it reaches `main`. Edit the files here, because changes made
on the wiki are overwritten. To add a page, also list it in `DOC_PAGES` and `SIDEBAR` in
`tools/sync_wiki.py`.
