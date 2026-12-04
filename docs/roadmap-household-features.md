# Roadmap: household features Better Assistant should cover out of the box

Many households that used Assist before Better Assistant built their own sentence-trigger automations
for everyday things. The goal is that nobody needs to: each feature below is found automatically from
Home Assistant's integrations and entities, works with no setup, and can be adjusted in the app.
Features are assigned to the existing milestones (M2–M10). Nothing here starts before its milestone.

Owners migrating from their own automations keep them until the replacement has been checked on their
speaker. Better Assistant never disables a user's automation.

## Migration checklist (generic)

For each old voice automation:

1. **Can be replaced today**: every sentence family, target and reply has an equivalent. Test the
   suggested sentences on a speaker, then the owner disables it.
2. **Needs more first**: name the missing feature and its milestone (below).
3. **Household-specific**: keep it as an automation (a one-off device or routine).
4. **Broken or obsolete**: references unavailable entities or services.

An automation can only be switched off as a whole, so it is only as ready as its weakest feature.
Sentence triggers run before Better Assistant, so a duplicate automation hides Better Assistant's
version until it is turned off.

## Open questions carried forward

**Exposure is not applied the same way everywhere (M5).** Home Assistant's own commands act only on devices
exposed to Assist. Better Assistant's own TV, bed and camera skills act on the devices picked on their
settings pages, exposed or not (the TV remote, bed firmness and presets, camera cast targets). Picking a
device there is a deliberate choice, so that may be right, but it should be one rule, shown in the app.
What is already true: those pickers only accept media players, number/select entities and cameras, so they can
never hold a lock, door or the guest mode switch; guest mode blocks showing cameras, bed sleep data and bed
status; room commands never include sensitive devices or the guest mode switch. Open for M5 (who is
speaking): whether guests may adjust the bed and TV, and per-person limits.

**Non-native English and imperfect transcription (later, not dropped).** M2 measured how speech-to-text
mishears native speakers and kept only general fixes (fillers, word order, near-miss names for safe devices).
Different speaking styles, accents, non-native grammar and Whisper's mistakes on them are a goal, to be
measured with its own phrasings once M3's follow-up questions exist (asking back is the safe answer to a
garbled request). Never by loosening the rules for locks, doors and guest mode.

## Missing capabilities, by milestone

| Capability | Milestone | Found automatically from | Notes |
|---|---|---|---|
| Room temperature and humidity from room sensors ("what's the temperature in the bedroom") | **M2** (entity and room resolution) | `sensor` with device_class temperature/humidity and an area; thermostats as fallback | Prefer a room's own sensor over a thermostat; "outside" means sensors in an outdoor area or the weather entity |
| Room, floor and device aliases ("master bedroom", "half bath") | **M2** | Area, floor and entity aliases in Home Assistant | Suggest missing aliases in the app (pick from a list); never free text |
| Explicit web lookups ("look up …", "search for …", "ask … ") | **M2** (classification) / M8 | Brave key present | A short lookup is a question, not a failed command |
| Intelligent calendar selection (where "add to my calendar" goes; which calendars are read) | **M6** | Writable calendars, the person's own calendar, shared ones | Default write target picked from names/owner, changeable by drop-down; holiday and public calendars not read unless chosen |
| Location-based reminders ("when I get home", "when I leave work") | **M5** (who is speaking) on top of the M4 reminders | `zone`, `person` and device trackers | Zone reminders exist; "I" must be the speaking person (signed-in user or, later, voice match) |
| Automatic night mode on a schedule | **M6** (settings) / M9 routines | Voice speakers, LED rings, media players | The schedule exists; it should be offered during setup |
| Weather, rain and outdoor air quality ("will it rain tomorrow", "is the air okay outside") | **M6** | `weather` entities with forecasts; outdoor PM2.5/AQI sensors | Outdoor AQI is computed from PM2.5 when no AQI sensor exists |
| News headlines and bulletins | **M6** (headlines), M7 (playing bulletins) | Feed integrations, Music Assistant / media sources | |
| Recipes (find, step through, quantities, scale) | **M6** | Recipe integrations (e.g. Mealie) when present | Optional feature; off if nothing is found |
| Shopping lists (read, add, remove, clear) | **M6** | `todo` entities (Shopping List, other to-do integrations) | Home Assistant's own "add X to my shopping list" keeps working |
| Find my phone (ring at full volume) | **M6** | Companion app notify services per person | Uses the speaking person's phone (M5), else asks whose |
| Vehicle fuel, range and battery | **M6** | Car integrations and OBD sensors (device_class battery, distance, fuel) | |
| Next / back / repeat / done across recipes, news and music | M6/M7 | Active session | Needs M3 context; not before M3 |
| Music details: "couldn't find X", stop vs pause, volume steps | **M7** | Music Assistant | |
