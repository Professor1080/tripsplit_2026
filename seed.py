from __future__ import annotations

import uuid
from app.database import db_readonly, db_transaction
from app.logic import compute_equal_splits


def ensure_demo_trip_seeded() -> str:
    """Seed the pre-filled 'Rajasthan Trip' demo if it does not exist yet."""
    with db_readonly() as conn:
        existing = conn.execute("SELECT id FROM trips WHERE code = ?", ("RAJ2026",)).fetchone()
        if existing:
            return existing["id"]

    trip_id = "trip_raj2026"
    aman_id = "mem_aman"
    riya_id = "mem_riya"
    karan_id = "mem_karan"
    neha_id = "mem_neha"

    with db_transaction() as conn:
        # Re-check inside transaction for safety
        existing = conn.execute("SELECT id FROM trips WHERE code = ?", ("RAJ2026",)).fetchone()
        if existing:
            return existing["id"]

        conn.execute(
            """
            INSERT INTO trips (id, code, name, origin, destination, start_date, end_date, currency, status, version, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                trip_id,
                "RAJ2026",
                "Rajasthan Trip",
                "Delhi",
                "Udaipur",
                "2026-12-01",
                "2026-12-06",
                "INR",
                "active",
                1,
                "2026-12-01T08:00:00",
            ),
        )

        members = [
            (aman_id, trip_id, "Aman", "admin", "active", "2026-12-01T08:00:00", None, "#D94E28"),
            (riya_id, trip_id, "Riya", "member", "active", "2026-12-01T08:15:00", None, "#1D4ED8"),
            (karan_id, trip_id, "Karan", "member", "active", "2026-12-01T08:30:00", None, "#0F766E"),
            (neha_id, trip_id, "Neha", "member", "active", "2026-12-04T10:00:00", None, "#9333EA"),
        ]
        conn.executemany(
            """
            INSERT INTO members (id, trip_id, name, role, status, joined_at, left_at, avatar_color)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            members,
        )

        stops = [
            (
                "stop_delhi",
                trip_id,
                "Delhi",
                0,
                "2026-12-01T06:00",
                "2026-12-01T06:30",
                "Departure Hub",
                "Morning Shatabdi Express from New Delhi Railway Station",
                "train",
            ),
            (
                "stop_jaipur",
                trip_id,
                "Jaipur",
                1,
                "2026-12-01T11:00",
                "2026-12-03T09:00",
                "2 days",
                "Amber Fort, Hawa Mahal & group dinner on Day 2",
                "car",
            ),
            (
                "stop_ajmer",
                trip_id,
                "Ajmer",
                2,
                "2026-12-03T11:30",
                "2026-12-03T15:30",
                "4 hours",
                "Added mid-trip! Quick stop at Ana Sagar Lake & Dargah",
                "car",
            ),
            (
                "stop_pushkar",
                trip_id,
                "Pushkar",
                3,
                "2026-12-03T16:15",
                "2026-12-05T08:30",
                "2 nights",
                "Neha joins on Day 4; scooter rental around the ghats",
                "bus",
            ),
            (
                "stop_udaipur",
                trip_id,
                "Udaipur",
                4,
                "2026-12-05T15:00",
                "2026-12-06T20:00",
                "2 days",
                "City Palace, Lake Pichola sunset & trip settlement",
                "car",
            ),
        ]
        conn.executemany(
            """
            INSERT INTO stops (id, trip_id, name, stop_order, arrival_dt, departure_dt, duration_label, notes, travel_mode_to_next)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            stops,
        )

        expenses = [
            (
                "exp_hotel",
                trip_id,
                "Jaipur Hotel Booking (Fixed)",
                900000,
                "stay",
                "2026-12-01",
                aman_id,
                "equal",
                1,
                aman_id,
                "2026-12-01T09:00:00",
                [aman_id, riya_id, karan_id],
            ),
            (
                "exp_dinner",
                trip_id,
                "Dinner in Jaipur",
                240000,
                "food",
                "2026-12-02",
                riya_id,
                "equal",
                0,
                riya_id,
                "2026-12-02T21:15:00",
                [aman_id, riya_id, karan_id],
            ),
            (
                "exp_scooter",
                trip_id,
                "Scooter Rental in Pushkar",
                120000,
                "transport",
                "2026-12-04",
                karan_id,
                "equal",
                0,
                karan_id,
                "2026-12-04T11:30:00",
                [aman_id, riya_id, karan_id, neha_id],
            ),
        ]

        for exp_id, t_id, title, amt_cents, cat, exp_date, payer, s_type, fixed, creator, created_at, participants in expenses:
            conn.execute(
                """
                INSERT INTO expenses (id, trip_id, title, amount_cents, category, expense_date, paid_by_member_id, split_type, is_fixed_upfront, created_by_member_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (exp_id, t_id, title, amt_cents, cat, exp_date, payer, s_type, fixed, creator, created_at),
            )
            splits = compute_equal_splits(amt_cents, participants)
            for mid, share_cents in splits.items():
                conn.execute(
                    """
                    INSERT INTO expense_splits (id, expense_id, member_id, amount_cents, admin_override)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (f"sp_{uuid.uuid4().hex[:12]}", exp_id, mid, share_cents, 0),
                )

    return trip_id
