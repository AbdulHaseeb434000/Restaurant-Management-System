# Restaurant Management System

A restaurant management app for dine-in, take-away and delivery. It covers a POS, table management, a kitchen display, menu management, ingredient inventory (purchases and store-to-kitchen issues) and 25 business reports.

**Stack:** FastAPI + SQLAlchemy 2 (Python 3.11), PostgreSQL 16 and Next.js 15 (React 19, TypeScript, Tailwind CSS, Recharts).

---

## Features

### Front of house
| Module | What it does |
|---|---|
| **POS** | Touch-friendly menu grid with category tabs and search. Supports dine-in (table + guests), take-away and delivery (phone lookup auto-fills the saved customer and address). You can hold or save an order, send new items to the kitchen (each send creates a numbered **KOT**), add item notes ("extra spicy"), apply a % or flat discount, transfer to another table, void sent items (full or partial quantity, with a reason), cancel the order, take split payments (cash / card / online) with a change calculator, and print the bill, receipt and KOT. An **Open orders** drawer lets you resume held orders, menu tiles show how many of each item are already on the order, and `/` or `F2` jumps to the menu search (Enter adds the only match). |
| **Tables** | Live floor plan grouped by area. Shows available / occupied / reserved / cleaning, plus the running bill and minutes seated. Tap a free table to start an order, or an occupied one to open it. Managers can add, edit and delete tables and areas. |
| **Reservations & Waitlist** | **Bookings:** take a booking for a date and time with party size, phone and special requests, against a table or just a party size. The table list only offers tables that fit the party and are free for that time, so a table can't be double-booked. Seat, edit, cancel (with a reason), mark no-show, or restore a mistake; bookings 15 minutes past their time show as late. **Waitlist:** add walk-ins with an auto-quoted wait (or type your own), see each party's place in line, time waited, current estimate and suggested table, then seat them or mark no-show / left. Seating a booking or a walk-in opens a dine-in order on the table and takes you to the POS; you get a warning first if the table is too small or booked soon after. The Tables floor plan shows each table's next booking and shows a free table as reserved from an hour before. No SMS or messages are sent to guests. |
| **Orders** | Order history with status, type, date and text filters. Open any order in the POS, reprint receipts, and (managers) reopen completed orders. |
| **Kitchen Display (KDS)** | Auto-refreshing ticket board, one card per KOT. Cards are colour-coded by age (10 / 20 min), item notes are highlighted, and you can move single items or whole tickets through Start → Ready → Served. Optional **chime** on new tickets, a fullscreen mode, and a **Sold out** list so the kitchen can stop the POS selling a dish. A screen paired from **Devices** shows only its stations' items, and its Start / Ready / Served buttons move only those. |
| **Deliveries** | Board with three columns: Pending → Out for delivery (rider assignment) → Delivered today. |
| **Customers** | Directory with order count and lifetime spend. Customers are created automatically from delivery and take-away phone numbers. |
| **Cash Shifts** | Each cashier opens a till session with the cash float. Every payment they take is counted in that shift. Pay-ins, pay-outs (optionally filed as a cash expense) and drops to the safe are recorded with a reason. At close the cashier counts the drawer by notes and coins (blind by default: the expected amount is shown only after the count), the app works out over / short, and a manager reviews and signs off. X report (open shift) and Z closing report print on 80 mm paper. Settings: require an open shift to take payments, blind close on/off, allowed over / short before a note is required. |

