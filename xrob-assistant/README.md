# XROB Assistant 1.5.19

XROB Assistant is a self-hosted personal planner, fitness tracker, meal manager, bills and routines app with Telegram integration and a local deterministic Mikasa assistant.

## Mikasa: one file only

Mikasa's complete personality engine, emotions, knowledge routing and response catalogue are contained in **`rootfs/mikasa_persona.py`**. There is no separate Mikasa reply JSON, updater manifest, multi-file package or separate reload workflow.

To publish a Mikasa-only update, upload the standalone `mikasa_persona.py` file to the **repository root** of `ahmedxrob/ai-project` on the `main` branch, named:

`mikasa_persona.py`

The raw URL configured in XROB is exactly:

`https://raw.githubusercontent.com/ahmedxrob/ai-project/main/mikasa_persona.py`

Then open **Settings → Mikasa personality → Check for updates**. XROB downloads that one file, checks its `PERSONA_VERSION`, validates UTF-8/Python syntax and the required public API, creates a backup of the previous file, and atomically replaces only `/config/mikasa_persona.py` when the remote version is newer. No XROB source, database, app settings, Telegram configuration or other files are changed by a Mikasa-only update. If validation or download fails, the active persona remains unchanged.

For each Mikasa release, increment `PERSONA_VERSION` in the single Python file (for example `9.7.1` → `9.8.0`) before uploading. The check button performs the update automatically when a newer numeric version is found; there is no separate install button.

## Main application files

- `rootfs/main.py` — API, database, Telegram and app logic.
- `rootfs/mikasa_persona.py` — the only Mikasa file.
- `rootfs/www/index.html` — self-contained HTML/CSS/JavaScript frontend.
- `tests/test_release.py` — release regression tests.

## Upgrade

Back up `/config/xrob_assistant.db` and the Home Assistant add-on configuration. Replace the XROB project folder with this release, reload the local add-on repository, update to **1.5.19**, and restart. Existing XROB records and Telegram settings remain in `/config`. If you already used `/config/mikasa/` from the previous experimental package, it is no longer read; the new single-file override is `/config/mikasa_persona.py` and is created automatically after the first successful GitHub update.
