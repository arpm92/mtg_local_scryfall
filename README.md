# MTG Collection Enricher

This standard-library Python CLI adds Scryfall Oracle rules data to a ManaBox collection CSV while preserving every original row and column. It writes a separate enriched collection and an unmatched-card review report; it never overwrites the input file.

## Requirements and setup

Python 3.9 or newer is required. The project has no external dependencies. Create the local environment once:

```powershell
python -m venv .venv
```

Activate it in Windows CMD:

```cmd
.venv\Scripts\activate.bat
```

Or in PowerShell:

```powershell
.\.venv\Scripts\Activate.ps1
```

Activation is optional if commands use `.\.venv\Scripts\python.exe` explicitly.

## Process a ManaBox collection

Export the collection as CSV, place it in this directory, and pass its filename explicitly:

```powershell
.\.venv\Scripts\python.exe enrich_mtg_collection.py "collection_export.csv"
```

By default, results are saved beside the input as `collection_export_enriched.csv` and `collection_export_unmatched.csv`. Choose exact paths with `--output` and `--unmatched`:

```powershell
.\.venv\Scripts\python.exe enrich_mtg_collection.py "collection_export.csv" --output "MTG_Collection_Enriched.csv" --unmatched "MTG_Collection_Unmatched.csv"
```

The first online run downloads Scryfall's Oracle Cards bulk data into `.scryfall_cache`. A fresh cache is reused for seven days. Force an update with `--refresh`, or prohibit network access and require an existing cache with `--offline`:

```powershell
.\.venv\Scripts\python.exe enrich_mtg_collection.py "collection_export.csv" --refresh
.\.venv\Scripts\python.exe enrich_mtg_collection.py "collection_export.csv" --offline
```

Review the unmatched report after every run. Ambiguous names are intentionally not guessed. Run the automated suite with:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
node tests\test_deck_export.js
```

## Browse and filter the collection

Start the local collection browser after generating `MTG_Collection_Enriched.csv`:

```powershell
.\.venv\Scripts\python.exe collection_web.py
```

Open `http://127.0.0.1:8000/` and stop the server with `Ctrl+C`. Use `--csv PATH` to load another enriched export or `--port 8080` to select another port. The interface searches only your owned cards and supports Scryfall-style filters such as `t:creature c:u mv<=3`, `o:"draw a card"`, `set:mh3`, `is:foil`, `qty>1`, and exclusions such as `-c:r`.

Duplicate collection rows are grouped by Scryfall Oracle identity; quantities are summed and each owned printing remains visible in the card detail dialog.

Use **Import collection CSV** to analyze ManaBox or Mythic Tools exports against the locally cached Scryfall Oracle dataset. Mythic Tools `Container Type` and `Container Name` columns are preserved per card, including for copies already in the collection when you import a full snapshot, so card details can show where each printing is stored. The importer first uses the Oracle bulk index and the `English Name` column as its name fallback. If a row remains unmatched and contains a Scryfall printing ID, it checks that exact printing through Scryfall's Cards API and verifies the returned name and printing details. This also covers tokens and ambiguous names omitted from Oracle Cards bulk data. Choose **Full collection export — update collection** for a complete quantity snapshot; it adds only new cards or increases and ignores copies already recorded. Choose **New set — add these copies** for newly scanned cards; it adds the full quantities even when you already own cards with those names. Re-uploading the exact same file is safe. If a file was first processed as a bulk update, re-uploading that exact file as a new set adds only the copies that the update had skipped. Choose **Deck scan** to add cards and reserve their quantities for a named, read-only scanned deck. The uploaded filename is recorded automatically; add a **Box / storage location** label during upload when the CSV has no per-card container data. Opening a card shows its source file or scanned deck, location label, printing, and quantity per source. Existing collection rows show the original CSV filename when known; older imports made before source tracking may show as earlier imports without a location. Owned collection rows, import history, and saved deck data are stored in SQLite at `outputs/mtg_collection.sqlite3`; the original enriched CSV stays unchanged, and legacy JSON is retained as a migration backup. Use **Undo latest import** in the import dialog to reverse the latest batch; undo is blocked if it would leave a saved deck without its reserved copies. Card details show owned, reserved, and available quantities by saved deck. Removing a scanned deck releases its reservation while keeping the scanned cards in your collection.

## Export a deck list

In **Decks**, choose a deck or build a draft, then select an export format and use **Download list** or **Copy list**. The shared text format uses `Commander`, `Deck`, and `Sideboard` sections with `quantity card name` lines; ManaBox documents this common text-list format, and the same text can be pasted into Moxfield or Archidekt importers. The CSV option is a portable `Section,Quantity,Card Name` table. Exports preserve exact card names and quantities, including double-faced names, but do not include printing/set identifiers because the deck editor stores card names rather than a selected printing.

