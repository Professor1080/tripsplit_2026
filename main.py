from __future__ import annotations

import asyncio
import csv
import io
import json
import random
import string
import uuid

from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Set

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.database import db_readonly, db_transaction, init_db
from app.logic import (
    VALID_CATEGORIES,
    VALID_SPLIT_TYPES,
    VALID_TRAVEL_MODES,
    compute_balances_and_settlement,
    compute_equal_splits,
    from_cents,
    is_member_eligible,
    to_cents,
    validate_exact_splits,
)
from app.seed import ensure_demo_trip_seeded
from app.suggestions import estimate_leg_travel, get_city_info


STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
AVATAR_PALETTE = ["#D94E28", "#1D4ED8", "#0F766E", "#9333EA", "#B45309", "#BE123C", "#0369A1"]


class TripEventHub:
    """In-memory pub/sub for real-time SSE updates per trip code."""

    def __init__(self) -> None:
        self._subscribers: Dict[str, Set[asyncio.Queue]] = {}

    def subscribe(self, code: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=32)
        self._subscribers.setdefault(code.upper(), set()).add(q)
        return q

    def unsubscribe(self, code: str, q: asyncio.Queue) -> None:
        subs = self._subscribers.get(code.upper())
        if subs and q in subs:
            subs.remove(q)

    def publish(self, code: str, event_type: str, version: int) -> None:
        subs = self._subscribers.get(code.upper())
        if not subs:
            return
        payload = json.dumps({"type": event_type, "version": version})
        for q in list(subs):
            try:
                if q.full():
                    q.get_nowait()
                q.put_nowait(payload)
            except Exception:
                pass


event_hub = TripEventHub()


app = FastAPI(title="TripSplit API", version="1.0.0")


@app.on_event("startup")
def on_startup():
    init_db()
    ensure_demo_trip_seeded()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# -------------------- Pydantic Schemas --------------------


class CreateTripRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    origin: str = Field(..., min_length=1, max_length=80)
    destination: str = Field(..., min_length=1, max_length=80)
    start_date: str = Field(..., min_length=10, max_length=32)
    end_date: str = Field(..., min_length=10, max_length=32)
    currency: str = Field(default="INR", min_length=3, max_length=5)
    admin_name: str = Field(..., min_length=1, max_length=60)


class UpdateTripRequest(BaseModel):
    actor_member_id: str
    status: Optional[str] = None  # 'active' | 'closed'
    name: Optional[str] = None
    currency: Optional[str] = None
    expected_version: Optional[int] = None


class JoinTripRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    joined_at: Optional[str] = None


class UpdateMemberRequest(BaseModel):
    actor_member_id: str
    status: Optional[str] = None  # 'active' | 'left'
    left_at: Optional[str] = None
    role: Optional[str] = None  # 'admin' | 'member'


class CreateStopRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    insert_index: Optional[int] = None
    arrival_dt: Optional[str] = ""
    departure_dt: Optional[str] = ""
    duration_label: Optional[str] = ""
    notes: Optional[str] = ""
    travel_mode_to_next: str = Field(default="car")


class UpdateStopRequest(BaseModel):
    name: Optional[str] = None
    arrival_dt: Optional[str] = None
    departure_dt: Optional[str] = None
    duration_label: Optional[str] = None
    notes: Optional[str] = None
    travel_mode_to_next: Optional[str] = None


class ReorderStopsRequest(BaseModel):
    stop_ids: List[str]


class CreateExpenseRequest(BaseModel):
    actor_member_id: str
    title: str = Field(..., min_length=1, max_length=140)
    amount: float = Field(..., gt=0)
    category: str = Field(default="other")
    expense_date: str = Field(..., min_length=10, max_length=32)
    paid_by_member_id: str
    split_type: str = Field(default="equal")
    participant_ids: List[str] = Field(default_factory=list)
    exact_amounts: Optional[Dict[str, float]] = None
    is_fixed_upfront: bool = False
    allow_ineligible_override: bool = False