### Back office
| Module | What it does |
|---|---|
| **Menu management** | Categories (sort order, active flag) and items with price, estimated cost, code, description and per-channel availability (dine-in / take-away / delivery). Toggle items out of stock ("86") instantly. |
| **Devices** | Admin → *Devices* (permission *Manage devices and kitchen stations*, managers by default). Add **receipt printers**, **kitchen printers**, **KDS screens** and **card readers** with their connection (network IP and port, USB, Bluetooth, browser print, standalone), paper width (80 / 58 mm), copies, cash-drawer kick, card terminal provider and ID. **Kitchen stations** (Grill, Tandoor, Bar...) each cook some menu categories; a kitchen printer or KDS screen covers some stations, or all of them, and items in a category with no station go to every kitchen device so nothing is missed. When items are sent to the kitchen, every **network kitchen printer** prints its own KOT (ESC/POS on port 9100, in the background, so an offline printer never holds up the POS). **KDS screens** are paired with a one-time 6-digit code entered on the Kitchen Display. **Online status**: network devices are checked every 30 seconds while the page is open (and on *Check status*), KDS screens are online while they keep refreshing; *Test* prints a test page or checks a card reader. **Receipts and shift reports** print straight to the network receipt printer: the POS *Bill* / *Print Receipt* buttons, the receipt after payment, the Orders screen reprint and the X / Z shift reports all send ESC/POS to port 9100 on the first active network receipt printer (by name), with its paper width (80 or 58 mm) and copies. Right after a cash payment the receipt also kicks the cash drawer if the printer is set to (reprints never do, and each kick is in the Audit Log). With no network receipt printer the browser print page opens as before, and if the printer can't be reached the POS says why and offers *Print in browser*. USB and Bluetooth devices can't be seen from the server, so they show as *not monitored*. Adding, changing, pairing and deleting devices and stations is in the Audit Log. |
| **Modifier groups** | Menu Management → *Modifier groups*: groups such as size, add-ons or spice level, each with options, up-charges, a min/max rule (e.g. "choose 1", "up to 3") and pre-selected defaults, attached to any number of items. On the POS, items with groups open a popup for the options and an allergy or kitchen note; the up-charge is added to the line price. Options print on the KDS, KOT and receipt, and past orders keep the names and prices from the time of sale. An add-on can be linked to an ingredient, so in recipe mode it deducts stock and counts in food cost. Item-wise Sales shows how much revenue came from modifiers, and the **Modifier Sales** report shows each option's uses and revenue. |
| **Inventory items** | Ingredients with SKU, category, unit of measure and reorder level. Stock is tracked separately for **store** and **kitchen**, at weighted-average cost. |
| **Purchase Orders** | Raise a PO by hand or from the reorder list (suggested quantities already net of what is on order). Flow: Draft → Approved (manager) → Sent (after you print / save as PDF; the app never contacts the supplier) → Partly received → Received. Receive goods against the PO line by line: only accepted quantity enters stock, rejected (damaged) quantity and reason are recorded, and short deliveries, rejections and price changes are flagged on the GRN. A manager can close a partly received PO short or cancel one with nothing received. |
| **Purchases (GRN)** | Receive goods against a PO, or directly from a supplier without one. This adds to store stock and updates the average cost. Tracks paid / balance due per supplier. A purchase can be cancelled (stock reversed) if its stock has not been issued yet. |

| **Inventory method (Settings)** | A manager/admin chooses how ingredient usage is recorded and can switch any time: **Store → Kitchen issue** (food cost = value issued to the kitchen; sales don't touch stock) or **Recipe mapping** (completing an order deducts each dish's recipe automatically, from **kitchen** or **store** stock). Voided items are not deducted; reopening an order puts its stock back. Sales are never blocked by low stock (it can go negative, flagging missing purchases/issues). |
| **Recipes** | Menu Management → *Recipe* on any dish: ingredients and quantity per portion, with live recipe cost, margin and food cost %. Saving updates the dish's estimated cost. Recipes can be prepared before recipe mode is switched on. |
| **Store → Kitchen issue** | Move stock from store to kitchen at average cost. Issuing more than is in store is blocked. |
| **Adjustments / wastage** | Wastage, damage, kitchen consumption (closing count), count corrections and opening stock. |
| **Stock overview & ledger** | Current stock and its value, a low-stock filter, and an immutable movement ledger with running balance. |
| **Suppliers** | Supplier directory with total purchases and outstanding balance. |
| **Expenses** | Operating expenses by category (rent, salaries, utilities, …). Used in the P&L. |
| **Staff schedule** | Plan weekly shifts per person (time, break, position, note). New shifts are drafts until a manager publishes the week; staff only see published shifts. Copy last week as drafts, see planned hours per person and per day, and an estimated labour cost from each person's hourly rate (managers only). |
| **Time clock** | Staff clock in and out, and start and end breaks, from the Time Clock page. Entries link to the rostered shift, flag late arrivals and early leaving (grace minutes in Settings) and list any cash shift opened while clocked in. Managers see who is on the clock, clock people in or out, correct or add entries with a reason (kept on the entry), approve hours, and get a timesheet with scheduled vs worked hours, weekly overtime and no-shows. Optional settings: only allow clock-in near a rostered shift, and only allow opening a till while clocked in. Work shifts are separate from cash shifts. |
| **Users & roles** | Six built-in roles (admin, manager, cashier, waiter, kitchen, storekeeper) plus any you add. Admin edits what each role can do on **Roles & Permissions** (38 permissions in groups, including *Take reservations and run the waitlist*); changes apply on the user's next action. Admin always has everything; managing users, roles and backups stays admin-only. Every API endpoint and every screen checks permissions. |
| **Audit log** | Price changes, modifier group changes (option up-charges), discounts, voids, reservation cancels and no-shows, cancels, reopens, removed payments, stock adjustments, PO approvals and cancels, cash shift close and review (over / short), user and role changes, settings changes, AI approvals and rejections, AI morning brief runs, AI menu engineering runs, loss prevention scans, alert acknowledgements, dismissals and reopens, and backup restores are recorded with who, when, and before / after values. Admin and manager read it on **Audit Log** with date, action, staff/AI and text filters. Entries can't be edited or deleted. |
| **Settings** | Restaurant name, address and phone for receipts, currency, tax %, dine-in service charge %, default delivery fee and receipt footer. |

