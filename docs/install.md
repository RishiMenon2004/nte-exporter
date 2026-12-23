# Installation

Reading network traffic needs special permission, which is why setup differs on each
system. Get the files from the
[latest release](https://github.com/RishiMenon2004/nte-exporter/releases/latest).

| System | App | Command line |
| ------ | --- | ------------ |
| Windows | `nte-history-exporter-gui.exe` | `nte-history-exporter.exe` |
| Linux | `nte-history-exporter-gui-linux` | `nte-history-exporter-linux` |
| macOS | `nte-history-exporter-gui-macos.zip` | `nte-history-exporter-macos` |

All builds are x86_64. Apple Silicon Macs run them through Rosetta 2.

## Windows

1. Install [Npcap](https://npcap.com/) with its default options.
2. Double-click the exe. It isn't code-signed, so Windows may warn you the first time.
   Choose **More info**, then **Run anyway**.

Exports go to `exports\` next to the exe.

- **Without Npcap:** right-click the exe and choose **Run as administrator**. The
  exporter then uses Windows raw sockets.
- **The app's window doesn't open:** it needs the Microsoft Edge WebView2 Runtime, which
  Windows 11 and most updated Windows 10 installs already have.

## Linux

You need libpcap (`libpcap0.8` on Debian and Ubuntu, `libpcap` on Fedora and Arch). The
app also needs WebKitGTK (`libwebkit2gtk-4.1`).

Let the file capture traffic, then run it as your normal user:

```bash
chmod +x ./nte-history-exporter-gui-linux
sudo setcap cap_net_raw,cap_net_admin=eip ./nte-history-exporter-gui-linux
./nte-history-exporter-gui-linux
```

This hasn't been tested on every distribution. If it fails, run the app with `sudo -E` in
an X11 session; many desktops, and Wayland in particular, won't show windows from apps
started with `sudo`. The command-line version can simply be run with `sudo`.

Exports go to `exports/` in the folder you started from. If the app can't write there, it
uses `~/NTE History Exporter/exports/`.

## macOS

1. Unzip the download and move **NTE History Exporter.app** to Applications.
2. The app isn't signed, so macOS blocks the first launch. Right-click it, choose
   **Open**, then **Open** again. Or clear the block from Terminal:

   ```bash
   xattr -dr com.apple.quarantine "/Applications/NTE History Exporter.app"
   ```

3. Start it from Terminal so it's allowed to capture:

   ```bash
   sudo "/Applications/NTE History Exporter.app/Contents/MacOS/nte-history-exporter-gui"
   ```

To open it by double-clicking instead, give your user access to the capture devices.
Wireshark's installer includes **ChmodBPF**, which does this.

Exports go to `~/Documents/NTE History Exporter/exports/`.

For the command-line version, run `chmod +x ./nte-history-exporter-macos`, then start it
with `sudo`. It saves to `exports/` in the folder you started from.

## Nothing is captured

If the exporter is listening but no pages appear, it may be watching the wrong network,
which can happen on a VPN. Enter your computer's local IPv4 address under **Advanced >
Interface IP**, or pass `--interface-ip` on the command line.

If that doesn't help, see [Debugging captures](capture-diagnostics.md).
