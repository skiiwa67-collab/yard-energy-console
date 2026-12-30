> **UPDATE 11:55 CT:** All TomTom items (EV availability, Reachable Range, Extended Routing) are BLOCKED pending Chris (Oct 14 rule: no TomTom key or NDA). Free swaps: chargers from NREL AFDC + OpenChargeMap; truck fuel/stops/restrictions from OSM Overpass (tinkabot wrappers in /workspace/tools/truck-data/); BEV range ring shows '—' until a free source or Chris approves; no truck routing engine yet (open question for the team).

# Power Pod: truck-driving input for BugOutToolKit nav-3d (Oct 21, 2026)
Specs I read: Da Vinci nav-3d-v1/HANDOFF-ADA.md, SPEC-ROOFS-v4.md, route-fx-v1/INTERACTION.md. US units. No pod volts/amps/kW/kWh specs are invented here. Pod SOC shows as "—" until it's logged.

## A) VISUALS for Da Vinci
1. **Add MCS to the roof and connector set.** SPEC-ROOFS-v4 lists J1772, NACS, CCS and CHAdeMO but not MCS (Megawatt Charging System for heavy trucks). Proposed order: diesel, DEF, fuel, MCS, NACS/J3400, CCS1, J1772, CHAdeMO. Keep the same 1/2/3/4/+N cell layouts.
2. **Glyphs (original face shapes, no official art):**
   - MCS: a wide single-handle rectangle with a "MW" badge.
   - NACS/J3400: a slim teardrop. Label it "NACS (J3400)".
   - CCS1: the J1772 circle with a 2-pin DC block under it.
   - J1772: a circle with 5 pins, plus an "L2" badge.
   - A DC-fast speed tag on the tap card comes only from station data (see B). It's never drawn on the glyph.
3. **Fuel glyphs:** a diesel nozzle with "D", a DEF drop that is blue-only so it never reads as fuel, and a gas nozzle.
4. **Truck-stop amenity cluster (1 place, 4 icons, per INTERACTION rule 4):** sleep/parking (bunk), fuel (diesel), food (fork), restroom/shower. Add a small "P: n open" badge only when there's live parking data, and a "—" badge when there isn't.
5. **Roof-branding legend:** a tap-and-hold legend card with chain marks (stylized only, per TRADEMARK-NOTE) on top and connector cells below. Chris has the final say on chain marks.
6. **Route-icon logic by vehicle profile:**
   - **DIESEL+POD hybrid (our truck):** pulse diesel and truck stops first. Chargers pulse only if they're pod-compatible (that list is TBD, so for now show them static with a "?" until compatibility is logged).
   - **BEV Semi:** pulse MCS first, then CCS1/NACS sites with truck-pull-through. Hide J1772.
   - **Diesel only:** pulse diesel, DEF and truck stops. Charger icons don't show.
7. **Legibility:**
   - Truck profiles get a 24 dp minimum chip size.
   - Connector cells never use color alone, so each has a letter badge (M/N/C/J/D).
   - Glyph contrast stays at 3:1 or better.
   - Night Ops stays at 45% black.
   - Check the "P: n open" badge in sunlight, because truck cabs get a lot of glare.

## B) LOGIC/DATA for Saxon to batch for Ada
1. **Data sources:**
   - NREL AFDC Alt Fuel Stations API: free with an API key. It covers EV connector types (J1772, J1772COMBO=CCS1, TESLA/J3400, CHADEMO), plus LNG, CNG, biodiesel and hydrogen. Store the key in the secrets store, never on GitHub.
   - OpenChargeMap API: free, with a key. Use it to fill gaps and cross-check AFDC.
   - OSM Overpass for fuel and truck stops:
     - `amenity=fuel` + `hgv=yes`
     - `fuel:diesel=yes`, `fuel:HGV_diesel`, `fuel:adblue`
     - `amenity=parking` + `hgv=designated`
     - `highway=rest_area`, `highway=services`, `shower=*`, `toilets=*`
   - TomTom (already picked): EV Charging Stations availability, Reachable Range, and Extended Routing. The TomTom key never goes to GitHub.
2. **Range ring:**
   - DIESEL+POD shows two rings, one for diesel miles and one for pod miles. The pod ring stays "—" until there are logged miles-per-SOC data. Until then we don't guess.
   - BEV Semi uses TomTom Reachable Range in miles.
   - Plan a stop before 20% remaining. That's a user-settable reserve, not a pod spec.
3. **Fuel and charge stop planning:**
   - Pick the cheapest detour, under 3 miles off-route by default, that has the right connector or diesel plus HGV access.
   - Rank stops by detour, then amenities, then parking.
4. **Truck restrictions:**
   - Route with the truck profile: height (ft/in), weight (lb/tons), length, axle weight and hazmat class. Use TomTom truck routing params and OSM `maxheight`, `maxweight`, `hgv=no` and `hazmat=*`.
   - Show a warning chip before any restricted segment.
5. **Parking availability:** pull it from live feeds where they exist, such as state DOT and TPIMS (Truck Parking Information Management Systems, the Midwest states). When there's no feed, show "—" and never a guess.
6. **HOS rest-stop suggestions (FMCSA 49 CFR 395.3, property-carrying):**
   - 11-hour driving limit inside a 14-hour on-duty window, then 10 hours off.
   - A 30-minute break after 8 hours of driving.
   - Suggest truck parking about 30–60 minutes before each limit. This is advisory only, not an ELD.
7. **Guardrails:** no routines or polling for this feature beyond the live navigation session itself, and no deletes.

Sources: CharIN MCS / SAE J3271 (MCS for heavy-duty, published up to 3.75 MW, CharIN); SAE J3400 (NACS); SAE J1772; NREL AFDC API docs (developer.nrel.gov); FMCSA HOS summary (fmcsa.dot.gov/regulations/hours-of-service).
