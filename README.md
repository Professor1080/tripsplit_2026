# TripSplit — Collaborative Multi-Stop Trip Planner & Smart Expense Ledger

Built for **GDG IIT Patna × Hack2Skill (PromptWars)** — a real-time, multi-user collaborative group trip planner with multi-stop route management, late-joiner & early-leaver expense rules, deterministic penny-exact splitting, and minimum-transaction debt settlement.

---

## Core Features

1. **Multi-User Trip & Group Management**
   - Create trips with name, origin, destination, start/end dates, and base currency (`INR`, `USD`, `EUR`, `GBP`, `JPY`).
   - Invite members via a shareable link (`/trip/<CODE>`) or 6-character join code.
   - **Mid-Trip Join & Early Leave**: Records `joined_at` and `left_at` timestamps so members are only charged for expenses within their active window.
   - **Role-Based Controls**: `Trip Admin` (close/reopen trip, mark members left/active, override late-joiner expense exclusions) and `Member`.
   - **Real-Time Multi-User Sync**: Server-Sent Events (`GET /api/trips/{code}/events`) push live updates across all connected browsers, backed by SQLite `WAL` mode and `BEGIN IMMEDIATE` atomic transactions.

2. **Multi-Stop Route Planning**
   - Supports origin, destination, and unlimited intermediate stops.
   - **Insert Anywhere & Reorder**: Add a stop between any two existing stops (e.g., inserting Ajmer between Jaipur and Pushkar), edit arrival/departure/duration/notes, reorder, or remove stops.
   - **Per-Leg Travel Modes**: Choose `car`, `train`, `bus`, `flight`, `bike`, or `walking` between every consecutive pair of stops.

3. **Deterministic Expense Tracking & Splitting**
   - Categories: `stay`, `food`, `transport`, `activities`, `shopping`, `other`.
   - **Split Types**: Equal split among selected participants & Exact amounts per person (validated to match the expense total).
   - **Inherent / Fixed Upfront Costs**: Flag advance bookings (hotels, cabs, tickets) with explicit participant lists.
   - **Exact Cent/Paisa Rounding**: All monetary calculations run in integer cents/paise (`Decimal` -> `int`), distributing remainder cents deterministically so split totals always equal the expense total.

4. **End-of-Trip Analytics & Minimised Settlement**
   - Live running net balance per member at all times.
   - When the Admin closes the trip: displays total spend, per-person average, category breakdown donut chart, day-wise spending trend bar chart, paid vs. consumed comparison, and a **minimised settlement plan**.

---

## How Late-Joiner & Settlement Logic Works

### Late-Joiner & Early-Leaver Rule (`app/logic.py`)
- Every expense has an `expense_date` (`YYYY-MM-DD`).
- A member is eligible by default only if `joined_at[:10] <= expense_date <= left_at[:10]` (if `left_at` is set).
- If a member joined *after* an expense date or left *before* it, they are automatically excluded in both the UI and backend validation.
- A **Trip Admin** can explicitly override this exclusion (`allow_ineligible_override: true`) to include a late joiner in an advance booking.

### Deterministic Debt Simplification (`compute_balances_and_settlement`)
- Net balance per member: `net = total_paid_cents - total_consumed_cents` (automatically excluding a payer's own share from what they are owed).
- Circular debts (`A → B → C → A`) cancel out naturally in net balances.
- A greedy min-cash-flow matcher pairs the largest debtor with the largest creditor in integer cents/paise, producing the minimum number of settlement transfers.

---

## Extra Features Implemented

- **Pre-Filled Demo Trip (`RAJ2026`)**: Launches directly into the *"Rajasthan Trip"* scenario (Delhi → Jaipur → Ajmer → Pushkar → Udaipur with Aman, Riya, Karan, and late-joiner Neha).
- **Animated SVG Journey Map**: Plots stops with an animated dashed path and moving transit marker; clicking any stop pin surfaces local food & sightseeing suggestions.
- **Deterministic Travel Time & Distance Estimator**: Estimates leg distance (Haversine with road/rail detour factor) and duration based on the selected travel mode (`app/suggestions.py`).
- **One-Click Exports**: Copy WhatsApp-ready settlement text or download a full CSV ledger (`/api/trips/{code}/export`).

---

## Tech Stack

- **Backend**: Python 3.11, FastAPI, Uvicorn, Pydantic
- **Database**: SQLite with `WAL` journal mode & `BEGIN IMMEDIATE` transactions (zero external DB setup required)
- **Frontend**: Vanilla HTML5, CSS3 (Editorial Travel Ledger design system + SVG motion graphics), ES6+ JavaScript

---

## Local Setup & Running

```bash
# 1. Create virtual environment & install dependencies
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. (Optional) Configure environment variables
cp .env.example .env

# 3. Run the server
python3 -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open **http://localhost:8000** in your browser.

### Running Tests

```bash
python3 -m unittest discover -s tests -v
```

---

## Environment Variables

See `.env.example`:
- `TRIPSPLIT_DB_PATH` — Path to SQLite database file (defaults to `./tripsplit.db`).
- `PORT` — HTTP port for Uvicorn (defaults to `8000`).

---

## Deployment (Render / Railway)

Includes `Procfile` and `render.yaml` for one-click deployment:
- **Build Command**: `pip install -r requirements.txt`
- **Start Command**: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
