"""All database queries for the group travel planner (Supabase Postgres)."""

import uuid
from datetime import date, datetime

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

import supabase_db
from sqlschema import PersonPreference, TripState


def _connect():
    """Open a pooled Supabase connection that returns dict rows."""
    return supabase_db.connect(row_factory=dict_row)


def _as_date(value):
    """Accept a date object or an ISO string coming back from the LLM."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return date.fromisoformat(value.strip()[:10])
        except ValueError:
            return None
    return None


def ensure_trip(trip_id: str, title: str = "Group trip") -> None:
    """Create a group + trip for this id if it does not exist yet."""
    with _connect() as conn:
        exists = conn.execute(
            "SELECT 1 FROM trips WHERE id = %s::uuid", (trip_id,)
        ).fetchone()
        if exists:
            return

        group_id = str(uuid.uuid4())
        invite_code = f"TRIP{uuid.uuid4().hex[:8].upper()}"
        conn.execute(
            "INSERT INTO groups (id, name, invite_code) VALUES (%s::uuid, %s, %s)",
            (group_id, title, invite_code),
        )
        conn.execute(
            """INSERT INTO trips (id, group_id, title)
               VALUES (%s::uuid, %s::uuid, %s)""",
            (trip_id, group_id, title),
        )


def member_count(trip_id: str) -> int:
    """How many people have already submitted preferences for this trip."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT count(*) AS n FROM trip_preferences WHERE trip_id = %s::uuid",
            (trip_id,),
        ).fetchone()
    return row["n"]


def add_member(trip_id: str, pref: PersonPreference) -> str:
    """Insert the user, their group membership and their trip preferences."""
    with _connect() as conn:
        conn.execute(
            """INSERT INTO users (id, name, email, password_hash)
               VALUES (%s::uuid, %s, %s, %s)""",
            (
                pref.user_id,
                pref.name,
                f"demo-{pref.user_id[:8]}@example.local",
                "demo",
            ),
        )
        conn.execute(
            """INSERT INTO group_members (group_id, user_id)
               SELECT group_id, %s::uuid FROM trips WHERE id = %s::uuid
               ON CONFLICT (group_id, user_id) DO NOTHING""",
            (pref.user_id, trip_id),
        )
        conn.execute(
            """INSERT INTO trip_preferences
                   (trip_id, user_id, budget_max, starting_point,
                    preferred_destination, available_from, available_to, conditions)
               VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, %s, %s)""",
            (
                trip_id,
                pref.user_id,
                pref.budget_max,
                pref.starting_point,
                pref.preferred_destination,
                pref.available_from,
                pref.available_to,
                pref.conditions,
            ),
        )
    return pref.user_id


def load_preferences(state: TripState) -> dict:
    with _connect() as conn:
        rows = conn.execute(
            """SELECT u.id::text AS user_id, u.name,
                      p.budget_max,
                      COALESCE(p.starting_point, '') AS starting_point,
                      p.preferred_destination, p.available_from,
                      p.available_to, COALESCE(p.conditions, '') AS conditions
               FROM trip_preferences p
               JOIN users u ON u.id = p.user_id
               WHERE p.trip_id = %s::uuid
               ORDER BY u.name""",
            (state["trip_id"],),
        ).fetchall()

    return {"preferences": [PersonPreference(**row).model_dump() for row in rows]}


def load_negotiations(state: TripState) -> dict:
    """Read the compromise history so the LLM does not repeat past asks."""
    with _connect() as conn:
        rows = conn.execute(
            """SELECT target_user_id::text AS user_id, round, issue,
                      suggested_change, status
               FROM negotiations
               WHERE trip_id = %s::uuid
               ORDER BY round, created_at""",
            (state["trip_id"],),
        ).fetchall()

    return {"negotiations": rows}