# -------------------- Helpers --------------------


def _generate_join_code(conn) -> str:
    chars = string.ascii_uppercase + string.digits
    for _ in range(15):
        code = "".join(random.choices(chars, k=6))
        exists = conn.execute("SELECT 1 FROM trips WHERE code = ?", (code,)).fetchone()
        if not exists:
            return code
    return uuid.uuid4().hex[:6].upper()


def _bump_trip_version(conn, trip_id: str) -> int:
    conn.execute("UPDATE trips SET version = version + 1 WHERE id = ?", (trip_id,))
    row = conn.execute("SELECT version FROM trips WHERE id = ?", (trip_id,)).fetchone()
    return int(row["version"])


def _get_trip_or_404(conn, code: str) -> dict:
    row = conn.execute("SELECT * FROM trips WHERE UPPER(code) = UPPER(?)", (code.strip(),)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Trip with code '{code}' not found.")
    return dict(row)


def _require_admin(conn, trip_id: str, actor_member_id: str) -> dict:
    actor = conn.execute(
        "SELECT * FROM members WHERE id = ? AND trip_id = ?",
        (actor_member_id, trip_id),
    ).fetchone()
    if not actor:
        raise HTTPException(status_code=403, detail="Member does not belong to this trip.")
    if actor["role"] != "admin":
        raise HTTPException(status_code=403, detail="Only a Trip Admin can perform this action.")
    return dict(actor)


def _build_trip_payload(conn, trip_row: dict) -> dict:
    trip_id = trip_row["id"]
    members = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM members WHERE trip_id = ? ORDER BY joined_at ASC, name ASC",
            (trip_id,),
        ).fetchall()
    ]

    raw_stops = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM stops WHERE trip_id = ? ORDER BY stop_order ASC",
            (trip_id,),
        ).fetchall()
    ]

    stops = []
    for idx, s in enumerate(raw_stops):
        city_info = get_city_info(s["name"])
        leg_estimate = None
        if idx < len(raw_stops) - 1:
            next_stop = raw_stops[idx + 1]
            leg_estimate = estimate_leg_travel(s["name"], next_stop["name"], s["travel_mode_to_next"])
        s["suggestions"] = {
            "places": city_info["places"],
            "food": city_info["food"],
            "lat": city_info["lat"],
            "lon": city_info["lon"],
        }
        s["leg_to_next"] = leg_estimate
        stops.append(s)

    raw_expenses = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM expenses WHERE trip_id = ? ORDER BY expense_date DESC, created_at DESC",
            (trip_id,),
        ).fetchall()
    ]

    splits_by_exp: Dict[str, List[dict]] = {}
    if raw_expenses:
        exp_ids = [e["id"] for e in raw_expenses]
        placeholders = ",".join("?" for _ in exp_ids)
        split_rows = conn.execute(
            f"SELECT * FROM expense_splits WHERE expense_id IN ({placeholders})",
            exp_ids,
        ).fetchall()
        for sr in split_rows:
            sd = dict(sr)
            sd["amount"] = from_cents(sd["amount_cents"])
            splits_by_exp.setdefault(sd["expense_id"], []).append(sd)

    expenses = []
    for e in raw_expenses:
        e["amount"] = from_cents(e["amount_cents"])
        e["is_fixed_upfront"] = bool(e["is_fixed_upfront"])
        e["splits"] = splits_by_exp.get(e["id"], [])
        expenses.append(e)

    analytics = compute_balances_and_settlement(members, expenses)

    return {
        "trip": trip_row,
        "members": members,
        "stops": stops,
        "expenses": expenses,
        "analytics": analytics,
    }


# -------------------- API Routes --------------------


@app.get("/api/health")
def health_check():
    return {"status": "ok", "service": "TripSplit"}