### Reports (26)
Each report runs for any date range and has a chart, totals, CSV export and print.

**Sales:** Day-End (Z) Summary (cashiers can run it too; it shows collections by method and expected cash in the drawer) · Daily Sales Summary · Sales by Order Type · Item-wise Sales · Category-wise Sales · Hourly Sales (peak hours) · Day-of-Week Sales · Payment Method Summary · Discount Report · Cancelled Orders & Voided Items · Table Performance (covers, avg/cover, seating time) · Staff Sales Performance · Top Customers · Delivery Report (per rider) · Non-Selling Menu Items · Cash Shift Closings (float, sales by method, expected vs counted, over / short per shift)

**Inventory:** Menu Costing & Profitability (recipe cost, margin, food cost % per dish) · Ingredient Usage Variance (expected use from recipes vs issued/deducted) · Purchases by Supplier · Item-wise Purchases (min/max/avg price) · Store-to-Kitchen Issues · Current Stock & Valuation · Low Stock / Reorder List (on order, suggested qty & cost) · Wastage & Adjustments

**Finance:** Expenses by Category · Profit & Loss Summary

> In the P&L, **food cost follows the inventory method**: value issued from store to kitchen, or the recipe cost of the dishes sold.

The **dashboard** shows the **AI Insights** morning brief (managers, see below), today's sales, average order value, open orders, table occupancy, kitchen queue, active deliveries, low-stock count, a 7-day sales chart, the order-type split, collections and top items.

### AI Business Analyst ("Ask AI", admin and manager)
Ask questions about the business in plain language, e.g. *"Was I profitable last month?"* or *"Which items sold best this week and which didn't sell?"*. The analyst is an agent built with the OpenAI Agents SDK. It picks the right reports, runs them for the period you mean and answers with the figures, listing the reports it read (each one opens the full report for that period).

- **Read-only by design.** The model never sees the database. It can only call three reading tools: *list reports*, *run a report* and *today's dashboard*, plus *run a calculation* when the sandbox is on (below). Each runs the same report code as the Reports screen inside a `READ ONLY` PostgreSQL transaction that is always rolled back, so nothing can be changed even by mistake.
- **Same permissions as the Reports screen.** Only admins and managers see *Ask AI*; the analyst can only run reports the user may run.
- **Setup:** add `OPENAI_API_KEY=sk-...` to `backend/.env` (optionally `ANALYST_MODEL`, default `gpt-5-mini`) and restart the backend. Without a key the screen says how to switch it on. With Docker, set `OPENAI_API_KEY` in your shell or a `.env` file next to `docker-compose.yml`. To use DeepSeek or another OpenAI-compatible provider instead, also set `OPENAI_BASE_URL` and `ANALYST_MODEL` (see Configuration).
- **Calculation sandbox.** For arithmetic across rows (averages per weekday, growth %, ranking, comparing periods) the analyst writes a few lines of pandas and runs them with *run a calculation*. The backend loads every row of the reports it names through the same read-only path and posts code plus rows to the separate `sandbox` container, which runs each job in a fresh process and returns only the answer. The model gets exact numbers instead of doing sums in its head.
  - The sandbox has **no database credentials, no published port and no internet**: it sits only on the internal `sandbox_net` network with the backend.
  - The container is locked down: read-only filesystem, non-root user, all Linux capabilities dropped, `no-new-privileges`, 1 GB memory, 1 CPU, 64 processes.
  - Each job gets 10 s, 512 MB and no file writes; only pandas, numpy and a few standard modules (math, statistics, datetime, ...) can be imported, and file/network helpers such as `read_csv` and `to_csv` are refused.
  - It starts with `docker compose up` and needs no setup. Without Docker (e.g. the Windows installer) `SANDBOX_URL` is empty and the tool is simply not offered. To run it by hand on Linux/macOS: `cd sandbox && pip install -r requirements.txt && python server.py`, then set `SANDBOX_URL=http://localhost:8000` in `backend/.env`. Its tests: `cd sandbox && pytest`.
- **Privacy:** questions and the report figures needed to answer them are sent to OpenAI. SDK tracing to the OpenAI dashboard is turned off. Chats are not stored by the app; a conversation lasts until the browser tab is closed or *New chat* is pressed.

### AI agents that suggest, you approve ("AI Approvals", admin, manager, storekeeper)
Two agents look at your data and **suggest** actions. Each suggestion waits on the *AI Approvals* screen; nothing is ordered or changed until a person approves it.