def save_negotiation(state: TripState, conflict: dict, accepted: bool) -> None:
    """Store the answer in negotiations; apply accepted changes to the real fields."""
    current_round = state.get("round", 0) + 1
    status = "accepted" if accepted else "declined"

    with _connect() as conn:
        conn.execute(
            """INSERT INTO negotiations
                   (trip_id, target_user_id, round, issue,
                    suggested_change, status, responded_at)
               VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, now())""",
            (
                state["trip_id"],
                conflict["user_id"],
                current_round,
                conflict["issue"],
                conflict["suggested_change"],
                status,
            ),
        )

        # conditions is the user's own text, so it is never touched here.
        if not accepted:
            return

        if conflict.get("new_budget_max") is not None:
            conn.execute(
                """UPDATE trip_preferences
                   SET budget_max = %s, updated_at = now()
                   WHERE trip_id = %s::uuid AND user_id = %s::uuid""",
                (
                    conflict["new_budget_max"],
                    state["trip_id"],
                    conflict["user_id"],
                ),
            )

        if conflict.get("new_destination"):
            conn.execute(
                """UPDATE trip_preferences
                   SET preferred_destination = %s, updated_at = now()
                   WHERE trip_id = %s::uuid AND user_id = %s::uuid""",
                (
                    conflict["new_destination"],
                    state["trip_id"],
                    conflict["user_id"],
                ),
            )


def get_checkpointer():
    """Return a Postgres-backed LangGraph checkpointer and create its tables.

    Uses the session/direct connection (port 5432) because the checkpointer
    needs prepared statements and a long-lived connection. Paused graph runs
    are stored in Postgres, so they survive server restarts and multiple workers.
    """
    from langgraph.checkpoint.postgres import PostgresSaver

    conn = supabase_db.connect(
        direct=True,
        autocommit=True,
        prepare_threshold=0,
        row_factory=dict_row,
    )
    checkpointer = PostgresSaver(conn)
    checkpointer.setup()
    return checkpointer


def save_itinerary(state: TripState) -> dict:
    """Write the group itinerary and the per-person plans to Postgres."""
    itinerary = state["itinerary"]

    with _connect() as conn:
        row = conn.execute(
            """SELECT COALESCE(MAX(version), 0) + 1 AS version
               FROM itineraries WHERE trip_id = %s::uuid""",
            (state["trip_id"],),
        ).fetchone()
        version = row["version"]

        saved = conn.execute(
            """INSERT INTO itineraries
                   (trip_id, version, destination, currency,
                    total_estimated_cost, cost_breakdown, accommodation,
                    daily_itinerary, travel_tips)
               VALUES (%s::uuid, %s, %s, %s, %s, %s, %s, %s, %s)
               RETURNING id::text AS id""",
            (
                state["trip_id"],
                version,
                itinerary.get("destination"),
                itinerary.get("currency"),
                itinerary.get("total_estimated_cost"),
                Jsonb(itinerary.get("cost_breakdown", [])),
                Jsonb(itinerary.get("accommodation_suggestions", [])),
                Jsonb(itinerary.get("daily_itinerary", [])),
                itinerary.get("travel_tips"),
            ),
        ).fetchone()
        itinerary_id = saved["id"]

        for plan in state.get("person_plans", []):
            notes = (
                f"{plan.get('name')} -> {plan.get('destination')}; "
                f"budget {plan.get('budget')}"
            )
            conn.execute(
                """INSERT INTO person_plans
                       (itinerary_id, user_id, starting_point, travel_cost,
                        personal_total, travel_date, notes)
                   VALUES (%s::uuid, %s::uuid, %s, %s, %s, %s, %s)
                   ON CONFLICT (itinerary_id, user_id) DO UPDATE
                   SET starting_point = EXCLUDED.starting_point,
                       travel_cost = EXCLUDED.travel_cost,
                       personal_total = EXCLUDED.personal_total,
                       travel_date = EXCLUDED.travel_date,
                       notes = EXCLUDED.notes""",
                (
                    itinerary_id,
                    plan["user_id"],
                    plan.get("starting_point"),
                    plan.get("travel_cost"),
                    plan.get("personal_total"),
                    _as_date(plan.get("travel_date")),
                    notes,
                ),
            )

        conn.execute(
            "UPDATE trips SET status = 'planned' WHERE id = %s::uuid",
            (state["trip_id"],),
        )

    return {"itinerary": {**itinerary, "id": itinerary_id, "version": version}}