@app.get("/api/trips")
def list_trips():
    with db_readonly() as conn:
        rows = conn.execute(
            """
            SELECT t.*,
                   (SELECT COUNT(*) FROM members m WHERE m.trip_id = t.id) AS member_count,
                   (SELECT COUNT(*) FROM stops s WHERE s.trip_id = t.id) AS stop_count,
                   (SELECT COALESCE(SUM(e.amount_cents), 0) FROM expenses e WHERE e.trip_id = t.id) AS total_spend_cents
            FROM trips t
            ORDER BY CASE WHEN t.code = 'RAJ2026' THEN 0 ELSE 1 END, t.created_at DESC
            LIMIT 25
            """
        ).fetchall()
        trips = []
        for r in rows:
            d = dict(r)
            d["total_spend"] = from_cents(d["total_spend_cents"])
            trips.append(d)
        return {"trips": trips}


@app.post("/api/trips", status_code=201)
def create_trip(req: CreateTripRequest):
    if req.end_date < req.start_date:
        raise HTTPException(status_code=400, detail="End date cannot be earlier than start date.")

    trip_id = f"trip_{uuid.uuid4().hex[:10]}"
    admin_id = f"mem_{uuid.uuid4().hex[:10]}"
    now_iso = datetime.now().isoformat(timespec="seconds")

    with db_transaction() as conn:
        code = _generate_join_code(conn)
        conn.execute(
            """
            INSERT INTO trips (id, code, name, origin, destination, start_date, end_date, currency, status, version, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', 1, ?)
            """,
            (
                trip_id,
                code,
                req.name.strip(),
                req.origin.strip(),
                req.destination.strip(),
                req.start_date.strip()[:10],
                req.end_date.strip()[:10],
                req.currency.strip().upper(),
                now_iso,
            ),
        )

        # Admin joins at trip start_date so they are eligible for all trip expenses by default
        admin_joined_at = f"{req.start_date.strip()[:10]}T08:00:00"
        conn.execute(
            """
            INSERT INTO members (id, trip_id, name, role, status, joined_at, left_at, avatar_color)
            VALUES (?, ?, ?, 'admin', 'active', ?, NULL, ?)
            """,
            (admin_id, trip_id, req.admin_name.strip(), admin_joined_at, AVATAR_PALETTE[0]),
        )

        stop_origin_id = f"stop_{uuid.uuid4().hex[:10]}"
        stop_dest_id = f"stop_{uuid.uuid4().hex[:10]}"
        conn.executemany(
            """
            INSERT INTO stops (id, trip_id, name, stop_order, arrival_dt, departure_dt, duration_label, notes, travel_mode_to_next)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (stop_origin_id, trip_id, req.origin.strip(), 0, f"{req.start_date.strip()[:10]}T09:00", f"{req.start_date.strip()[:10]}T10:00", "Origin", "", "car"),
                (stop_dest_id, trip_id, req.destination.strip(), 1, f"{req.end_date.strip()[:10]}T17:00", f"{req.end_date.strip()[:10]}T19:00", "Destination", "", "car"),
            ],
        )

        trip_row = _get_trip_or_404(conn, code)
        payload = _build_trip_payload(conn, trip_row)
        payload["created_member_id"] = admin_id
        return payload


@app.get("/api/trips/{code}")
def get_trip(code: str):
    with db_readonly() as conn:
        trip_row = _get_trip_or_404(conn, code)
        return _build_trip_payload(conn, trip_row)


@app.patch("/api/trips/{code}")
def update_trip(code: str, req: UpdateTripRequest):
    with db_transaction() as conn:
        trip = _get_trip_or_404(conn, code)
        _require_admin(conn, trip["id"], req.actor_member_id)

        if req.expected_version is not None and req.expected_version != trip["version"]:
            raise HTTPException(
                status_code=409,
                detail="Trip was updated by another member. Refreshed latest state.",
            )

        new_status = trip["status"]
        if req.status is not None:
            if req.status not in ("active", "closed"):
                raise HTTPException(status_code=400, detail="Invalid trip status.")
            new_status = req.status

        new_name = req.name.strip() if req.name else trip["name"]
        new_currency = req.currency.strip().upper() if req.currency else trip["currency"]

        conn.execute(
            "UPDATE trips SET status = ?, name = ?, currency = ? WHERE id = ?",
            (new_status, new_name, new_currency, trip["id"]),
        )
        new_version = _bump_trip_version(conn, trip["id"])
        updated = _get_trip_or_404(conn, code)
        payload = _build_trip_payload(conn, updated)

    event_hub.publish(code, "trip_updated", new_version)
    return payload


@app.post("/api/trips/{code}/join")
def join_trip(code: str, req: JoinTripRequest):
    clean_name = req.name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="Name is required.")

    with db_transaction() as conn:
        trip = _get_trip_or_404(conn, code)
        existing = conn.execute(
            "SELECT * FROM members WHERE trip_id = ? AND LOWER(name) = LOWER(?)",
            (trip["id"], clean_name),
        ).fetchone()

        if existing:
            payload = _build_trip_payload(conn, trip)
            payload["joined_member_id"] = existing["id"]
            payload["already_member"] = True
            return payload

        member_count = conn.execute(
            "SELECT COUNT(*) AS c FROM members WHERE trip_id = ?",
            (trip["id"],),
        ).fetchone()["c"]

        join_dt = req.joined_at.strip() if req.joined_at else datetime.now().isoformat(timespec="seconds")
        member_id = f"mem_{uuid.uuid4().hex[:10]}"
        color = AVATAR_PALETTE[member_count % len(AVATAR_PALETTE)]

        conn.execute(
            """
            INSERT INTO members (id, trip_id, name, role, status, joined_at, left_at, avatar_color)
            VALUES (?, ?, ?, 'member', 'active', ?, NULL, ?)
            """,
            (member_id, trip["id"], clean_name, join_dt, color),
        )
        new_version = _bump_trip_version(conn, trip["id"])
        updated = _get_trip_or_404(conn, code)
        payload = _build_trip_payload(conn, updated)
        payload["joined_member_id"] = member_id
        payload["already_member"] = False

    event_hub.publish(code, "member_joined", new_version)
    return payload


@app.patch("/api/trips/{code}/members/{member_id}")
def update_member(code: str, member_id: str, req: UpdateMemberRequest):
    with db_transaction() as conn:
        trip = _get_trip_or_404(conn, code)
        _require_admin(conn, trip["id"], req.actor_member_id)

        target = conn.execute(
            "SELECT * FROM members WHERE id = ? AND trip_id = ?",
            (member_id, trip["id"]),
        ).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="Member not found.")

        new_status = target["status"]
        new_left_at = target["left_at"]
        new_role = target["role"]

        if req.status is not None:
            if req.status not in ("active", "left"):
                raise HTTPException(status_code=400, detail="Status must be 'active' or 'left'.")
            new_status = req.status
            if new_status == "left":
                new_left_at = req.left_at.strip() if req.left_at else datetime.now().isoformat(timespec="seconds")
            else:
                new_left_at = None

        if req.role is not None:
            if req.role not in ("admin", "member"):
                raise HTTPException(status_code=400, detail="Role must be 'admin' or 'member'.")
            if target["id"] == req.actor_member_id and req.role != "admin":
                admin_count = conn.execute(
                    "SELECT COUNT(*) AS c FROM members WHERE trip_id = ? AND role = 'admin'",
                    (trip["id"],),
                ).fetchone()["c"]
                if admin_count <= 1:
                    raise HTTPException(status_code=400, detail="Cannot demote the only Trip Admin.")
            new_role = req.role

        conn.execute(
            "UPDATE members SET status = ?, left_at = ?, role = ? WHERE id = ?",
            (new_status, new_left_at, new_role, member_id),
        )
        new_version = _bump_trip_version(conn, trip["id"])
        updated = _get_trip_or_404(conn, code)
        payload = _build_trip_payload(conn, updated)

    event_hub.publish(code, "member_updated", new_version)
    return payload


@app.post("/api/trips/{code}/stops", status_code=201)
def add_stop(code: str, req: CreateStopRequest):
    if req.travel_mode_to_next not in VALID_TRAVEL_MODES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid travel mode. Allowed: {', '.join(VALID_TRAVEL_MODES)}",
        )

    with db_transaction() as conn:
        trip = _get_trip_or_404(conn, code)
        if trip["status"] == "closed":
            raise HTTPException(status_code=400, detail="Reopen the trip to modify route stops.")

        existing = [
            dict(r)
            for r in conn.execute(
                "SELECT id, stop_order FROM stops WHERE trip_id = ? ORDER BY stop_order ASC",
                (trip["id"],),
            ).fetchall()
        ]

        insert_idx = req.insert_index if req.insert_index is not None else len(existing)
        insert_idx = max(0, min(insert_idx, len(existing)))

        # Shift stops at or after insert_idx
        for idx in range(len(existing) - 1, insert_idx - 1, -1):
            conn.execute(
                "UPDATE stops SET stop_order = ? WHERE id = ?",
                (idx + 1, existing[idx]["id"]),
            )

        stop_id = f"stop_{uuid.uuid4().hex[:10]}"
        conn.execute(
            """
            INSERT INTO stops (id, trip_id, name, stop_order, arrival_dt, departure_dt, duration_label, notes, travel_mode_to_next)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                stop_id,
                trip["id"],
                req.name.strip(),
                insert_idx,
                req.arrival_dt or "",
                req.departure_dt or "",
                req.duration_label or "",
                req.notes or "",
                req.travel_mode_to_next,
            ),
        )

        # Keep trip origin/destination synced with first and last stops
        all_stops = conn.execute(
            "SELECT name FROM stops WHERE trip_id = ? ORDER BY stop_order ASC",
            (trip["id"],),
        ).fetchall()
        if len(all_stops) >= 2:
            conn.execute(
                "UPDATE trips SET origin = ?, destination = ? WHERE id = ?",
                (all_stops[0]["name"], all_stops[-1]["name"], trip["id"]),
            )

        new_version = _bump_trip_version(conn, trip["id"])
        updated = _get_trip_or_404(conn, code)
        payload = _build_trip_payload(conn, updated)
        payload["created_stop_id"] = stop_id

    event_hub.publish(code, "stops_updated", new_version)
    return payload


