# Portainer deployment

This stack packages the collection and deck builder, and installs Codex CLI for the optional chat panel. The enriched collection and Scryfall cache are mounted read-only; SQLite, deck exports, simulation output, and Codex sign-in/session data persist in host directories.

## Prepare the host

1. Put a checkout of this repository on the home server (for example, `E:\repos\mtg`). Keep the collection, `.scryfall_cache`, `outputs`, and `.codex-home` on that host so Docker can bind-mount them. SQLite defaults to `outputs\mtg_collection.sqlite3`. Leave `MTG_DATABASE_PATH` unset for the default, or set it to an in-container path under `/app/outputs`. Do not set it to a Windows host path.
2. Copy `.env.portainer.example` to a server-local `.env.portainer`. Set the Windows paths and the server's LAN address. If using Portainer's Git stack, enter the same values under **Environment variables**.
3. Confirm the enriched CSV and `.scryfall_cache\oracle_cards.jsonl.gz` exist and that `outputs\commander`, `outputs\pauper`, `outputs\standard`, `outputs\legacy`, and `.codex-home` are writable by Docker Desktop. Create the Codex data directory before deploying: `New-Item -ItemType Directory -Force .codex-home`.

On first startup with an empty database, the app imports the enriched CSV rows, legacy `outputs\collection_imports.json` ledger, and saved deck JSON files. It writes a pre-migration copy under `outputs\backups\pre-sqlite-<timestamp>\`. The original CSV and JSON files are retained. After migration, `outputs\mtg_collection.sqlite3` is the live source for collection additions/import history and saved deck records. The compose stack bind-mounts the whole host `MTG_OUTPUT_PATH` directory at `/app/outputs`, so the default in-container database path is `/app/outputs/mtg_collection.sqlite3`. Keep both paths stable across deployments.

## Back up SQLite before updating

Run this in PowerShell on the Docker host while the `mtg-collection` container is running. It uses Python's SQLite backup API inside the container, so SQLite can safely make a consistent online backup. The destination is inside the mounted host `outputs\backups` folder.

```powershell
$BackupName = "mtg_collection-before-update-{0}.sqlite3" -f (Get-Date -Format 'yyyyMMdd-HHmmss')
docker exec mtg-collection python -c 'import os,sqlite3,sys; folder="/app/outputs/backups"; os.makedirs(folder,exist_ok=True); source=sqlite3.connect("/app/outputs/mtg_collection.sqlite3",timeout=30); target=sqlite3.connect(os.path.join(folder,sys.argv[1])); source.backup(target); result=target.execute("PRAGMA integrity_check").fetchone()[0]; target.close(); source.close(); print(result); raise SystemExit(0 if result == "ok" else 1)' $BackupName
if ($LASTEXITCODE -ne 0) { throw 'SQLite backup or integrity check failed. Do not redeploy until this is resolved.' }
Write-Output "Verified backup: outputs\backups\$BackupName"
```

If the database file is not found, stop and confirm `MTG_OUTPUT_PATH` and `MTG_DATABASE_PATH` first. Do not start the app against a new empty database or import the old CSV again as a workaround. Once migration has completed, replacing the CSV does not update SQLite.

## Deploy in Portainer

Create a Stack using this repository's Git URL and `compose.yaml`, or run `docker compose --env-file .env.portainer up -d --build` from the checkout on the server. Portainer builds the image and starts the container. The internal web app has no login. The default URL for the documented server is `http://192.168.50.102:8015/`.

For routine source updates, back up SQLite first, then open **Stacks → mtg-live → Pull and redeploy**. Keep the existing stack environment and bind-mounted output path. Do not use **Delete stack**, `docker compose down -v`, `docker volume prune`, or remove `outputs`. The Git-backed stack pulls the pushed `main` revision and rebuilds the service. SQLite schema updates happen through the app's startup code. Do not run a separate SQL migration or initialize a second database. For a server checkout updated manually, validate and apply the compose file with:

```powershell
docker compose --env-file .env.portainer config --quiet
if ($LASTEXITCODE -ne 0) { throw 'Compose configuration is invalid.' }
docker compose --env-file .env.portainer up -d --build
```

Wait for the `mtg-collection` container to become **healthy**, then verify:

```powershell
Invoke-RestMethod http://192.168.50.102:8015/healthz | ConvertTo-Json -Compress
```

The expected response is `{"ok":true}`. After the first SQLite migration, use **Import collection CSV** in the app for bulk updates, new sets, and deck scans. Replacing the mounted CSV alone will not overwrite the database. Keep the CSV and verified backups until the deployed app is confirmed to show the expected collection and decks.

## Network boundary

The app has no web login and its API can create and delete decks. Keep it bound to the trusted home LAN and do not forward the port to the public internet. For remote access, use a private VPN or a protected HTTPS proxy and keep the app port unreachable directly from untrusted networks. Do not commit `.env.portainer` or `.codex-home`.

## Connect Codex chat

The chat uses the Codex app-server with the ChatGPT account signed into its server-side Codex home; it does not ask for an API key. The image includes Codex CLI. Sign-in is a one-time deployment step, separate from the browser UI. Open the running container's console in Portainer and use the supported Codex sign-in flow for a remote/headless host. The `CODEX_HOME` directory is persisted at `.codex-home`, so rebuilding retains the CLI's credential manager state. The web page reports when Codex is not connected. Never paste credentials into the chat panel or a browser field.

OpenAI documents ChatGPT-plan use through Codex app-server as a preview. A remote-host flow may require approved Sign in with ChatGPT credentials and a stable host ID. Follow OpenAI's [self-hosted VM instructions](https://developers.openai.com/siwc/token-sharing-open-source/self-hosted-vms) if the CLI does not offer a supported remote sign-in. Do not export API keys or use unofficial ChatGPT endpoints. Underlying requests use OpenAI's Responses endpoint with your ChatGPT-plan credentials; they are not API-key billing, and remain subject to plan eligibility, usage limits, and the preview constraints. This app starts each turn in a read-only sandbox and gives it only deck and owned-card context; it cannot save deck changes. Chat suggestions must be applied in the editor and pass the shared legality/ownership validator.

## Forge

The image installs OpenJDK 17 and downloads Forge 2.0.16 from the official release with a pinned SHA-256 digest. Use **Decks → Run Forge simulation** after selecting a saved deck. Choose one same-format opponent for Pauper/Standard/Legacy or three for four-player Commander. The runner validates each list independently, defaults to 10 games, rotates the seat order, and saves a manifest plus stdout/stderr logs beneath `outputs/<format>/simulations/`. It runs only one simulation job at a time with a 2 GB Java heap. Constructed simulations are 1v1 games, not BO3 sideboard tests; Forge does not enforce constructed-format bans or legality. Logs that report unsupported cards are flagged and excluded from completed-game statistics even when Forge also prints a winner.
