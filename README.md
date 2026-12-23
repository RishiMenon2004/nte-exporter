<div align="center">

<img src="docs/images/main.png" width="200" alt="NTE History Exporter" />

# NTE History Exporter

Export **Neverness to Everness** pull history, achievements and inventory to JSON
for tracker sites. It reads the game's network traffic, never logs in to your account
and changes nothing in the game.

![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-0078D6)
![Status](https://img.shields.io/badge/status-prototype-orange)

<img src="docs/images/gui-demo.png" width="560" alt="The exporter during a capture" />

</div>

## Download

| System | App | Command line |
| ------ | --- | ------------ |
| Windows | [Download](https://github.com/RishiMenon2004/nte-exporter/releases/latest/download/nte-history-exporter-gui.exe) | [Download](https://github.com/RishiMenon2004/nte-exporter/releases/latest/download/nte-history-exporter.exe) |
| Linux | [Download](https://github.com/RishiMenon2004/nte-exporter/releases/latest/download/nte-history-exporter-gui-linux) | [Download](https://github.com/RishiMenon2004/nte-exporter/releases/latest/download/nte-history-exporter-linux) |
| macOS | [Download](https://github.com/RishiMenon2004/nte-exporter/releases/latest/download/nte-history-exporter-gui-macos.zip) | [Download](https://github.com/RishiMenon2004/nte-exporter/releases/latest/download/nte-history-exporter-macos) |

- **Windows:** Install [Npcap](https://npcap.com/) first, then open the exe. It is
  unsigned, so if Windows warns you, choose **More info** > **Run anyway**.
- **Linux and macOS:** Follow the [setup steps](docs/install.md) first.

## How to use it

1. Open the app **before pressing Start on the game's main menu**, tick what you want
   and click **Start capture**.
2. Log in. Achievements and inventory are only sent at login, and inventory can take
   up to a minute. Pull history still works if you are already in game.
3. For pulls, open each history board and scroll down from page 1, going one page
   further than you need. If a page is missed, close and reopen that board and scroll
   down again.
4. Click **Stop & export**, then choose **Save JSON** or a tracker.

## What it captures

- **Pulls:** Standard Board, Limited Character Board, Arc Miracle Box and Mystery Box.
- **Achievements:** Completed and in progress.
- **Inventory:** Characters, arcs, equipment and other items (off by default).

## Trackers

**Import to Chiz.Pink** sends Standard, Limited and Arc pulls, achievements, and
inventory items with quantities, then opens your browser. Mystery Box pulls,
achievements and your full inventory are saved to files. To keep files of your other
pulls too, choose **Save JSON** first, then click **Chiz.Pink** at the top of the window.

**Import to NTEWiz** saves your files, then opens the site next to your `exports` folder
so you can drag them in.

**Other trackers:** Choose **Save JSON**, then import the files from the `exports` folder.

## Privacy

- Exports contain your user UID and account server, so only share them with trackers
  you trust. They never include passwords, login tokens or IP addresses.
- Captures sent to Chiz.Pink are [encrypted on your computer first](docs/direct-import.md)
  and deleted from its server within 10 minutes.
- The app loads artwork from Chiz.Pink and checks GitHub for updates even if you send
  nothing.

## More

- **Players:** [Installation help](docs/install.md), [Command line](docs/cli.md),
  [Limitations](docs/limitations.md),
  [All releases](https://github.com/RishiMenon2004/nte-exporter/releases)
- **Tracker makers:** [Export format](docs/export-format.md),
  [Direct import](docs/direct-import.md)
- **Developers:** [Developer docs](docs/README.md), [Development](docs/development.md),
  [Architecture](docs/architecture.md)

Contributors: do not commit packet captures, exports or personal account data.