@app.patch("/api/trips/{code}/stops/{stop_id}")
def update_stop(code: str, stop_id: str, req: UpdateStopRequest):
    if req.travel_mode_to_next is not None and req.travel_mode_to_next not in VALID_TRAVEL_MODES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid travel mode. Allowed: {', '.join(VALID_TRAVEL_MODES)}",
        )

    with db_transaction() as conn:
        trip = _get_trip_or_404(conn, code)
        stop = conn.execute(
            "SELECT * FROM stops WHERE id = ? AND trip_id = ?",
            (stop_id, trip["id"]),
        ).fetchone()
        if not stop:
            raise HTTPException(status_code=404, detail="Stop not found.")

        conn.execute(
            """
            UPDATE stops
            SET name = ?, arrival_dt = ?, departure_dt = ?, duration_label = ?, notes = ?, travel_mode_to_next = ?
            WHERE id = ?
            """,
            (
                req.name.strip() if req.name is not None else stop["name"],
                req.arrival_dt if req.arrival_dt is not None else stop["arrival_dt"],
                req.departure_dt if req.departure_dt is not None else stop["departure_dt"],
                req.duration_label if req.duration_label is not None else stop["duration_label"],
                req.notes if req.notes is not None else stop["notes"],
                req.travel_mode_to_next if req.travel_mode_to_next is not None else stop["travel_mode_to_next"],
                stop_id,
            ),
        )

        all_stops = conn.execute(
            "SELECT name FROM stops WHERE trip_id = ? ORDER BY stop_order ASC",
            (trip["id"],),
        ).fetchall()
        if len(all_stops) >= 2:
            conn.execute(
                "UPDATE trips SET origin = ?, destination = ? WHERE id = ?",
                (all_stops[0]["name"], all_stops[-1]["name"], trip["id"]),
            )

        new_version = _bump_trip_version(conn, trip["id"])
        updated = _get_trip_or_404(conn, code)
        payload = _build_trip_payload(conn, updated)

    event_hub.publish(code, "stops_updated", new_version)
    return payload


