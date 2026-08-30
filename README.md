# StarHaulerTracker

Real-time dashboard for tracking Star Citizen hauling contracts. StarHaulerTracker watches your `Game.log` in real time, automatically detects accepted contracts, tracks pickup/delivery progress and cargo, and shows it all in a clean local browser dashboard.

Not affiliated with Cloud Imperium Games or Roberts Space Industries. Star Citizen® is a trademark of Cloud Imperium Rights LLC.

![StarHaulerTracker dashboard](starhaulertracker/img/StarHaulerTracker.png)

## Features

- Live-updating dashboard (Active / Completed / Abandoned / Failed contracts) — no page refresh needed
- Automatic parsing of contract acceptance, pickups, deliveries, and completions straight from `Game.log`
- Manual override tools for the gaps the game itself doesn't log: pickup locations, missing delivery destinations/cargo, and a per-objective "skip" flag for bugged or deliberately-unfinished objectives
- Container/box-size breakdown per delivery
- Ship cargo-capacity indicator in the toolbar (used vs. available SCU across your active contracts)
- Manual reward entry, with session stats (SCU completed, reward totals, aUEC/SCU)
- Runs entirely on your own PC — no account, no cloud, no telemetry

## Screenshots

| Delivery Route | Cargo Layout | Ships |
| --- | --- | --- |
| ![Delivery Route tab](starhaulertracker/img/Delivery%20Route.png) | ![Cargo Layout page](starhaulertracker/img/Cargo%20Layout.png) | ![Ships page](starhaulertracker/img/Ships.png) |

## Requirements

- Windows
- Python 3.10+ ([python.org](https://www.python.org/downloads/) — check "Add python.exe to PATH" during install)
- Star Citizen
- [Smart Citizen](https://github.com/Osiris-DevWorks/smart-citizen) mod, configured as described below — StarHaulerTracker's contract title parsing depends on it

### Smart Citizen configuration

Star Citizen's own hauling mission titles don't include the pickup/drop-off route, so StarHaulerTracker can't read it from a stock `Game.log`. The [Smart Citizen](https://github.com/Osiris-DevWorks/smart-citizen) mod rewrites mission titles in-game (and therefore in `Game.log`) to include that route — the parser is built to match its output. Without it, or with different settings, contracts may show as "(untitled contract)" or be missing rank/size/route.

In Smart Citizen's settings, under **Mission Titles → Hauling Missions**, set:

| Setting | Value |
| --- | --- |
| Add route to hauling mission titles | On |
| Placement | After title |
| Route arrow | Arrow (`->`) |
| Title separator | Dash (`-`) |
| Rank separator | Dash (`-`) |
| Location detail | Full address |

Everything else (standardizing names, shortening titles/cargo sizes, tags) is cosmetic and doesn't affect parsing — leave those as you prefer. Expected preview format: `Master - Direct M - Area18, Crusader -> Lorville, Hurston [50 REP]`.

## Getting started

1. Clone or download this repository.
2. Double-click `StarHaulerTracker.bat`.
   - First run sets up a local Python virtual environment and installs dependencies — this takes a minute.
   - The console window checks whether your `Game.log` was found automatically and tells you before it closes.
3. Your browser opens to `http://localhost:8080`. If `Game.log` wasn't found automatically, go to **Settings** and enter the path (or click **Auto-detect**).
4. The app runs in the system tray from then on — right-click the StarHaulerTracker icon to reopen the dashboard or exit.

## How it works

The app tails `Game.log`, parses recognized events (contract acceptance, objective updates, completions) into normalized records, and stores them in a local SQLite database. Because Star Citizen doesn't log everything a hauler needs — pickup locations and, for some contracts, delivery destinations/cargo aren't logged at all — the dashboard lets you fill those gaps in manually; nothing is ever guessed or fabricated on your behalf.

## Data credits

- `cargoTypes.json` (commodities) is sourced from the [StarCitizenWiki API](https://github.com/StarCitizenWiki/API) (MIT licensed), refreshed automatically about once a day. Game data via that project is community-sourced from the game files.
- `starSystems.json` (hauling-relevant locations, grouped by star system and body) and `ships.json` (ship cargo capacities) are hand-curated and maintained by the project author, one star system at a time.

## License

MIT — see [LICENSE](LICENSE).