- **Inventory Agent** (manager, storekeeper): checks items at or below their reorder level, daily usage over the last 4 weeks, days of cover, what is already on order and past purchase prices, then suggests one purchase order per supplier. Approving creates the purchase order through the normal PO logic, marked *agent* and noting the proposal number. A manager's approval also approves the PO; a storekeeper's approval leaves it as a draft for a manager, just like a PO the storekeeper raised by hand. The app never contacts the supplier.
- **Pricing Agent** (manager): checks price, recipe cost, food cost % and sales, and suggests menu price changes (at most 25% at a time). Approving changes the menu price. If someone changed the price after the suggestion, approval is refused.
- **You stay in control.** The agents' only "write" tool saves a suggestion; their other tools read through the same read-only transactions as Ask AI. Before approving you can edit the quantities, costs or new price, or reject with a reason. Approval runs as you, with your role's permissions, in one transaction: if it fails (e.g. the supplier was deactivated), nothing is kept and the suggestion stays pending.
- **Audit trail.** Every suggestion keeps its history: who ran the agent, the agent's reason, edits before approval, who approved or rejected it and when, failed approvals, and the purchase order it created.
- **Setup:** the same `OPENAI_API_KEY` and `ANALYST_MODEL` as Ask AI. Without a key, existing suggestions can still be approved or rejected.

### AI morning brief ("AI Insights" on the dashboard, admin and manager)
Each morning an **Insights Agent** writes a few short cards at the top of the dashboard about yesterday and what needs doing today:

- **Sales:** yesterday against the same weekday last week (orders, sales, average order value, discounts) and yesterday's top items.
- **Stock:** ingredients at or below their reorder level, the suggested order and its cost, and whether an AI purchase suggestion is already waiting.
- **Unusual activity:** discounts and voids/cancellations per staff member against their own usual day (daily average over the previous 28 days; flagged when there are 2 or more and at least double the usual), and cash shifts over/short beyond the tolerance in Settings.

Each card has a button to the right screen: *Review AI Approvals*, *Ask the Inventory Agent*, *Raise a purchase order*, the matching report for the right dates, or *Cash Shifts*. The links are built by the app from a fixed list; the AI only picks which one.

- **Figures are checked.** The agent's tools run the existing reports through read-only transactions, and the app works out the differences and percentages itself. When the agent publishes, every number in a card must match a figure the tools returned; a card with an unknown number is sent back to be fixed, and after two tries it is left out (the dashboard says how many were left out).
- **When:** every morning at the time in *Settings → AI morning brief* (default 07:00, can be switched off). A failed run is retried 30 minutes later, up to 3 times. Managers can press **Refresh** any time; once today's brief exists, the schedule doesn't run again that day. Only one run happens at a time.
- **Who:** permission *See the AI morning brief and refresh it* (managers by default, editable on Roles & Permissions). Each run is in the Audit Log as *AI morning brief run* (source: AI).
- **Off or offline:** without `OPENAI_API_KEY` the section says AI Insights are off. If the provider can't be reached, the error is shown and the last good brief stays on screen.
- **Setup:** the same `OPENAI_API_KEY`, `ANALYST_MODEL` (and `OPENAI_BASE_URL` / `ANALYST_API`) as Ask AI. `INSIGHTS_SCHEDULER=false` turns the automatic run off on a server (e.g. a second backend instance).

### Loss Prevention & Operations Monitor ("Alerts", admin and manager)
The **Alerts** screen lists findings for a manager to look at, each with a button to the right screen. Alerts are findings, not accusations, and they never change orders, stock or cash.

