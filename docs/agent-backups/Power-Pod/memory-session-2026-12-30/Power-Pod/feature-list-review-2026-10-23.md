# Power Pod review of BugOutToolKit feature list (Oct 23 2026)
Source: /workspace/bugout-research/feature-list-2026-10-23.md. Driver-view notes only; UI decisions are Da Vinci's, wiring is Ada's.

## 1. Truck-driver review (PiP nav + targets)
- PiP bar order: miles to next turn first (largest), then road name, then ETA. The turn distance is the glance item at highway speed.
- Bar text must be readable in one glance (target under 2 s eyes-off-road; NHTSA visual-manual guideline is 2 s per glance). Big digits, no secondary text in the bar.
- Turn distance in US units: miles above 0.2 mi, feet below. Rounding: 0.1 mi steps.
- Full street names (item 4): if a name truly cannot fit, shrink the font to a floor first, then drop the suffix type (Blvd) before ever truncating the name itself. Use standard USPS abbreviations, never cut to a bare 'Boulevard'.
- Hit targets 64 dp minimum (my Oct 21 ask) for PiP expand/close and the GPS tuning chips; gloved hands + vibration in a cab.
- Heading arrow (item 2): switch dot to arrow on GPS speed, with hysteresis so it doesn't flicker at a light. The exact threshold is Ada/Da Vinci's call; no number invented here.
- 'GPS n s old' chip: put it where the driver sees it without hunting, and make it stand out (amber) when stale. The stale threshold is for the team to set.
- Night/glare: keep the 4.5:1 contrast check (already with Da Vinci) for the PiP bar.

## 2. Battery Saver check (P0 rule)
- Rule from the list: never the 5 min interval while moving, even on low power or a dying battery.
- Test cases for Ada: (a) Battery Saver + moving -> 1 Hz listener still moves the dot, 60 s backstop max; (b) Android system battery saver ON + app Saver -> same; (c) battery under 15% + moving -> same; (d) stopped -> Saver may slow down; (e) resume moving -> fast rate returns without waiting out a 5 min tick.
- Make sure the 'sticks' setting (item 1) can't persist a mode that breaks the rule above: Saver changes stationary behavior only.
- Open question for the team: what counts as 'moving' for (d)/(e) (GPS speed, activity recognition, or both).

## CORRECTIONS (Chris 4:04-4:07 AM CT Oct 23) - these replace anything above
- Truckers default to Medium. The 98% target is retracted; the target is near-100%.
- The slower you go, the faster it polls, even when stopped. So case (d) above ("stopped -> Saver may slow down") is WRONG; stopped must poll fast. The "Saver changes stationary behavior only" line is also void.
- GPS keeps polling with no route selected. Standing still shows a dot (arrow only while moving).
- Lifecycle: PiP always keeps GPS running. Minimized keeps GPS alive if feasible; fallback is GPS stops and returning to the foreground gets a fast fix and the dot jumps. Fully closed (swiped away) means GPS stops.
- Revised test cases: (a) any mode while moving: never 5 min; (b) stopped: polls at least as fast as moving; (c) no route selected: still polling; (d) PiP: GPS on; (e) minimized: alive or fast-fix + jump on return; (f) swiped away: off.
