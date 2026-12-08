XROB Community 2.1.2
Football Pro fixture ingestion now canonicalizes team names and deduplicates the same event across providers even when league labels or common club prefixes/suffixes differ.
Duplicate selection prefers the richest reliable event state: live status, then completed score, then scheduled metadata; invalid dates, missing teams and same-team fixtures are discarded.
ESPN scoreboard updates are merged into the daily fixture dataset before one canonical de-duplication pass, preventing provider copies from appearing twice.
Matchday and results reports both pass through the same de-duplication guard, including manual report generation.
Redesigned Football Pro cards with tighter rows, clearer hierarchy, readable kickoff times, improved spacing and non-overlapping club crests; favourite clubs are labelled inline.
Added regression tests for cross-provider duplicates, state precedence, invalid rows and dynamic card layout.
