# Fictional households: shared test infrastructure

Every milestone tests against the same fictional homes instead of building a new fixture. Nothing here
is a real house; never add real names, entity ids or automations.

| Household | What it has | Use it for |
|---|---|---|
| `rivera()` | Two floors, 14 areas with aliases, 3 voice speakers, Music Assistant, 2 TVs, 2 locks, a garage door, blinds, an alarm panel, 3 cameras, 2 thermostats, room temperature/humidity/air sensors, an outdoor sensor, calendars, the real Shopping list, 3 people with phones, batteries, a vacuum, a name used twice ("Lamp"), hidden, unexposed and unavailable devices, network gear | Everything; the reference home |
| `apartment()` | One floor, two rooms, a few lights, a plug, one speaker | Missing devices, small homes |
| `studio()` | One room, two lights, one speaker | The minimal setup |

`build_household(tmp_path, household, options)` builds one inside a bare Home Assistant with the real
conversation, intent, Assist pipeline, device integrations (their own intents) and Shopping list, runs
Better Assistant's own discovery, and returns `h` with `hass`, `calls` (every device service called),
`entry`, `skills` and `agent`. Use `house_ha.pipeline_say(h, text, arch, satellite_id=...)` to talk to it.

Device services are recorded, not performed. A few Home Assistant intents call device methods directly
(relative volume, for one), so they do nothing here; they work on a real install.

## Phrasing sets (`tests/data`)

- `rivera_dev.yaml`, `rivera_dev_spent_heldout_v1.yaml`: development. Look at every miss.
- `rivera_heldout.yaml`: held-out. Read only its totals (`python tests/bench_household.py heldout`).
  If a held-out row must be inspected (a wrong action), move it to the development set and say so in
  the commit. When it's used up, retire it and write a new one.
- `apartment.yaml`, `studio.yaml`: the small homes; `expect: {missing: true}` means "say this home
  doesn't have that", never guess or search the web.

`tests/test_households_ha.py` gates every change: no wrong actions, dev ≥ 95%, small homes 100%.
