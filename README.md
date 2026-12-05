# FocusLens

A Windows assistant that suggests what to do next from your on-screen work.

## Screenshot

![FocusLens Today screen](docs/screenshot-today.png)

## What it does

- Captures the active Windows app name and window title, then analyzes that context.
- Groups related activity from different apps into one work session.
- Uses local Ollama reasoning to summarize activity and suggest a specific next step.
- Scores findings and filters notifications by the alert sensitivity you choose.
- Sends high-importance findings to Anthropic only when an API key is configured.

## How it works

FocusLens samples the active window, embeds its app name and title to group related captures, and asks a local Ollama model to analyze changed activity. It scores concrete suggestions, optionally asks Anthropic to rewrite high-importance suggestions, then stores findings and shows allowed notifications.

```text
Active window -> session embedding -> local Ollama -> importance score
                                              -> [high + key] Anthropic
                                              -> SQLite + notification
```

## Requirements

- Windows.
- Python 3.10 or newer; the code uses Python 3.10 union type syntax, but no minimum is declared.
- Ollama running locally with `llama3.2:3b`.
- The sentence-transformers embedding model `all-MiniLM-L6-v2` is used for grouping sessions.
- Optional cloud model: Anthropic `claude-3-5-sonnet-20240620`.

## Install and run

1. Clone the repository.

   ```powershell
   git clone https://github.com/Sneh2525/FocusLens.git
   ```

2. Change to the project directory.

   ```powershell
   cd FocusLens
   ```

3. Create and activate a virtual environment.

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

4. Install the project requirements.

   ```powershell
   pip install -r requirements.txt
   ```

5. Pull the configured local Ollama model.

   ```powershell
   ollama pull llama3.2:3b
   ```

6. Start FocusLens.

   ```powershell
   python app.py
   ```

## Configuration

Environment variables can be set in `.env`; the values below are the code defaults. They are optional overrides. The Anthropic API key is optional: without it, local findings are retained and cloud escalation is skipped.

| Name | Purpose | Default | Required? |
| --- | --- | --- | --- |
| `POLL_INTERVAL_SECONDS` | Monitoring interval | `5` | Optional |
| `SIMILARITY_THRESHOLD` | Session grouping threshold | `0.55` | Optional |
| `IMPORTANCE_THRESHOLD` | Cloud escalation threshold | `0.75` | Optional |
| `REVIEW_THRESHOLD` | Review-priority threshold | `0.68` | Optional |
| `OLLAMA_URL` | Local Ollama generate endpoint | `http://localhost:11434/api/generate` | Optional |
| `OLLAMA_MODEL` | Local reasoning model | `llama3.2:3b` | Optional |
| `OLLAMA_TIMEOUT_SECONDS` | Local model request timeout | `60` | Optional |
| `OLLAMA_RETRY_INTERVAL_SECONDS` | Retry delay after Ollama failure | `60` | Optional |
| `ANTHROPIC_API_KEY` | Enables cloud escalation | Empty | Optional |
| `CLOUD_MODEL` | Anthropic model for escalation | `claude-3-5-sonnet-20240620` | Optional |
| `DB_PATH` | SQLite database path | `focuslens.db` | Optional |
| `alert_sensitivity` | Notification filter stored in the database | `important` | Optional |

The alert sensitivity choices are `urgent`, `important`, and `everything`.

## Usage

Today shows the next suggested task and later items; Sessions shows grouped work history; All findings lists recorded findings; Settings provides the sensitivity controls.

Pause or resume monitoring with the desktop window's monitoring button or the system-tray menu. Change alert sensitivity in Settings.

## Privacy

The active app name and window title are captured and analyzed locally; the current text extractor returns the window title rather than full page or document text. KeePass, 1Password, and Bitwarden processes are skipped. When a finding meets the importance threshold and an API key is configured, FocusLens sends its session summary and flagged text to Anthropic; otherwise it keeps the local result. SQLite data is stored at `DB_PATH` (default `focuslens.db`), and logs are written to `logs/focuslens.log`.

## Project structure

```text
app.py                    Start the desktop app and workers
config.py                 Load environment configuration
context_reader.py         Capture the active window
embeddings.py             Create session embeddings
task_unification.py       Group related captures
local_reasoning.py        Analyze activity with Ollama
importance_scoring.py    Score suggestions
cloud_escalation.py      Optional Anthropic escalation
notifier.py               Show Windows notifications
database.py               Store sessions and findings
desktop_ui.py             Today, Sessions, findings, and Settings
tray_app.py               System-tray controls
dashboard/app.py          Dashboard HTTP routes
requirements.txt          Python dependencies
.env.example              Example environment settings
```

## Troubleshooting

- Ollama not running: start the Ollama service, then retry.
- Model not pulled: run `ollama pull llama3.2:3b`.
- Missing API key: set `ANTHROPIC_API_KEY` in `.env`; local findings still work without cloud escalation.
- Blank Today screen: keep working in a titled window and check the in-app status message if Ollama is unavailable. FocusLens only analyzes the captured app name and window title, so it leaves suggestions blank when that context does not support a specific next step.

## About

Final-year B.Tech CSE (AI/ML) project at VIT Bhopal University, by Sneh.