@app.put("/api/trips/{code}/stops/reorder")
def reorder_stops(code: str, req: ReorderStopsRequest):
    with db_transaction() as conn:
        trip = _get_trip_or_404(conn, code)
        if trip["status"] == "closed":
            raise HTTPException(status_code=400, detail="Reopen the trip to reorder stops.")

        existing = [
            r["id"]
            for r in conn.execute(
                "SELECT id FROM stops WHERE trip_id = ? ORDER BY stop_order ASC",
                (trip["id"],),
            ).fetchall()
        ]
        if set(req.stop_ids) != set(existing) or len(req.stop_ids) != len(existing):
            raise HTTPException(status_code=400, detail="Stop list does not match current trip stops.")

        for idx, sid in enumerate(req.stop_ids):
            conn.execute("UPDATE stops SET stop_order = ? WHERE id = ?", (idx, sid))

        all_stops = conn.execute(
            "SELECT name FROM stops WHERE trip_id = ? ORDER BY stop_order ASC",
            (trip["id"],),
        ).fetchall()
        if len(all_stops) >= 2:
            conn.execute(
                "UPDATE trips SET origin = ?, destination = ? WHERE id = ?",
                (all_stops[0]["name"], all_stops[-1]["name"], trip["id"]),
            )

        new_version = _bump_trip_version(conn, trip["id"])
        updated = _get_trip_or_404(conn, code)
        payload = _build_trip_payload(conn, updated)

    event_hub.publish(code, "stops_updated", new_version)
    return payload