The `Decks` tab is an owned-card deck builder. Choose Commander, Pauper, Standard, or Legacy, add cards to the appropriate section, then select **Validate & save**. Saved decks can be viewed as image cards or a compact list; the visual board groups cards by Commander, creatures, artifacts, enchantments, instants, sorceries, lands, and other card types. Select any card image to open its uncropped full details. A short deck primer summarizes the main plan, early/mid/late game, and winning conditions. Scryfall token and emblem relationships are collected automatically into a display-only **Tokens & Emblems** section with their creating cards; accessories never count toward deck size or ownership. The delete button beside a saved deck asks for confirmation and moves its JSON, report, and Forge file to `outputs/.trash/` for recovery. The server enforces current Scryfall legality, deck-size, copy and ownership limits, Commander identity, and sideboard limits. Valid decks are saved as JSON, a strategy report, and a Forge `.dck` file under `outputs/<format>/`.

The same tab has a **Deck assistant** panel. When configured, it uses Codex app-server with the server's ChatGPT sign-in and can answer questions about the collection or a saved deck. Replies render common Markdown (headings, lists, tables, links, and code). The **Codex model** selector uses the model catalog reported by app-server and defaults to `gpt-5.6-luna` when available; an empty selection uses Codex's default. A model you select is remembered in that browser. New-deck requests return a validated draft with a **Save deck to Decks** button. Clicking it revalidates ownership and format legality, then saves the deck, report, and Forge file. Requested changes to an existing deck are returned as proposals to review in Decks, then can be simulated from **Decks → Run Forge simulation**. Sign-in data stays in the server-side Codex home and is never sent to the browser. The chat path is optional; the rest of the web app works when Codex is disconnected.

## Playtest saved decks

Load a saved deck in **Decks** and select **Test hand** to shuffle its main-deck copies and draw a seven-card opening hand. The browser supports redraws with the London mulligan, prompts you to bottom one card per mulligan, and lets you draw one card at a time. Commander cards stay in the command zone and never enter the library. Practice state is temporary and does not alter the saved deck.

Select **Battle decks** for a direct Forge matchup between two saved Pauper, Standard, or Legacy decks. Choose up to 10 games; the server validates both lists and stores the results and logs under `outputs/<format>/simulations/<job-id>/`. Commander stays under **Run Forge simulation** and uses a four-player pod with three other saved Commander decks. Forge AI results are preliminary testing evidence, not a competitive strength guarantee.

Completed Forge runs show a per-deck summary in the simulation panel: wins, losses, draws, win rate, completed games, and unresolved results. Detailed game output and logs remain available below the summary. Only completed games count toward win rates; games with an unknown winner are marked unresolved. Forge runs that report unsupported cards are flagged and excluded from completed-game totals, even if Forge prints a winner.

## Format-aware deck architect

The reusable engine and Codex skill live in `.agents/skills/mtg-deck-architect/`. Analyze or build from the command line with:

```powershell
.\.venv\Scripts\python.exe .agents\skills\mtg-deck-architect\scripts\architect.py analyze standard
.\.venv\Scripts\python.exe .agents\skills\mtg-deck-architect\scripts\architect.py build pauper --count 1 --power-target optimized --output-root outputs
.\.venv\Scripts\python.exe .agents\skills\mtg-deck-architect\scripts\architect.py build commander --colors G --commander "Tigra, Feline Fury" --archetype "lifegain +1/+1 counters" --output-root outputs
```

Format rules are configured independently in `formats/commander.yaml`, `formats/pauper.yaml`, `formats/standard.yaml`, and `formats/legacy.yaml` beneath the skill. Refresh the Scryfall cache before a time-sensitive Standard or Legacy build. The server simulation runner validates the selected deck and same-format opponents first, then runs Commander as a four-player pod or Pauper/Standard/Legacy as 1v1. It rotates seat order across up to 10 games and saves result lines and logs under `outputs/<format>/simulations/`. Forge's CLI does not enforce constructed-format bans/legality; the app's independent validator does. Forge AI results are preliminary evidence, and the CLI does not provide a verified sideboard plan for BO3.

## Deploy on a home server with Portainer

The container setup is in `Dockerfile`, `compose.yaml`, and [deploy/README.md](deploy/README.md). It serves the collection UI on port 8015, mounts the enriched CSV and Scryfall cache read-only, and persists SQLite, deck exports, and simulations under the host `outputs/` directory. On first startup, SQLite imports the base collection, legacy import ledger, and saved deck JSON; the legacy files remain in place and a timestamped backup is made under `outputs/backups/`. Copy `.env.portainer.example` to a private `.env.portainer`, set the host paths, and bind only to the server's LAN address. The image installs Java 17 and downloads a pinned Forge release with a SHA-256 check. Codex app-server uses the ChatGPT account signed into its persistent, ignored `.codex-home` directory. The internal web app has no login.
