# XROB Assistant 3.2.7

## 3.2.7 release highlights

- Removes the awkward `DC ↔ AC` text from the live energy topology. The MUST inverter is now represented by its custom SVG power-hub icon, a compact `ACTIVE` / `STANDBY` / `WAITING` status, and a simple routing description.
- Makes live power direction much easier to read: connector lanes are wider, arrowheads are larger and brighter, three staggered moving particles trace active routes, battery-discharge animation reverses direction, and warning/unknown paths remain visually distinct.
- Enriches Solar Outlook with an estimated peak-to-array-rating indicator and a daylight cloud-cover meter, plus clearer plain-language weather context. These indicators are derived only from the existing forecast fields; missing capacity or weather values show an unavailable state rather than fabricated values.
- Refines the forecast hero, sun/orbit animation, metric surfaces, hover feedback and responsive behavior across desktop, tablet and narrow mobile layouts.
- Honors `prefers-reduced-motion` by disabling decorative motion while retaining clear static route arrows and state indicators.
- Preserves the solar estimator rebuild behavior introduced in 3.2.6, add-on port `8090`, Home Assistant mappings, and the existing SQLite database. No manual migration is required.

## Validation

- **102 offline regression tests passed** across 11 focused modules covering energy flow/sensors, the Overview, Planner and finance, Mikasa/Telegram presentation, release integrity, estimator rebuild/reset behavior, and the new 3.2.7 flow/forecast UI.
- Component-level headless Chromium checks at 1440 px, 1024 px, 390 px and 320 px verified the energy topology and Solar Outlook card. The responsive preview had no horizontal document overflow and reported no browser JavaScript errors.
- Python compilation, inline JavaScript syntax checks, CSS parsing, YAML parsing, HTML ID uniqueness, and ZIP integrity checks passed.
- `test_telegram_ux.py` was not included in the offline pass count because its setup performs Telegram profile and scheduler network requests. Live Home Assistant readings, actual Telegram delivery, and the final UI on the target HAOS host still require post-installation verification.

See `GITHUB_CHANGE_REPORT_3.2.7.md` for the exact modified/added/deleted path report and validation details.

## Compatibility

- Existing data and add-on options are preserved.
- Port `8090` is unchanged.
- Database schema and stored energy history are unchanged by this release.
- The estimator reset remains user-triggered and is not run during installation.
