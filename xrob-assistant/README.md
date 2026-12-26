# XROB Assistant 3.2.0

A foundation release focused on dependable Home Assistant energy totals, a live MUST inverter flow on Overview, a clearer vertical daily agenda, and a consistent responsive application design.

## 3.2.0 release highlights

### Daily energy accuracy
- Solar/house daily-energy auto-detection now requires a clear `today`, `daily`, or `day` marker and matching PV/house naming.
- Lifetime/cumulative counters and ambiguous `total_increasing` meters cannot be saved as daily energy sensors without a daily/reset-period name.
- Legacy invalid mappings are ignored for daily totals. Missing or non-numeric mapped sensors are reported and sampled power estimates are used when enough samples exist.
- The dashboard returns the source entity, unit, state class and mapping warning so daily kWh can be traced to Home Assistant.
- Wh, kWh and MWh values are normalized to kWh.

### Overview and MUST energy flow
- Overview shows today's measured solar generation and house consumption, including the direct daily sensor value when configured.
- The live flow follows the user's MUST PV18-35 PREM arrangement: PV/grid inputs, inverter hub, house load and battery.
- Battery power is shown in W/kW from dedicated charging/discharging sensors, with SOC kept as a separate reading.
- The battery-side flow arrow follows charging/discharging direction. A signed-only battery sensor is never assigned a direction without a known convention.
- Overview KPI cards now open their related Planner, Fitness or Bills screens. Overview flow nodes open the full Energy page; full Energy flow nodes open Energy sensor settings.
- The detailed Energy page keeps its sensor details, power history, daily comparison, forecast, lifetime meter and insights.

### Overview and application design
- Today's agenda categories and entries are stacked in one vertical column.
- Overview is rebalanced into an agenda column, a meal/finance/fitness stack and a two-card solar forecast/live-flow row.
- The final design layer standardizes card surfaces, spacing, typography, button sizes, inputs, focus states, shadows and responsive behavior.
- Planner day cells retain the taller 144 px desktop sizing, with responsive tablet/phone sizes from 3.1.4.
- The existing database schema and records are preserved; no migration was added. Add-on port remains 8090/tcp.

## Validation
- Full Python test suite: 257 tests passed.
- Python compilation, JavaScript syntax, CSS parsing, unique HTML IDs and label-target checks passed.
- Browser smoke test at desktop (1440×1000) and phone (390×844) used deterministic mocked Home Assistant data. It verified 1.88 kWh solar today, the battery power/SOC display, four clickable Overview KPI actions, clickable flow navigation, 144 px desktop Planner days, no horizontal overflow and no browser JavaScript errors.
- Live Home Assistant/inverter data, actual browser rendering inside HA ingress, and physical iPhone/Android behavior still require deployment on the user's system.
