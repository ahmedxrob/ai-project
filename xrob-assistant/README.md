# XROB Assistant 2.4.0

## 2.4.0 stability and interface release

This release builds on 2.3.0 with a broader dashboard quality pass.

### Dashboard and usability
- Added explicit button types to static and template-generated controls so non-submit actions cannot accidentally submit forms.
- Unified workspace spacing, card rhythm, headings, input sizing, focus indicators and responsive behavior across all pages.
- Improved long-content wrapping and list/card behavior on narrow screens without removing normal vertical spacing between standalone panels.
- Added accessible naming for the Mikasa photo upload control and verified image alt text, navigation targets and ARIA references.
- Kept the single inline JavaScript bundle and server-derived Content Security Policy hash.

### Runtime efficiency and reliability
- Kept API timeouts active until response bodies have been fully read.
- Avoided sending JSON content-type headers on body-less GET requests.
- Cancels retried HTTP response bodies and limits retries to safe GET requests.
- Reduced repeated Settings, photo-gallery and conversation reloads when switching windows or backgrounding the app.
- Debounced foreground refreshes, refreshes Financials when the app returns to it, and pauses all periodic polling while the tab is hidden.
- Reduced Mikasa avatar status polling from every 15 seconds to every 60 seconds in the foreground.
- Preserved coalesced dashboard refreshes and partial-data reporting.

### Compatibility
- No database schema migration is required.
- Existing data and add-on options are preserved.
- Home Assistant API access remains enabled for routine scene/automation/script actions.

### Verification
- Regression suite, Python compilation, JavaScript syntax, YAML validation, HTML structure, CSS parsing, CSP checks and isolated API smoke tests are run for this release.
- A live interactive browser session and the user's Home Assistant instance are not available in the build environment; their final visual and integration behavior must be confirmed after installation.
