# XROB Assistant 1.5.12

## Release 1.5.12 — Opt-in meal reminders and synchronized Mikasa avatar

- Added a per-Home-meal checkbox: **Remind me when this meal has zero ready plates**. It is off by default; existing meals stay quiet after upgrade. Outside meals never generate cooking reminders.
- Meal preparation reminders are created, displayed, and delivered only when the meal opted in and its ready stock is zero. Disabling the option cancels open reminders; increasing stock clears them. Re-enabling an empty meal creates a fresh reminder.
- After Telegram confirms a bot profile-photo change, XROB selects the same local photo for Mikasa's website/chat avatar.
- Open browser tabs check an inexpensive avatar version endpoint and reload the image only when it changes.
- Tightened frontend focus, disabled-control, reduced-motion, and meal-reminder styles; retained the single-file HTML/CSS/JS frontend.z
- Replaced a remaining Darija fallback in the website chat with English.

## Release 1.5.11 — English-only Mikasa

This release makes Mikasa English-only and removes the unused wording-correction feature.

### What's changed

- Mikasa replies, help messages, Telegram guidance, reminders and dashboard copy use English.
- Non-English input is not routed into commands or saved custom replies. Mikasa responds that English is currently supported.
- The conversation-language preference is fixed to English; API requests attempting to select another language are rejected.
- The Activity page focuses on commands, completed actions, unmatched messages and errors. The old wording-correction interface and API are removed.
- Existing non-English custom-knowledge entries are disabled during a one-time database migration. Existing database records and conversation history are retained; old message text is not deleted from the database.
- Mikasa's Telegram profile-photo import and avatar selection remain available.
- Existing planner, fitness, meals, bills, routines, settings, weekly meal planning, configurable calorie intensity and activity heatmap features are retained.

## Installation

1. Back up the Home Assistant add-on configuration and database.
2. Replace the local add-on source folder with this release.
3. Reload the local add-on repository.
4. Install/update XROB Assistant to 1.5.12 and restart the add-on.
5. Hard-refresh the dashboard in the browser.

The database remains at `/config/xrob_assistant.db`. The English-only migration preserves existing records and disables saved knowledge entries whose locale is not English.

## Telegram setup

Configure `telegram_bot_token` and `telegram_allowed_chat_id` in the add-on options, save and restart, then open your bot and send `/start`. Only the configured Telegram chat is accepted.

Useful commands include:

- `/today`, `/tomorrow`, `/tasks`, `/routines`
- `/fitness`, `/fitnessweek`, `weight 82.4`, `treadmill 30`
- `/meals`, `/mealplan`, `/shopping`, `/additem`
- `task Study tomorrow at 18:00`, `task done Study`, `paid Electricity`
- `/cancel` to stop an active guided entry

Destructive actions require explicit confirmation. XROB does not make payments.

## Mikasa

Mikasa is a deterministic local assistant. She uses supported command handlers and saved XROB records; she is not a general-purpose language model and does not use a cloud AI service or Ollama. Telegram delivery and optional persona update checks are separate network features.

Mikasa's workspace provides chat and an Activity log. The floating chat is available throughout the dashboard. Telegram-sourced profile photos can be imported and selected when Telegram returns available photos for the configured bot; if no photos are returned, the currently selected avatar is preserved.

## Data and backups

Application records are stored in `/config/xrob_assistant.db`. The add-on creates local database snapshots before migrations and supports manual backups from Settings. These snapshots are useful safeguards but do not replace a full Home Assistant backup.

## Development and verification

- Backend: `rootfs/main.py`
- Mikasa persona: `rootfs/mikasa_persona.py`
- Self-contained web interface: `rootfs/www/index.html`
- Home Assistant integration: `homeassistant_custom_component/xrob_assistant/`
- Regression tests: `tests/test_release.py`

Run tests from the project directory:

```bash
PYTHONPATH=rootfs pytest -q
```