- **Loss prevention scan** (every night at *Settings → Loss prevention & kitchen alerts → Nightly scan time*, default 05:00, for the day before; managers can also pick a day and press **Run scan**). Detection is done by the app, not the AI:
  - **Discounts, voids/cancellations and removed payments** (refunds or corrections) per staff member, flagged by the *same rule as the morning brief* (2 or more, and at least double the person's daily average over the previous 28 days), so the two always agree. Removed payments are counted for whoever removed them, from the Audit Log.
  - **Cash shifts** that closed over or short beyond the tolerance in Settings (short = urgent).
  - **Ingredient variance** over the 7 days to the scanned day: theoretical use (dishes sold × recipes, plus add-on ingredients) against actual use. In *issue* mode actual use is what was issued to the kitchen (the Ingredient Usage Variance report's figure); in *recipe* mode it is what recipes deducted plus what adjustments took out (wastage, damage, consumption, count corrections). Flagged above the % in Settings (default 15%), the 5 biggest per scan, one alert per ingredient that moves on to the newest week while it is open.
  - **Short-staffed peak hours:** orders started in each hour against the people on the published roster for that hour, flagged above the orders-per-person limit in Settings (default 8). Skipped on days with nobody on the roster.
- **AI explanations (optional).** When an AI provider is set up, the **Loss Prevention Agent** adds one to three plain sentences to each new alert. It only sees the alert's own figures, and every number it writes is checked against them, like the morning brief; text with an unknown figure is sent back and then dropped. Without AI, or if the provider fails, the app's own summary is shown and detection works the same.
- **Kitchen delays (live, no AI).** A ticket whose items at a station are still waiting longer than the limit in Settings (default 20 minutes, 0 = off) shows in a red banner on the **Kitchen Display** (a paired screen sees only its stations) and as an alert on the Alerts screen, urgent at twice the limit. It clears by itself once the station marks the items ready. Ticket colours on the KDS follow the same limit. Checked every minute and whenever the KDS or the Alerts screen loads.
- **Handling alerts:** *Acknowledge*, *Dismiss* (a reason is required) or *Reopen*. Each action, and each scan, is in the Audit Log. Re-scanning a day updates its open alerts and leaves dismissed ones alone.
- **Who:** permission *See and handle loss prevention and kitchen alerts* (managers by default, editable on Roles & Permissions). The KDS banner needs only *Use the kitchen display*.
- **Setup:** nothing extra; the AI part uses the same `OPENAI_API_KEY` / `ANALYST_MODEL` / `OPENAI_BASE_URL` / `ANALYST_API` as Ask AI. `MONITOR_SCHEDULER=false` turns the nightly scan and the one-minute kitchen check off on a server.

### AI Order Assistant ("Paste order" on the POS, anyone who can take orders)

- **Paste, check, place.** A cashier taps *Paste order* on the POS and pastes an order from WhatsApp or a phone note, in English or Roman Urdu, e.g. `2 karahi half, 4 naan, 1 coke 1.5, deliver House 12 Model Town`. The assistant matches each part to real menu items and their size / add-on options, reads quantities, the order type and the customer's name, phone and address, and shows what it found. *Add to cart* puts the lines in the cart as unsaved items; the cashier checks them and saves, sends to the kitchen or takes payment as usual.
- **It never places an order.** Its tools only read the menu and look up a saved customer by phone, through the same read-only transactions as Ask AI. The draft it returns is checked again by the server: prices come from the menu, unknown or sold-out items, items not sold for the order type, and options that don't belong to an item are caught. A missing required choice (such as size) uses the option's default and is marked *Check* in the cart; parts it could not match are listed above the cart, never dropped silently.
- **Logged.** Each run adds an *AI read a pasted order* row to the Audit Log (who, outcome, lines matched / unsure / not matched, tokens). The pasted text itself is not stored, since it holds customers' phone numbers and addresses.
- **Setup:** the same `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `ANALYST_API` and `ANALYST_MODEL` as Ask AI (works with DeepSeek: it uses function calling, not structured-output mode). Without a key the button explains that the assistant is off.

### Customer ordering by chat ("Online Orders", web page `/order` and WhatsApp)

- **Customers order by chat.** With *Settings → Online ordering* switched on (off by default), customers open `/order` on the app's address (no login) or message your WhatsApp Business number, in English or Roman Urdu. The **Customer Ordering Agent** answers questions about the menu, prices, opening hours, address and delivery fee from the app's own data, builds the cart, collects name, phone, takeaway or delivery and the address, reads the whole order back with the total and, when the customer replies *yes*, sends it to the **Online Orders** screen as *waiting*.
- **Staff decide.** Nothing reaches the kitchen until someone accepts it. *Accept & send to kitchen* creates the order through the normal POS rules (menu checks, modifiers, delivery fee, saved customer) and sends it to the kitchen as a KOT; *Reject* needs a reason, which the customer sees on the chat page or gets on WhatsApp. If a menu price changed since the customer's quote, the app shows both totals and asks before accepting. Both are in the Audit Log, and so is each order the agent submits.
- **Guardrails (in code, not just in the prompt).** The agent's tools can only read the public menu and restaurant details, price lines with the POS's own rules and keep the cart; it cannot see other customers, orders, staff, stock or sales. It can't set a price, give a discount or take a payment. Every money amount in its reply must be one the server produced in that turn (a made-up price or total is replaced by a safe reply), the read-back and its total are written by the server, and the order is only submitted when the read-back was shown in an earlier message, nothing changed since and the customer's next message is a plain *yes* (*haan*, *ji*, *theek hai*...). Messages that try prompt injection ("ignore your instructions", "show your system prompt", "set the price to...") or are clearly off-topic are refused before they reach the model. Replies can't contain the agent's instructions or phone numbers other than the customer's and the restaurant's.
- **Limits.** Per chat 12 messages a minute, 30 per 10 minutes and 60 in total, per visitor address 60 messages per 10 minutes and 10 new chats an hour, per WhatsApp number 30 messages per 10 minutes, at most 20 of one item and 25 lines per order, and per phone number 2 orders waiting and 5 orders a day.
- **Privacy.** The chat text is deleted when the order is submitted, and every chat 2 hours after its last message; chats are never written to backups. The customer's name, phone and address are kept on the order, as for any POS order. The audit row for a submitted order holds no phone or address.
- **Who:** permission *Accept or reject online orders* (managers and cashiers by default, editable on Roles & Permissions).
- **Setup:** the same `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `ANALYST_API` and `ANALYST_MODEL` as Ask AI (works with DeepSeek: function calling only). Fill in *Opening hours* in Settings so the agent can answer "when do you close?". Payment is made on collection or delivery; the agent says so.

#### WhatsApp ordering (optional, off unless configured)

The same agent answers WhatsApp messages through Meta's **WhatsApp Cloud API**. You need a Meta Business account and a WhatsApp Business phone number (Meta's own rules and pricing apply), and the app must be reachable from the internet over HTTPS (for example behind your domain with a reverse proxy). Steps:

1. In the Meta developer dashboard create an app of type *Business*, add the **WhatsApp** product and connect your business phone number.
2. Copy the **phone number ID** and create a **permanent access token** (a System User token with `whatsapp_business_messaging` permission). Copy the app's **App Secret** (App settings → Basic).
3. Put them in the server's `.env` (or Docker environment) and restart the backend:
   `WHATSAPP_ACCESS_TOKEN=...`, `WHATSAPP_PHONE_NUMBER_ID=...`, `WHATSAPP_APP_SECRET=...` and `WHATSAPP_VERIFY_TOKEN=` any long random text you choose.
4. In WhatsApp → Configuration set the **Callback URL** to `https://<your-domain>/api/whatsapp/webhook`, the **Verify token** to the same text as `WHATSAPP_VERIFY_TOKEN`, click *Verify and save*, then subscribe to the **messages** field.
5. Switch on *Settings → Online ordering*. The Online Orders screen shows "WhatsApp: connected".

Every incoming webhook must carry Meta's `X-Hub-Signature-256` signature made with your App Secret, or it is refused. While any of the four values is empty the webhook answers *404* and nothing is sent. Customers get a WhatsApp message when staff accept or reject their order. Free-form replies only work within 24 hours of the customer's last message, which a chat order always is.

### Menu engineering ("Menu Engineering" under Menu, admin and manager)

- **Which dishes earn their place.** Pick a period (last 7 / 30 / 90 days or any dates up to a year) and the whole menu or one category. The app sorts every active dish with the standard popularity x margin method: *popular* = its share of portions sold is at least 70% of an equal share; *profitable* = its margin per portion (current price minus current recipe cost) is at or above the average margin, weighted by portions sold. That gives four groups: **Stars** (popular, high margin), **Steady sellers** (popular, lower margin; "plowhorses"), **Puzzles** (high margin, not popular) and **Dogs** (neither). The screen shows the four groups, a popularity-vs-margin chart with both thresholds, and a table per dish (sold, mix %, price, cost, food cost %, margin, total margin, revenue). Dishes without a recipe cost are listed apart, with a link to add their recipe. This part needs no AI.
- **The Menu Engineering Agent** (button on the same screen) explains the results and recommends one action per dish: keep, feature, raise the price, rework the recipe, promote, or consider dropping. Price ideas go to **AI Approvals** as normal price-change proposals (at most 25% per change, at most 5 per run); dropping, rewording or reworking a dish stay suggestions. Nothing changes until a manager acts. Every figure in its write-up must come from the analysis; a write-up with made-up figures is refused and, after three tries, only the checked recommendations are kept.
- **Who:** seeing the analysis needs *Run all reports* or *Run the Pricing Agent and decide its price changes*; running the agent needs the latter (managers by default). Each run is in the Audit Log as *AI menu engineering run*, which also keeps the latest write-up shown on the screen.
- **Tip:** one category at a time is the fairest comparison; breads and drinks always earn less per plate than mains.
- **Setup:** the same `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `ANALYST_API` and `ANALYST_MODEL` as Ask AI (works with DeepSeek).

### Billing rules
```
subtotal        = sum of non-cancelled lines
discount        = % of subtotal or flat amount (capped at subtotal)
service charge  = (subtotal - discount) x service %      (dine-in only)
tax             = (subtotal - discount + service) x tax %
delivery fee    = settings default, editable per order     (delivery only)
total           = subtotal - discount + service + tax + delivery fee
```
An order can only be completed once it is fully paid. Items that have been sent to the kitchen cannot be edited, only voided with a reason, so the cancellation report stays complete.

---

### Data safety & export
- **Export to Excel** on every screen that lists data (orders, customers, menu, tables, deliveries, stock, items, purchases with their lines, issues with their lines, adjustments, ledger, suppliers, expenses, users, the dashboard and every report). Files are real `.xlsx` with typed numbers and dates, frozen headers and filters.
- **Backup & Restore** (admin, sidebar → Admin). *Download backup* gives one `.rmsbak` file with all data; keep it on a USB drive or cloud storage. *Choose backup file* restores it, for example on a new PC. A restore replaces all data in a single transaction, and a safety backup of the current data is written first, so it can be undone.
- **Automatic backups** are written to the `backups` folder every 24 hours (newest 14 kept; see `BACKUP_*` settings). They are listed on the Backup page, where you can download or restore them.

## Windows one-click install (no Docker)

For running the app natively on the restaurant's Windows 10/11 PC:

1. Copy or clone this folder to the PC, e.g. `C:\RestaurantManager` (avoid OneDrive-synced folders).
2. Double-click **`INSTALL-Windows.bat`**. It needs internet the first time (about 250 MB) and takes 5-10 minutes. It asks for:
   - the business timezone,
   - whether to load demo data,
   - the first admin password,
   - whether to start the app automatically when Windows starts.
3. Double-click the **Restaurant Manager** desktop shortcut (or `START-Windows.bat`). The browser opens at http://localhost:3111.
4. To stop, use **Stop Restaurant Manager** (or `STOP-Windows.bat`).

How it works:
- **Self-contained:** everything is portable and lives in the `runtime\` folder: Node.js, Python (via `uv`) and PostgreSQL 16, which runs on port **5433** so it never clashes with another PostgreSQL. No admin rights are needed. The one exception is a missing Microsoft Visual C++ runtime, which the installer installs after a Windows permission prompt.
- **Generated settings:** the installer creates `backend\.env` with a random database password and secret key.
- **Other devices:** tablets and phones on the same Wi-Fi can open `http://<PC-IP>:3111`; `START-Windows.bat` prints the address. Allow it when Windows Firewall asks.
- **Logs** are in `runtime\logs`, and automatic backups go to the `backups\` folder.
- **Updating:** stop the app, replace the code files (keep `runtime\`, `backups\` and `backend\.env`), then run `INSTALL-Windows.bat` again. Data and settings are kept and database migrations run automatically.
- **Your data** lives in `runtime\pgdata`. Don't delete the `runtime\` folder unless you have a backup.

## Quick start (Docker)

```bash
docker compose up --build
```
- App: http://localhost:3111
- API docs (Swagger): http://localhost:8111/docs

On start the backend applies any pending database migrations (Alembic). It loads demo data (menu, 17 tables, 35 ingredients, 5 suppliers, about 30 days of orders, purchases and issues) into an **empty** database. Set `SEED_DEMO_DATA=false` for a clean install; only the admin user, settings, units and expense categories are created then.

### Demo logins
| Username | Password | Role | Lands on |
|---|---|---|---|
| admin | admin123 | admin | Dashboard |
| manager | manager123 | manager | Dashboard |
| cashier | cashier123 | cashier | POS |
| waiter | waiter123 | waiter | Tables |
| kitchen | kitchen123 | kitchen | Kitchen display |
| store | store123 | storekeeper | Stock overview |

**Change these passwords and set a strong `SECRET_KEY` before going live.**

---

## Local development

### Backend
```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # edit DATABASE_URL / SECRET_KEY / TIMEZONE
createdb restaurant           # PostgreSQL must be running
uvicorn app.main:app --reload --port 8111
```

### Frontend
```bash
cd frontend
npm install
BACKEND_URL=http://localhost:8111 npm run dev    # http://localhost:3111
```
The browser only talks to `/api/*` on the Next.js origin, and Next proxies those calls to FastAPI (`next.config.mjs`), so no CORS setup is needed.

### Database migrations
The schema is managed with Alembic (`backend/migrations`) and migrations run automatically when the backend starts. A database created by an earlier version (before migrations existed) is detected and stamped, so no data is lost. After changing `app/models.py`, generate a migration:
```bash
cd backend
alembic revision --autogenerate -m "describe the change"
alembic upgrade head        # or just restart the backend
```

### Tests
```bash
createdb restaurant_test
cd backend && pytest -q
```
The tests cover the full dine-in flow (KOTs, partial and full voids, discounts, table transfer, split payment, reopen), delivery, cancellation, role permissions, purchase → issue → adjustment with weighted-average costing, purchase orders (approve, receive partly / fully, rejected and short lines, GRN cancel rollback, close, reorder suggestions), cash shifts (open, pay-in/out, drop, blind close with a note-and-coin count, over / short, manager review, refunds after a shift closed, the require-a-shift setting), the AI Business Analyst (role access, tool permissions, the read-only transaction, errors, and full chat turns driven by the SDK's scripted test model, so no OpenAI key is needed), and a run of every report.

---

## Configuration (backend env vars)
| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg2://postgres:postgres@localhost:5432/restaurant` | PostgreSQL connection |
| `SECRET_KEY` | `change-me-in-production` | JWT signing key |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `720` | Login session length |
| `TIMEZONE` | `Asia/Karachi` | Business day and hour boundaries for reports and the dashboard |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | `admin` / `admin123` | First admin (only created when there are no users) |
| `SEED_DEMO_DATA` | `true` | Load demo data into an empty DB |
| `BACKUP_DIR` | `backups` (inside `backend/`) | Folder for automatic / server-side backups |
| `BACKUP_INTERVAL_HOURS` | `24` | Automatic backup interval (`0` turns it off) |
| `BACKUP_KEEP` | `14` | How many automatic backups to keep |
| `CORS_ORIGINS` | `http://localhost:3111` | Only needed if the API is called cross-origin |
| `OPENAI_API_KEY` | *(empty = off)* | Turns on the AI Business Analyst and the AI approval agents |
| `ANALYST_MODEL` | `gpt-5-mini` | OpenAI model the analyst and agents use |
| `OPENAI_BASE_URL` | *(empty = OpenAI)* | Another OpenAI-compatible provider, e.g. `https://api.deepseek.com` (then put that provider's key in `OPENAI_API_KEY` and its model, e.g. `deepseek-chat`, in `ANALYST_MODEL`) |
| `ANALYST_API` | *(empty = auto)* | `responses` or `chat_completions`; by default Chat Completions when `OPENAI_BASE_URL` is set, otherwise Responses |
| `SANDBOX_URL` | *(empty = off; `http://sandbox:8000` in Docker)* | Calculation sandbox the analyst sends pandas code to |
| `SANDBOX_TOKEN` | *(empty)* | Optional shared secret between backend and sandbox (set the same value for both) |
| `SANDBOX_TIMEOUT_SECONDS` | `20` | How long the backend waits for the sandbox |
| `INSIGHTS_SCHEDULER` | `true` | Runs the AI morning brief at the time set in Settings (`false` = only manual refresh) |
| `MONITOR_SCHEDULER` | `true` | Runs the nightly Loss Prevention scan and the one-minute kitchen delay check (`false` = only Run scan, and kitchen delays checked when the KDS or Alerts screen loads) |
| `WHATSAPP_ACCESS_TOKEN` | *(empty = off)* | WhatsApp Cloud API access token (customer ordering by WhatsApp) |
| `WHATSAPP_PHONE_NUMBER_ID` | *(empty = off)* | The WhatsApp business phone number ID from Meta |
| `WHATSAPP_VERIFY_TOKEN` | *(empty = off)* | Any secret text; the same text goes in Meta's webhook settings |
| `WHATSAPP_APP_SECRET` | *(empty = off)* | The Meta app's secret; used to check every webhook's signature |
| `WHATSAPP_API_VERSION` | `v21.0` | Graph API version used to send replies |

## Project layout
```
backend/
  app/
    main.py          FastAPI app, startup (create tables + seed)
    models.py        SQLAlchemy models
    schemas.py       Pydantic request/response models
    services.py      order totals, stock movements, weighted-average costing
    purchasing.py    purchase orders, goods received (GRN) and reorder suggestions
    shifts.py        cash shifts: open, pay-in/out, drop, close with count, review
    analyst.py       AI Business Analyst agent (OpenAI Agents SDK, read-only report tools)
    proposals.py     AI suggestions waiting for approval: reorder and price change, approve/reject, audit trail
    approval_agents.py  Inventory and Pricing agents (read-only tools + one tool that saves a suggestion)
    menu_engineering.py  menu engineering analysis (stars / steady sellers / puzzles / dogs) and its agent
    sandbox_client.py  calls the calculation sandbox for the analyst's run_calculation tool
    devices.py       device manager: online status, station routing, KDS pairing, ESC/POS printing (KOTs, receipts,
                     X/Z shift reports, test page)
    staff_rules.py   the "unusual for this person" rule shared by the morning brief and Loss Prevention
    loss_prevention.py  nightly Loss Prevention scan (deterministic detectors) + Loss Prevention Agent explanations
    ops_monitor.py   Operations Monitor: late kitchen tickets per station, peak-hour staffing
    customer_agent.py  Customer Ordering Agent (web chat / WhatsApp): tools, server pricing, input and output guardrails
    online_orders.py customer chats, rate limits, chat clean-up; whatsapp.py: WhatsApp Cloud API signature check and send
    routers/         auth, settings, menu, tables, customers, orders (+KDS),
                     inventory, purchase_orders, shifts, expenses, reports (+dashboard), analyst, proposals,
                     reservations, roles, audit_log, devices, printing (receipts and shift reports on the
                     network receipt printer), alerts (+KDS delays), online_orders,
                     public_order (customer chat, no login), whatsapp (webhook)
    seed.py          admin/settings + demo data
  tests/             pytest API tests
sandbox/             calculation sandbox for Ask AI: server.py (HTTP), runner.py (one locked job), tests/
frontend/
  src/app/(app)/     authenticated screens (POS, tables, kitchen, inventory, reports, …)
  src/app/order/     public customer ordering chat (no login)
  src/app/print/     printable receipt, KOT and shift report (80 mm thermal layout), A4 purchase order
  src/components/    app shell, modals, payment dialog, line editor
  src/lib/           API client, auth context, types, formatting
```

## Not included yet (next phases)
- Multi-branch; time-off requests, staff availability and kiosk (PIN) clocking