@app.delete("/api/trips/{code}/stops/{stop_id}")
def delete_stop(code: str, stop_id: str):
    with db_transaction() as conn:
        trip = _get_trip_or_404(conn, code)
        if trip["status"] == "closed":
            raise HTTPException(status_code=400, detail="Reopen the trip to remove stops.")

        stops = conn.execute(
            "SELECT id FROM stops WHERE trip_id = ? ORDER BY stop_order ASC",
            (trip["id"],),
        ).fetchall()
        if len(stops) <= 2:
            raise HTTPException(status_code=400, detail="A trip route must have at least an origin and destination.")

        target = conn.execute(
            "SELECT id FROM stops WHERE id = ? AND trip_id = ?",
            (stop_id, trip["id"]),
        ).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="Stop not found.")

        conn.execute("DELETE FROM stops WHERE id = ?", (stop_id,))

        remaining = conn.execute(
            "SELECT id, name FROM stops WHERE trip_id = ? ORDER BY stop_order ASC",
            (trip["id"],),
        ).fetchall()
        for idx, row in enumerate(remaining):
            conn.execute("UPDATE stops SET stop_order = ? WHERE id = ?", (idx, row["id"]))

        if len(remaining) >= 2:
            conn.execute(
                "UPDATE trips SET origin = ?, destination = ? WHERE id = ?",
                (remaining[0]["name"], remaining[-1]["name"], trip["id"]),
            )

        new_version = _bump_trip_version(conn, trip["id"])
        updated = _get_trip_or_404(conn, code)
        payload = _build_trip_payload(conn, updated)

    event_hub.publish(code, "stops_updated", new_version)
    return payload


