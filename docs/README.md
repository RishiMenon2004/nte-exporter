# Developer docs

NTE History Exporter reads the game's network traffic and turns it into JSON that
tracker sites can import. These docs cover building on those exports and working on
the exporter itself. If you just want to use it, start with the
[project README](../README.md).

## Where to start

**I run a tracker site**

1. [Export format](export-format.md): the JSON files, and how to import them without
   duplicates.
2. [Direct import](direct-import.md): let users send a capture to your site with one
   click.

**I want to work on the exporter**

1. [Development](development.md): set up, run, test, and find the code for a change.
2. [Architecture](architecture.md): how a packet becomes an export.
3. Then the guide for the part you're changing:
   - [Desktop GUI](gui.md)
   - [Mapping updates](mapping-updates.md): reward, achievement and item names
   - [Building and releasing](packaging.md)

**A capture is missing something, or a game update broke decoding**

1. [Debugging captures](capture-diagnostics.md): see why a page was rejected, and
   replay a capture without the game.
2. [Packet format](packet-format.md): what the game sends, byte by byte.
3. [Limitations](limitations.md): gaps that are already known.

## Using the exporter

- [Installation](install.md): setup and permissions on Windows, Linux and macOS
- [Command line](cli.md): options and output files
