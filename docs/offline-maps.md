# Offline street maps

The Map tab can draw streets from a map file on your device. No server is asked for anything while you look at it.
You need one file in the PMTiles format. This page shows how to cut one out of the free Protomaps world map.

## 1. Cut out your area (on a computer)

1. Download the `pmtiles` command-line tool for your system from
   [github.com/protomaps/go-pmtiles/releases](https://github.com/protomaps/go-pmtiles/releases). It is a single program, nothing to install.
2. In Unidentified, open the Map tab, move the map so that it shows the area you want and open
   **How to get an offline street map** below it. The command is there, filled in for that area. It looks like this:

   ```sh
   pmtiles extract https://build.protomaps.com/20261228.pmtiles area.pmtiles --bbox=8.60,49.80,8.72,49.94
   ```

   - `20261228` is the day of the build. Daily builds are kept for about a week. If the server answers 404, take a newer
     name from [maps.protomaps.com/builds](https://maps.protomaps.com/builds).
   - `--bbox` is west,south,east,north in degrees. `--region=area.geojson` takes a polygon instead.
   - `--maxzoom=14` makes the file about half as big. All streets are still there, single houses are not. `--maxzoom=13` has
     main roads only: most residential streets start at level 14. The app enlarges the last level when you zoom in further.
   - `--dry-run` shows how much would be downloaded, without downloading it.
3. Only the tiles of your area are downloaded (world build: 140 GB; your part: see below).

### How big does it get?

Measured on the build of 2026-12-29 (compressed tile data inside the box):

| Area | Box | All levels (0–15) | `--maxzoom=14` | `--maxzoom=13` |
| --- | --- | --- | --- | --- |
| Darmstadt, 11 × 12 km | 8.58,49.82,8.73,49.925 | 7 MB | 4 MB | 3 MB |
| Berlin, 47 × 39 km | 13.08,52.33,13.77,52.68 | 83 MB | 31 MB | 15 MB |
| London, 62 × 48 km | -0.55,51.27,0.35,51.70 | 143 MB | 61 MB | 28 MB |
| Hesse, 178 × 252 km | 7.77,49.39,10.24,51.66 | 737 MB | 357 MB | 184 MB |

For a phone, a city with all levels or a small state with `--maxzoom=14` works out well.

## 2. Load it

- **Any device:** Map tab → **Load map file…** → choose `area.pmtiles`. Dropping the file on the map or choosing it in
  the Import dialog does the same.
- **iPhone / iPad:** send the file with AirDrop and save it to Files, or copy it there with a cable (Finder), or put it in
  iCloud Drive. Then press **Load map file…** in the app.
- **Android:** copy it by USB or any file-sharing app, then press **Load map file…**.

The map is usable at once. In the background the app copies the file into its own storage, so you can delete the original
once the line below the map says *kept on this device*. After that the map is there at every start.

If it does not fit, the app says how much room there is. The map still works until you close the app.
Loading another file replaces the stored one. There is one map at a time. For several areas in one file, draw them as polygons in
one GeoJSON file and cut them out together with `--region`. (`pmtiles merge` cannot join two extracts: it refuses files that
share a tile, and all of them hold the overview tiles of the world.)

**Remove map** below the map deletes the copy. So does **Settings → Erase everything**; **Delete my history** leaves the map.

Private windows and some embedded viewers have no storage: the map works there, but it is not kept.
In a normal browser tab the browser may clear stored files when the disk is nearly full; the app asks it not to.

## 3. Who learns what

| Step | Who | What they can see |
| --- | --- | --- |
| Running `pmtiles extract` | the host of build.protomaps.com, your internet provider | your IP address and the time; the host also sees which parts of the world file you fetched, which gives away the area roughly |
| Downloading the tool | GitHub | that this IP address downloaded it |
| Loading and viewing the map | nobody | nothing is sent: no tiles, fonts, icons or statistics |
| **Street tiles** (the tick box, off by default) | openstreetmap.org | your IP address, every place you look at, and that this app is asking: the web version sends the address it was opened from (`Origin`), and Android's web view may add the name of the app to every request, which the app cannot switch off. Not used while an offline map is shown |

To give away less in the first step, cut out a much larger area than you need (a state instead of your suburb), or run the
command on another network. One download serves any number of devices.

On the device itself the map file and its name show which area you are interested in. They stay in the app's private storage
until you remove them. If you hand a file over through the share sheet, the app deletes the system's copy as soon as it has
read the map. On the iPhone the file chooser makes a copy too; the app deletes it when it has stored the map, or at its next
start.

## What files work

- PMTiles **version 3** with **vector (MVT)** tiles, not compressed or compressed with gzip. Picture tiles, Brotli and
  Zstandard are refused with a message.
- Layers of the **Protomaps basemap** (version 4; the names of version 3 are also understood) or of **OpenMapTiles**.
- Safari / iOS 16.4 or newer is needed for gzip. Older versions show a message.

Not drawn: points of interest, house numbers, 3D, curved street names. Names are shown in the local language.
Where the file has no detailed tiles, the coarser ones it holds are enlarged and the map says *few details here*; where
there is nothing at all, the kilometre grid stays.

## Licence

Map data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), available under the Open Database License
(ODbL). The Protomaps basemap is a work produced from it. The credit is drawn on the map whenever such data is shown; keep
it when you publish a screenshot.

## For developers

Two sections in `www/index.html`, without dependencies:

- `vectorMapCore()` reads the file, decodes tiles and paints pictures. It is self-contained because its own source text is
  started as a worker (a `blob:` URL: a Content-Security-Policy for the page would need `worker-src blob:`). Where workers
  are blocked, the same code runs on the page.
- `OfflineMap` opens, stores and removes the file, keeps the finished pictures (at most 20 million pixels) and places the names.

The file is treated as hostile: directory depth, entries, sizes before and after unpacking, layers, features, points and
names are limited, a damaged tile is skipped, and a file that keeps the painter busy for more than 12 seconds is switched off.

Storage: a file `offline-map-….pmtiles` in the origin's private file system, written by the worker
(`createSyncAccessHandle`, the way Safari supports). Where that is missing, a Blob in IndexedDB (database `unidentified`,
store `data`, key `offlinemap`). `EXT.map.offline` in localStorage remembers name, place and size.

Tests: `node scripts/smoke-map.js`. It builds its own archives, including damaged and hostile ones.
`SMOKE_PMTILES=/path/to/area.pmtiles node scripts/smoke-map.js real` checks a real extract.

Checked in Chromium, Firefox 153 and WebKitGTK 2.54 on a computer. Not yet tried on an iPhone or an Android phone.
