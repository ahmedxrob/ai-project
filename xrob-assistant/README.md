# XROB Assistant 1.4.0 — local-only Mikasa

**Bundled Mikasa persona:** 7.1.0 · **Reply preference:** Moroccan Darija · **Runtime:** deterministic local rules only

XROB Assistant is a local-first personal manager for planning, fitness, weight history, routines, bills, documents, meals, recipes, shopping and Telegram reminders. Its SQLite database, calculations, validation and record changes run on the Home Assistant add-on host.

## Mikasa in 1.4.0

- **No AI cloud provider:** no OpenAI client, API endpoint, API key option, cloud inference, or outbound prompt/data sharing.
- **No Ollama:** no Ollama client, endpoint, service, model pull or local language-model runtime.
- Mikasa uses the existing deterministic command router and persona rules in `rootfs/mikasa_persona.py`. She understands the phrases and commands explicitly implemented there, plus exact phrase/reply pairs that you teach in the Knowledge database. This release does not pretend to provide general-purpose model understanding.
- The saved reply-language preference defaults to Moroccan Darija. Existing built-in and user-taught Darija phrases are preserved. The language setting is not a general translator: command responses that have no built-in Darija wording may remain in English, and unsupported phrases are not translated by a model.
- **Learning inbox:** unresolved messages are grouped and stored with occurrence counts; you can teach an exact reply, ignore an entry, reopen it or delete it.
- **Activity log:** stores what Mikasa received and replied, the source, routing intent, operation category, outcome, persona version and technical errors. It can be filtered, searched, exported or cleared in Mikasa Studio.
- Activity logs are stored in the same local SQLite database, default ON and capped at the newest 5,000 entries. The conversation history is separately retained up to 1,000 entries. Logs may include personal messages and values Mikasa returned; keep exports private.
- The activity log helps the next engineering iteration identify missing phrases, weak routing and failures. It does not automatically rewrite `mikasa_persona.py`, train a model or modify source code.

## Install / upgrade

1. Back up your Home Assistant add-on configuration and `/config/xrob_assistant.db`.
2. Copy the `xrob-assistant` add-on folder to your add-on repository or project location.
3. Rebuild and restart the XROB Assistant add-on in Home Assistant.
4. Open **Mikasa Studio → Activity log** and confirm logging is enabled.
5. Test a known command, a phrase she does not know, and the Knowledge database. Export the activity log when you want to use it for a future `mikasa_persona.py` improvement.

The database migration removes only obsolete Mikasa cloud/model preference keys. It does not drop application records, custom knowledge, learned phrases, conversation history, or legacy cache tables. Existing user data remains in place.

## Automated verification

Run from the project folder:

```bash
PYTHONPATH=rootfs python -m pytest -q
python -m py_compile rootfs/main.py rootfs/mikasa_persona.py
node --check rootfs/www/app.js
```

The tests use temporary SQLite databases. They verify the local command router, learning inbox, activity journal, old-setting migration, resource endpoints and static assets. A test pass does not replace a live Home Assistant add-on startup / Telegram delivery check.

## Network features that remain

There is no AI inference traffic. Telegram bot delivery and the optional Mikasa persona updater still need Internet access because they are separate existing app features. The optional updater retrieves the persona script from its configured GitHub raw source; it is not a model service. Disable that updater in the Learning inbox if you also want persona files to be updated manually only.

## Security / limitations

- Do not expose port 8090 publicly without an authenticated access layer.
- Telegram access remains restricted by the configured allowed chat ID.
- Deletions continue to require the existing confirmation flow.
- Mikasa can only answer/operate supported rules and app features. Natural-language understanding beyond those implemented rules must be added as explicit code or later trained locally; no hidden AI fallback exists.