@app.post("/api/trips/{code}/expenses", status_code=201)
def add_expense(code: str, req: CreateExpenseRequest):
    if req.category not in VALID_CATEGORIES:
        raise HTTPException(status_code=400, detail=f"Invalid category. Allowed: {', '.join(VALID_CATEGORIES)}")
    if req.split_type not in VALID_SPLIT_TYPES:
        raise HTTPException(status_code=400, detail=f"Invalid split_type. Allowed: {', '.join(VALID_SPLIT_TYPES)}")

    try:
        total_cents = to_cents(req.amount)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if total_cents <= 0:
        raise HTTPException(status_code=400, detail="Expense amount must be greater than zero.")

    with db_transaction() as conn:
        trip = _get_trip_or_404(conn, code)
        if trip["status"] == "closed":
            raise HTTPException(status_code=400, detail="Trip is closed. Reopen it to add expenses.")

        members_rows = conn.execute(
            "SELECT * FROM members WHERE trip_id = ?",
            (trip["id"],),
        ).fetchall()
        members_by_id = {r["id"]: dict(r) for r in members_rows}

        if req.actor_member_id not in members_by_id:
            raise HTTPException(status_code=403, detail="Actor is not a member of this trip.")
        if req.paid_by_member_id not in members_by_id:
            raise HTTPException(status_code=400, detail="Selected payer is not a member of this trip.")

        actor = members_by_id[req.actor_member_id]
        is_admin = actor["role"] == "admin"

        if req.split_type == "equal":
            target_ids = list(dict.fromkeys(req.participant_ids))
            if not target_ids:
                # Default to all eligible members on expense_date
                target_ids = [
                    mid
                    for mid, m in members_by_id.items()
                    if is_member_eligible(m["joined_at"], m.get("left_at"), req.expense_date)[0]
                ]
            if not target_ids:
                raise HTTPException(status_code=400, detail="No eligible members selected for this split.")

            for mid in target_ids:
                if mid not in members_by_id:
                    raise HTTPException(status_code=400, detail=f"Unknown participant id: {mid}")
                eligible, reason = is_member_eligible(
                    members_by_id[mid]["joined_at"],
                    members_by_id[mid].get("left_at"),
                    req.expense_date,
                )
                if not eligible and not (is_admin and req.allow_ineligible_override):
                    raise HTTPException(
                        status_code=400,
                        detail=f"{members_by_id[mid]['name']} is excluded by date rule ({reason}). Only Trip Admin can override.",
                    )

            try:
                splits_map = compute_equal_splits(total_cents, target_ids)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))

        else:  # exact split
            if not req.exact_amounts:
                raise HTTPException(status_code=400, detail="exact_amounts is required for exact split.")
            exact_cents_map: Dict[str, int] = {}
            for mid, amt in req.exact_amounts.items():
                if mid not in members_by_id:
                    raise HTTPException(status_code=400, detail=f"Unknown participant id: {mid}")
                try:
                    c = to_cents(amt)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc))
                if c > 0:
                    eligible, reason = is_member_eligible(
                        members_by_id[mid]["joined_at"],
                        members_by_id[mid].get("left_at"),
                        req.expense_date,
                    )
                    if not eligible and not (is_admin and req.allow_ineligible_override):
                        raise HTTPException(
                            status_code=400,
                            detail=f"{members_by_id[mid]['name']} is excluded by date rule ({reason}). Only Trip Admin can override.",
                        )
                exact_cents_map[mid] = c

            try:
                splits_map = validate_exact_splits(total_cents, exact_cents_map)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))

        exp_id = f"exp_{uuid.uuid4().hex[:10]}"
        now_iso = datetime.now().isoformat(timespec="seconds")
        conn.execute(
            """
            INSERT INTO expenses (id, trip_id, title, amount_cents, category, expense_date, paid_by_member_id, split_type, is_fixed_upfront, created_by_member_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                exp_id,
                trip["id"],
                req.title.strip(),
                total_cents,
                req.category,
                req.expense_date.strip()[:10],
                req.paid_by_member_id,
                req.split_type,
                1 if req.is_fixed_upfront else 0,
                req.actor_member_id,
                now_iso,
            ),
        )

        for mid, share_cents in splits_map.items():
            eligible, _ = is_member_eligible(
                members_by_id[mid]["joined_at"],
                members_by_id[mid].get("left_at"),
                req.expense_date,
            )
            conn.execute(
                """
                INSERT INTO expense_splits (id, expense_id, member_id, amount_cents, admin_override)
                VALUES (?, ?, ?, ?, ?)
                """,
                (f"sp_{uuid.uuid4().hex[:12]}", exp_id, mid, share_cents, 0 if eligible else 1),
            )

        new_version = _bump_trip_version(conn, trip["id"])
        updated = _get_trip_or_404(conn, code)
        payload = _build_trip_payload(conn, updated)
        payload["created_expense_id"] = exp_id

    event_hub.publish(code, "expense_added", new_version)
    return payload


@app.delete("/api/trips/{code}/expenses/{expense_id}")
def delete_expense(code: str, expense_id: str, actor_member_id: str = Query(...)):
    with db_transaction() as conn:
        trip = _get_trip_or_404(conn, code)
        if trip["status"] == "closed":
            raise HTTPException(status_code=400, detail="Reopen the trip to delete expenses.")

        actor = conn.execute(
            "SELECT * FROM members WHERE id = ? AND trip_id = ?",
            (actor_member_id, trip["id"]),
        ).fetchone()
        if not actor:
            raise HTTPException(status_code=403, detail="Unauthorized member.")

        exp = conn.execute(
            "SELECT * FROM expenses WHERE id = ? AND trip_id = ?",
            (expense_id, trip["id"]),
        ).fetchone()
        if not exp:
            raise HTTPException(status_code=404, detail="Expense not found.")

        if actor["role"] != "admin" and exp["created_by_member_id"] != actor_member_id:
            raise HTTPException(status_code=403, detail="Only Admin or the creator can delete this expense.")

        conn.execute("DELETE FROM expenses WHERE id = ?", (expense_id,))
        new_version = _bump_trip_version(conn, trip["id"])
        updated = _get_trip_or_404(conn, code)
        payload = _build_trip_payload(conn, updated)

    event_hub.publish(code, "expense_deleted", new_version)
    return payload


@app.get("/api/trips/{code}/export")
def export_trip_csv(code: str):
    with db_readonly() as conn:
        trip = _get_trip_or_404(conn, code)
        data = _build_trip_payload(conn, trip)

    members_by_id = {m["id"]: m["name"] for m in data["members"]}
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["TripSplit Report", data["trip"]["name"], f"Code: {data['trip']['code']}", f"Currency: {data['trip']['currency']}"])
    writer.writerow([])
    writer.writerow(["Date", "Title", "Category", "Paid By", "Amount", "Split Type", "Fixed Upfront", "Split Breakdown"])

    for e in data["expenses"]:
        split_desc = "; ".join(f"{members_by_id.get(s['member_id'], s['member_id'])}: {s['amount']:.2f}" for s in e["splits"])
        writer.writerow([
            e["expense_date"],
            e["title"],
            e["category"],
            members_by_id.get(e["paid_by_member_id"], ""),
            f"{e['amount']:.2f}",
            e["split_type"],
            "Yes" if e["is_fixed_upfront"] else "No",
            split_desc,
        ])

    writer.writerow([])
    writer.writerow(["Settlement Plan", "From", "To", "Amount"])
    for s in data["analytics"]["settlements"]:
        writer.writerow([
            "Transfer",
            members_by_id.get(s["from_member_id"], ""),
            members_by_id.get(s["to_member_id"], ""),
            f"{s['amount']:.2f}",
        ])

    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="tripsplit_{code.lower()}.csv"'},
    )


@app.get("/api/trips/{code}/events")
async def stream_trip_events(code: str, request: Request):
    queue = event_hub.subscribe(code)

    async def event_generator():
        try:
            yield f"data: {json.dumps({'type': 'connected'})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=20.0)
                    yield f"data: {msg}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            event_hub.unsubscribe(code, queue)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


# -------------------- Static & SPA Routes --------------------

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def serve_home():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/trip/{code}")
def serve_trip_spa(code: str):
    return FileResponse(STATIC_DIR / "index.html")
