# CLAUDE.md: BEP Upstox project context (read at the start of every session)

Repo: `ArunkumarEkambaram/BEP_Upstox` (default branch `master`). Latest merges: decision 121 (S/R level shows right after the 2nd touch; 1 Jan); decision 122 (S/R status "came in range at"; 1 Jan); decision 123 (Manual Entry shortcut in the top bar; 1 Jan). Older PRs: `docs/history.md`. Update this line inside each feature PR (keep the last 3).
Run: `python app.py` → http://localhost:**8084** (`config.APP_PORT`). Needs `nicegui>=3.1.0`, Python 3.14 on the user's PC. Cloud server: `deploy/README.md`. Tests: `python -m unittest discover -s tests` (467+ tests, fake brokers / HTTP, nothing sent; `pip install -r requirements-dev.txt` once to run the qtmath cross-checks and edge-check statistics, else they are skipped). Lint: `ruff check --select F .` GitHub Actions runs both on every PR (`.github/workflows/tests.yml`, decision 79): check the ✅ on the PR before merging.
**What it is:** "BEP Algo" (`config.APP_NAME`): a copy of `ArunkumarEkambaram/BEP-AlgoDelta` (its `main` at PR #49, history kept) that sends orders **directly to Upstox** from the user's own static IP (AWS Lightsail Mumbai server, decision 8) instead of through AlgoDelta. No AlgoDelta code since PR 3: every order goes through the broker layer (`brokers/`, `positions.py`) in the mode chosen on Setup › Broker orders: Dry run / Sandbox / Live; after a restart the app is in Setup's **Start in** mode (decision 69; Live on the server). BEP-AlgoDelta is the safety backup.
Related repos: `ArunkumarEkambaram/BEP-AlgoDelta` (port 8083; **frozen since 29 Nov 2026: no new changes there**, see the working rules; one exception on the user's request, 7 Dec: decision 54 ported as its PR #85), `ArunkumarEkambaram/BEPAlgoBacktest` (the BEP Support backtest, default branch `master`, `python -m pytest`; its signal follows decision 54 since its PR #11; changes there only when the user asks), `ArunkumarEkambaram/LTP_Crossing` (reference only, do not change).

## Where things are written down
- **This file:** the rules, the module map, a one-line index of every decision, the open items. Read at every session start.
- **`docs/decisions.md`:** the full text of every decision (part 1: BEP Upstox 1–71+, part 2: the 29 inherited BEP-AlgoDelta decisions). **Read the decisions for an area before changing it** (grep the file for the module or feature name).
- **`docs/history.md`:** the full PR list, the 23 Nov plan / timeline / static-IP notes, all session notes, the old AlgoDelta JSON, the NSE circular 58/2026 notes, the BEP-AlgoDelta-era open list. History only.
- **Each feature PR:** adds its decision in full at the end of part 1 of `docs/decisions.md`, one line to the index below, updates "Latest merges" above, and adds a short session note to `docs/history.md` when something happened worth keeping (a live incident, a server step, what to check next).

## Working rules agreed with the user (same as BEP-AlgoDelta)
- **Always discuss requirements before writing code.** Ask questions with "Suggested:" answers and wait for the user's go-ahead.
- Work on a branch, open a PR, and merge **only when the user says "merge PR #n"**. This applies to **every** change, docs-only ones included (no direct pushes to the default branch; confirmed again after PR #17).
- During market hours, **don't push**. Keep work on a local branch until the user says so.
- **Outside market hours, push and open the PR right away** once a change is built and tested (user, 1 Dec 2026), without waiting for "push and open the PR now". Merging still needs "merge PR #n". During market hours (Mon–Fri 09:00–15:35 IST) the push still waits for the user.
- **Never change the default branch directly** (no commits, pushes or merges to it on Claude's own initiative), especially near or during market hours. Every change, docs-only ones included, goes to a **new branch**. It's merged later, only when the user says "merge PR #n". The user's running app stays on the default branch it pulled. (Asked on 20 Nov 2026, just before the open. The user can allow an exception in chat, as for PR #23.)
- After merging, the user runs `git pull` and restarts the app.
- `__pycache__/`, `settings.json`, `upstox_token.json`, `sandbox_token.json`, `auth.json`, `.storage_secret`, `.nicegui/`, `.venv/`, `orders_*.csv`, `last_view.json` and `common_watch_*.json` are git-ignored. Never commit them.
- The cloud session can't delete GitHub branches (proxy 403). The user deletes merged branches, or turns on "Automatically delete head branches".
- This repo's default branch is `master` (created by the user on GitHub). PRs target `master`.
- **The SL the user sets is the SL (user, 2 Dec: "whichever SL I keep in the StopLoss is the final, no 5 point difference").** Never add a gap, buffer or safety offset to the user's SL level (exchange SL-M = exactly the level set); the most recent SL setting is the one in charge (LIFO, decisions 36 / 39). **Exception (user, 3 Dec, decision 52): a CANDLE SL** exits on the candle close (the app); the exchange holds only a far safety SL-M at level − Setup points (switch ON / OFF), because an SL-M at the level fires on the price inside the candle.
- **New features and fixes go into BEP_Upstox ONLY** (user, 29 Nov 2026: "Since BEP-Upstox is up, no need to add any new changes to AlgoDelta app"). Do not port, open PRs in or remind about BEP-AlgoDelta. (Replaces the 24 Nov rule "both projects, one PR per repo"; older decisions that mention BEP-AlgoDelta PRs are history.)


## Module map
- `app.py`: NiceGUI single-page app (`ui.sub_pages`): header + ticker, left nav, pages Dashboard, BEP Support (Support board, BEP Pair cross, Near BEP), Black-Scholes (Strike calculator, Common price, Levels), GIFT → NIFTY, Order Management (Pair & ⭐, Manual Entry), Order Details, Setup, Logs; all dialogs. `AuthMiddleware` (login).
- `engine.py`: the one background engine (`app.timer`): Upstox connection, scans, 2 s round (`option_tick`: LTPs, cards, `broker_tick` positions, expiry, day limits), feed rounds, orders file, events → toasts / notifications. Pages only read its state (version counters).
- Orders: `brokers/` (`base.py` Protocol + capabilities, `upstox.py` Live / Sandbox over IPv4, `paper.py` Dry run, `create()`), `positions.py` (`PositionManager`: entry → exchange SL → trail → exits, no-reply handling, partial exits, closed-in-Upstox check; state `bk` in the orders file), `trade_tracker.py` (Order Details figures), `exit_rules.py` (SL / Target rules, trail).
- BEP: `bep.py` (BEP from CSV / calculated), `meeting.py` (CE / PE meeting point), `bep_monitor.py` (Support board, lanes 1m / 3m / 5m, ⭐), `support_logic.py` (support rules), `pair_cross.py`, `replay.py`, `near_bep.py`, `near_float.py` (mini panel), `last_view.py` (last Near BEP / Sniper values, decision 113), `sniper.py` + `sniper_float.py` (Sniper Levels panel), `meeting_chart.py` (CE over PE meeting chart), `meeting_float.py` (Recent meetings panel), `support_chart.py` (chart popup).
- Cards: `common_watch.py` (Pair, BEP cross, ⭐, Manual Entry cards, Auto order, expiry).
- Market data: `upstox_client.py` (REST, no static IP), `market_feed.py` (WebSocket feed), `gift_nifty.py`, `ticker.py`, `market_utils.py` (hours, holidays `config.MARKET_HOLIDAYS`).
- Black-Scholes / GIFT: `bs_calc.py` (cross-checked against qtmath in `tests/test_bs_crosscheck.py`, decision 78), `bs_market.py`, `bs_pages.py` (Strike calculator incl. Trigger → Target plan, decisions 82 / 83), `common_price.py`, `common_pages.py`, `common_near.py` + `common_float.py` (Near common price panel), `levels.py` + `level_pages.py` (Levels, decision 81), `gift_levels.py`, `gift_pages.py`.
- Other: `config.py` (`INDEXES`: NIFTY lot 65 step 50, scans; SENSEX step 100, Manual Entry only, decision 75; defaults), `settings_store.py` (`settings.json`, token), `auth.py`, `themes.py` + `static/`, `page_memory.py`, `notifier.py`, `export_utils.py`, `pnl_report.py` + `pnl_pages.py` (Dashboard P&L report, decisions 84 / 85), `tools/edge_check.py` (edge check on the orders files, run by hand, decision 80), `deploy/` (`setup_server.sh`, `update.sh`, README).

## Decision index (full text: `docs/decisions.md`, part 1)
1. SL = real SL order at the exchange after the fill, trailing modifies it; target app-held, exits modify the SL to MARKET.
2. GTT not used (plain orders); GTT notes kept.
3. Broker interface (`brokers/base.py`), Upstox only, broker-independent.
4. Setup › Broker orders (mode, market protection, algo name, sandbox token, Test order); Upstox v3 endpoints, tags `BEP-…`, retries, error codes.
5. Doubts answered: 09:15 on Upstox, cloud use, single user.
6. Engine on the broker layer (`positions.py`): market entry, exchange SL-M, SL retries / NO SL, trailing, exits, Sandbox / Dry run behaviour, restart, chips.
7. Limit / Stop-limit entries, partial fills, cancel by order ID.
8. Cloud server: Lightsail + Tailscale, password login (`auth.py`), `bep-upstox` service, `deploy/` scripts.
9. NIFTY change % (full quote).
10. Max loss per day (now every mode, see 63).
11. Setup in bordered sections.
12. 09:15 order's own trail (09:15 order removed in 23).
13. Pair "Auto at 09:15" (reworked in 20 / 25).
14. Partial exit (SL quantity lowered first, `held()`).
15. GIFT Nifty chip (now in the ticker, 50).
16. SL raised to / above the LTP → exit at once; SL MODIFY FAILED alert.
17. Fired Pair card shows only the fired leg.
18. 09:15 BEP order switch (removed in 23).
19. Order Management › Pair & ⭐ page, filters, glowing TRIGGERED cards.
20. Pair "Auto order": opening rule, 15 / 30 s app candles, auto all day until 15:15.
21. Opponent on fired Pair cards, candle ranges in texts.
22. ⭐ skipped when a BEP cross card fires on the same option and candle.
23. The automatic 09:15 BEP order removed.
24. Same strike page removed.
25. 09:15 Pair Auto order rule from the open (cases A / B / C, `pair_open_max`).
26. 10 / 15 / 30 s timeframes only with Auto order before 09:30.
27. Black-Scholes pages (Strike calculator; Model / Time, expected move, HV).
28. Upstox WebSocket feed (LTPs, candle closes, early rounds).
29. Header clock (server IST).
30. Partial exits as rows in Order Details, total P&L.
31. Order Details: Detail behind an ⓘ.
32. GIFT → NIFTY page.
33. Inputs remembered until restart (`page_memory.py`).
34. Near BEP page.
35. No live LTP for closed orders.
36. Most recent SL setting wins (trail ON / OFF, `sl_prev`, `floor`); exchange SL shown on the card.
37. Pair & ⭐ cards expire (15 min, at the close); Expired / Failed sections.
38. Full review + dead-code cleanup.
39. Black-Scholes Option chain removed.
40. Order safety: no-reply orders, retries, partly filled SELLs, SL limit gapped, no slicing, NOT MANAGED badge.
41. Engine robustness: new day, IST, Logs counter, atomic cards file, per-step errors, clicks deferred during the position step.
42. Exit time on the card.
43. Bar-close countdown on the card.
44. No strike pre-fill on the forms.
45. Pair orders: no opponent exit after ⚡.
46. Themes Dark / Soft Cobalt / Ember.
47. Dry run fills on every feed trade.
48. CANDLE SL exchange level (replaced by 52).
49. Floating Near BEP mini panel; click → Manual Entry card.
50. Slim header + ticker; Pause algo on Setup.
51. Name "BEP Algo" + logo.
52. CANDLE SL: the close exits, far safety SL-M (switch, points below the level); exit reasons Trailing SL / Safety SL / SL.
53. Limit / stop-limit price shown until the fill.
54. BEP Support only from above (touch and go / one-candle failed breakdown).
55. Support needs the candle before clear of BEP.
56. Broker calls over IPv4 only (`IPv4Http`).
57. Strike chart popup (ECharts).
58. Dashboard funds + P&L per mode, compact cards, 👁.
59. Support board 1m / 3m / 5m from the switch on (lanes).
60. Switches: add ⭐ / BEP cross cards.
61. SL / Target on the Manual Entry form; live LTP on the form.
62. Completed cards fold away.
63. Max loss in every mode; Max trades/day = warning at ⚡.
64. Alerts switch per page.
65. Order Management badges count current cards only.
66. Option expiry rolls over on the always-on server.
67. Black-Scholes › Common price (CE = PE per strike, ATM ± 5, Freeze, + Pair).
68. Common price before the open (VIX for all, refresh from 09:08).
69. Setup › Start in (the mode after a restart).
70. No Delete on a card with an open order; Order Details › Show card.
71. Orders closed in the Upstox app: Live positions check + Closed in Upstox button.
72. Common price refreshes every 5 min on the clock (09:10, 09:15, …), Refresh now, Next update.
73. Near common price panel: at each 5-min close, CE / PE legs within ±10 of their common price (frozen first); opens by itself; click = + Pair.
74. Dashboard "Orders today": a line by status under the count ("4 sent · 2 cancelled · 1 failed"); all modes still counted.
75. SENSEX for Manual Entry only: NIFTY / SENSEX toggle (opens on NIFTY), own BEP CSV (else calculated), own expiry, lot from Upstox contracts, own order defaults; no scans / Pair / Near; shared max loss; Order Details filter.
76. Near common price alerts OFF by default: "Near alerts" switch on the Common price page (saved); OFF = no toast and the panel doesn't open by itself (it still updates, Log line kept).
77. Manual Entry Product Intraday / Delivery (opens on Intraday): Delivery orders go as product D, held overnight (SL-M placed again next morning at the last level, none overnight), carried into the next day's files, exit at the exit time only on expiry day. Exit time on Setup (default 15:20, before Upstox's 3:25 PM square-off); market close 15:45 (SEBI CAS 2.0, 7 Dec).
78. Black-Scholes cross-checked against qtmath in tests only (`tests/test_bs_crosscheck.py`, `requirements-dev.txt`; skipped without it); `bs_calc.py` unchanged.
79. GitHub Actions runs ruff F + all unit tests (qtmath cross-checks must run, not skip) on every PR / push to `master`, Python 3.14, IST; ✅ / ❌ on the PR before "merge PR #n"; no app or server change.
80. `tools/edge_check.py` (run by hand, no app change): closed trades of one mode (Live default) from the orders files, gross and net of estimated charges (editable table: Rs 20/order, STT 0.15 %, …), overall / per day / per order type, qtmath verdict + trades still needed; `edge_trades.csv`, `edge_daily.csv`.
81. Black-Scholes › Levels (Level → CE / PE, the friend's method): saved NIFTY levels; per level, strikes ± 100 with CE / PE priced at the level (rate 0 switch ON, India VIX or Manual IV, calendar days), SL = entry − 2 (saved points), live LTPs, parity check; click = Manual Entry card with a CANDLE 5m SL, nothing sent; "How to use · the rule" on the page; no alerts.
82. Strike calculator › "Trigger → Target plan" (Trigger NIFTY box): ① CE / PE now, ② at the trigger (entry), ③ at the target per possible time + ★ Likely (bought leg's target price, opponent's decayed value, chance NIFTY is there), ④ likely time in market minutes (50 % touch chance); strike nearest the trigger; planning only.
83. One strike for the whole Strike calculator: the Strike box, else the strike nearest the Trigger NIFTY, else ATM (plan, What if, Time decay, advanced all on it).
84. Dashboard › "P&L report" card (`pnl_report.py`, `pnl_pages.py`): From / To date (both included) + mode (Live default / Sandbox / Dry run / All), closed trades from the orders files via `tools/edge_check.py` (gross, estimated charges, net), summary tiles, per-day and per-trade tables, CSV, "How to use", Reset button, collapsible panel; read only.
85. Dashboard › P&L report, Live mode reads Upstox's own Trade P&L report (F&O only, Upstox's charges, per-day charges); Sandbox / Dry run / All still use the orders files.
86. BEP Support switch "Count retest right after a breakout" (default OFF): the touch right after a breakout candle counts as a support (rule 2).
87. Replay accepts today after the 15:45 close (intraday candles); before that it says today runs live.
88. Order Details BEP column for Manual Entry orders = the strike's BEP (CSV, else calculated), not the entry / limit price.
89. Floating Near BEP panel: the ▲ / ▼ column shows the strike's BEP (green / red = above / below).
90. Exits (CANDLE close, target, trailing SL) react on the feed trade (`MarketFeed.on_ticks` → `_fast_exit`), not the 2 s round; 0.5 s / 2 s stay as fallback.
91. Enter presses the default button of a dialog (Save, Square off, Cancel order, Send anyway ...); not in textareas / dropdowns, not on the Live-switch dialogs.
92. Setup › BEP files: NIFTY and SENSEX each in their own box, status lines named ("NIFTY BEP file: ...", "SENSEX BEP file: not uploaded").

93. Near common price panel = the ATM strike's CE and PE rows (LTP + the common prices of ATM-5 and ATM+5) and a MATCH / No match line (whole numbers equal); 230 px like Near BEP; the Close / Diff leg table is gone (28 Dec).
94. Manual Entry form shows Total (price x lots x lot size) next to LTP / BEP; display only.
95. Target popup of a sent order also offers None (removes the target).
96. SL on another strike: Manual Entry SL type OTHER STRIKE 3m / 5m (+ popup after placing): exit when that strike's candle closes above the level; safety SL-M = fill - Setup points; no trailing.
97. Manual Entry form: a tooltip on every control (Strike, CE / PE, Lots, Order, Trigger, price, LTP, BEP, SL / Target types and values, Other strike, buttons), because labels such as OTHER STRIKE are cut off in narrow boxes; display only.
98. Sniper Levels floating panel (`sniper.py`, `sniper_float.py`): level of a strike = (PDC of the CE 2 strikes above + PDC of the PE 2 strikes below) / 2; the 2 CE + 2 PE of ATM +- 2 nearest their own level, picked like Near BEP; near = 10 points; no alerts; own header icon.
99. CE / PE meeting point (`meeting.py`): ATM -1 / ATM / ATM +1 (09:15 open, fixed), 1-minute CE - PE gap sign change = meeting, interpolated price; table + chart on Strike Signals › CE / PE meeting; sideways tag; display only. BEP Support renamed "Strike Signals" (labels only).
100. CE / PE meeting chart (`meeting_chart.py`): CE candles over PE candles of the strike, candle box 1 / 3 / 5 min, Met dots, meeting price line, OHLC of both under the mouse, zoom + Reset; chart only, no backtest trade marks; display only.
101. Recent meetings floating panel (`meeting_float.py`, header handshake icon): CE / PE meetings of ATM -1 / ATM / ATM +1 from the last N minutes (default 5, box in the panel, saved), newest first; display only, no alerts.
102. ↗ on the Recent meetings panel: pops it out into an always-on-top Document Picture-in-Picture window (Chrome / Edge, localhost or https; one window; closing it puts the panel back); `bepPopOut` in `near_float.py`.
103. Strike Signals › CE / PE meeting: box "Strikes each side of ATM" (default 1, 0-5, saved); the Recent meetings panel follows it.
104. Manual Entry Target type OTHER STRIKE touch (also the Target popup): exit the whole trade when another strike's live price touches a level (At or above / At or below); `Engine.check_ref_touch`, app-watched, no exchange order.
105. Manual Entry top: the help paragraph sits behind a ? icon next to the title (click); Near BEP, Sniper Levels and Recent meetings show as three fixed cards of the same size (`build(engine, inline=True)` in `near_float.py` / `sniper_float.py` / `meeting_float.py`); the header popups are hidden while they show; the cards are hidden in Compact view and on a phone (width <= 600 px), where the header popups work as on other pages; display only.
106. Manual Entry form: every label sits above its control (no placeholder labels), every box / dropdown 120 x 42 px, every pill (CE / PE, Order) 42 px high; "Trigger (LTP rises to)" is now "Trigger" (full text in the tooltip); LTP / BEP / Total stay together; display only.
107. Manual Entry cards under the form split into Live / Dry run sections (Sandbox when used) per index, each its own fold (click the heading), with open cards, Completed fold and P&L; a card sits in its order's mode, an unplaced one in the current mode; display only.
108. Support / resistance levels of the ATM / ATM +-1 CE and PE (`sr_levels.py`, `sr_float.py`): 5-min touches within 3 points or 2.5 % of the price, 2 touches 10 min apart, Broken / Flipped, CE / PE agree; one support + one resistance per option (most touches), the rest in a folded "Earlier levels"; table on the CE / PE meeting page, fourth card on Manual Entry, header popup; display only.
109. One field style on every page (`themes.BASE_CSS`, like Manual Entry): the label of every box / dropdown sits above it, boxes 42 px high, plain boxes 120 px wide (w-20..w-48; w-full / flex ones keep their width), toggle pills 42 px high; "... touches" style labels on Strike Signals › CE / PE meeting became "Level: touches" etc.; display only.
110. Strike Signals › CE / PE meeting: meetings today grouped to one row per strike and meeting price (within 3 points / 2.5 %): count, first → latest time, last crossing; full list in a closed "Show every meeting" fold; display only.
111. Support / resistance rule reworked (`sr_levels.py`): a touch is a turn (high / low beats the 2 bars each side), touches within the zone (3 points or 1.5 % of the price) are one level, a new touch needs a pullback of 2 zones; a flipped level restarts its count in the new role; hover on Touches lists each touch (time, price).
112. Strike Signals › CE / PE meeting: every table sorts by a click on a heading, opening sorted by its time column, newest on top (S/R: Last touch); numbers sort as numbers; the sort stays while rows refresh; display only.
113. Near BEP and Sniper Levels keep their last values across a restart (`last_view.py`, `last_view.json`, git-ignored): rows saved every ~20 s in market hours, loaded at start, shown dimmed with "last at HH:MM" while the market is closed, replaced at the next market-hours refresh; display only.
114. Manual Entry Order = Other strike: market entry the moment ANOTHER strike's live price touches a typed level (watch strike / CE-PE / At or above-below / Level); armed by ⚡ or Add & place, fires at once if already past, once per card; display on the card; no alerts.
115. Meeting / S/R strikes: ATM follows the live NIFTY price (moves only 10 points past the midpoint, `config.MEETING_ATM_BUFFER`), not the 09:15 open; display only.
116. Touches on the other-strike entry (114) and Target touch (104) also offers Close above / Close below + a Candle box (1 / 3 / 5 min): decided when a candle of that strike closes past the level (feed close, candles closing after arming / placing only; not the live price).
117. Manual Entry form: LTP / BEP / Total sit on their own full-width line under the entry boxes, each with a minimum width, so a growing number never pushes them down or sideways; display only.
118. Top bar P&L chips after the Open chip (`Engine.header_pnl`): "Today" = current mode's booked + open P&L before charges (Live: Upstox's own figure when read), "Open" = combined P&L of that mode's open trades (name when one, tooltip lists all); Dry run / Sandbox tagged DRY / SBX; fixed-width boxes; one 👁 shared with the Dashboard P&L card (saved per browser); hidden on a phone; display only.
119. Support / resistance: strikes that were in range earlier today stay in "Earlier levels" until the end of the day (also after a restart); a touch = wick tip beyond the bodies (not wicks) of the 2 bars each side; main level = most touches minus the bars that went past it; display only.
120. Other-strike entry with Close above / Close below: a candle closing 5+ points (box, 0 = off) past the level is not bought at once; it waits until the watched live price is back at level + 2 (Close above) / level - 2 (Close below) (box), then buys; waits until the exit time; entry only, not the Target.
121. Support / resistance shows right after the 2nd touch: a candle that closes back from its tip by the zone counts at once (else 2 candles later), touches 5 min apart, levels touched in the last 30 min show next to the main ones, "?" = candle not closed yet; the user's own two-candle rule is parked; display only.
122. Support / resistance Status shows "came in range at HH:MM" for a strike that came near ATM later in the day (its earlier touches were filled in from the day's candles); display only.
123. Top bar shortcut: the Manual Entry icon right of the P&L chips opens Order Management › Manual Entry from any page; navigation only.

**Inherited from BEP-AlgoDelta** (`docs/decisions.md`, part 2; PR numbers there are BEP-AlgoDelta's; any AlgoDelta JSON / webhook / `squareoff_position` part is replaced by decision 6): 1 polling fix · 2 NIFTY only · 3 AlgoDelta JSON (gone) · **4 trailing SL rule** (high − gap in steps, never down) · 5 09:15 order (removed) · 6 Order Details · 7 Order Management sections · 8 targets per type · 9 per-order SL / Target (LTP / POINT / CANDLE) · 10 UI · 11 per-card trailing · 12 manual square-off · 13 Manual Entry · 14 target read at placing · 15 cards · 16 Manual Limit · 17 Limit on all cards · 18 editing after placing · 19 card box names · 20 arming on a touch, Trigger on Live LTP · 21 LTP on forms · 22 open P&L · **23 warnings at ⚡** (SL at / above the buy price, far above BEP) · 24 support fixes (replaced by 54) · **25 BEP Pair cross, Replay** · 26 short toasts · 27 BEP box on cross cards · **28 Stop-limit + limit-above-LTP warning** · 29 Manual BEP, Target None.

## Daily checklist (user, BEP Upstox)
1. Before 09:15: start the app (on the server it runs all day; since decision 41 it starts a new day by itself and asks for today's BEP CSV). On Setup, enter today's Upstox token and upload the BEP CSV; the order defaults are already saved.
2. Check the order mode in the header (DRY RUN / SANDBOX / LIVE). After a restart the app is in Setup › Broker orders › **Start in** (decision 69: Live on the server once chosen there); the toggle changes it for now: Dry run, Sandbox (sandbox token saved) or Live (static IP registered in the Upstox app). In Live a restart acts at once (Pair Auto order cards and armed entries can place orders).
3. Keep the app running (PC, or the cloud server, which runs it all day): the SL is at the exchange, but trailing, the target, candle SLs and the exit time (Setup, 15:20) need the app; Delivery positions need it each morning to put the SL back. On the server, open it through Tailscale and log in.
4. Add Order Management rows before 09:15 if you want first-candle triggers.

## Open items / to check
- **After merges in market hours:** the user runs `cd ~/BEP_Upstox && bash deploy/update.sh` on the server only after 15:35 (never in market hours: the app restarts in the Start in mode). Remind them after each merge. Claude has no server access.
- **Not yet seen with real Upstox data:** a Delivery (NRML) order, its next-morning SL-M and the positions check on a carried position (77); Upstox's F&O square-off time after 7 Dec (3:25 PM assumed); SENSEX option contract `lot_size` and a first BSE_FO order (75); decision 71's positions / order book fields (`instrument_token`, `quantity`) on the first order sold in the Upstox app; Common price at ~09:10 (pre-open NIFTY / VIX, decision 68); GIFT Nifty key (15); ticker instrument search (50); Upstox option-chain IV / POP fields and theta / vega vs Upstox (27); HV from daily candles (27); real Upstox timeouts (40).
- **Friend's calls (11 Dec, chat analysis, `docs/history.md` 11 Dec note):** entry and opponent = the CE and PE of one strike priced at the **same NIFTY level** with **rate 0** (strike + CE − PE = the level: 25,700.0 / 25,780.0 / 25,938.7; 11 Dec 13:24 "850pe above 108.25" = the same 25,938.7 level again, so he keeps levels across days), IV ~13–15 % (India VIX? ask for VIX at the call times), levels = chart levels (previous day low / swing highs); SL ≈ entry − 2 on a 5-min close; target rule unknown. Collect more calls + VIX to confirm. Built as Black-Scholes › Levels (81): check its prices against his next calls.
- **Edge check (80):** not yet run on real Live orders files; check the charges table once against an Upstox contract note (STT, NSE rate, brokerage cap).
- **GitHub Actions:** "Node.js 20 is deprecated" warning; offered bump to `actions/checkout@v5` / `actions/setup-python@v6`, not yet asked for.
- **Not yet tested live:** partial exit, the exchange refusing a SELL SL above the LTP (16), the CANDLE safety SL-M flow (52).
- **Replays to check (from 6 Dec):** 1 / 3 / 4 Dec 25800PE on the Support board (decision 54); a BEPAlgoBacktest run with the from-above rule ON vs OFF.
- **2027 NSE holidays:** add to `config.MARKET_HOLIDAYS` from the official circular when the user sends it (no reminder wanted).
- **Discussed, not built:** **Copy trade Upstox → Dhan (15 Dec, later; `docs/history.md`):** Manual Entry orders only (no Pair / BEP Support); GIFT / NIFTY PDH / PDL support-resistance (needs more input); pairing different strikes for the common price; an order-update WebSocket; a rate limiter; "Opponent rule" switch and CE only / PE only on the Pair form.
- **Branch:** one new branch per PR from `master` (11 Dec: `claude/bs-qtmath-crosscheck`, `claude/ci-tests`, `claude/edge-check`, `claude/docs-friend-calls`, `claude/level-ce-pe`, `claude/trigger-target`, `claude/trigger-strike`); merged head branches are deleted automatically on GitHub.
