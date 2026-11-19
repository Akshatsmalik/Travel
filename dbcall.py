"""
learn_supabase.py - a small playground for reading and writing your Supabase DB.

Setup:
    pip install "psycopg[binary]" python-dotenv

Needs a .env file next to this script with:
    DATABASE_URL=postgresql://postgres.<project-ref>:<password>@<pooler-host>:6543/postgres

Run one step at a time:
    python learn_supabase.py check     # connect, show version, list tables + row counts
    python learn_supabase.py seed      # insert a test group, trip and 3 people
    python learn_supabase.py fetch     # read back the latest trip with JOINs
    python learn_supabase.py cleanup   # delete everything the seed step created
"""

import os
import sys
import uuid
import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from dotenv import load_dotenv

load_dotenv()

# url=os.getenv('')

TEST_GROUP_NAME = "TEST group"
TEST_EMAIL_DOMAIN = "example.test"

TEST_PEOPLE = [
    ("Riya", 15000, 30000, "Delhi", "Manali", "no night buses"),
    ("Aman", 5000, 12000, "Mumbai", "Goa", "beach only"),
    ("Karan", 10000, 20000, "Delhi", "Manali", "likes hiking"),
]
url = os.getenv("DATABASE_URL")
print(repr(url))
def get_conn():
    url = os.getenv("DATABASE_URL")
    if not url:
        sys.exit("DATABASE_URL is missing. Add it to your .env file.")
    return psycopg.connect(url, row_factory=dict_row, prepare_threshold=None)


def check():
    with get_conn() as conn:
        # version = conn.execute("select version() as v").fetchone()["v"]
        tables = conn.execute(
            """select table_name from information_schema.tables
               where table_schema = 'public' and table_type = 'BASE TABLE'
               order by table_name"""
        ).fetchall()

        if not tables:
            print("\nNo tables in the public schema yet. Run your schema SQL first.")
            return

        print("\nTables in the public schema:")
        for t in tables:
            # sql.Identifier safely quotes a table name; never put names in f-strings
            query = sql.SQL("select count(*) as n from {}").format(
                sql.Identifier(t["table_name"])
            )
            n = conn.execute(query).fetchone()["n"]
            print(f"  {t['table_name']:<20} {n} rows")


def check2():
    with get_conn() as conn:
        tables=conn.execute(
            """ select table_name from information_schema.tables
                where table_schema = 'public' and table_type = 'BASE TABLE'
                order by table_name 
            """
        ).fetchall()

    if not tables:
        print("lode table banale")
        return
    print(tables)

def get_inf():
    conn=get_conn()
    table=conn.execute(
        """
    select * from group_members
"""
    
    ).fetchall()
    table2=conn.execute(
        """    select * from itineraries    """
    ).fetchall()

    # for t in table:
    #     print(t,end=" ")

    for t2 in table2:
        print(t2)

if '__main__' == __name__:
    get_conn()
    # check()
    check2()
    get_inf()


# def seed():
#     with get_conn() as conn:
#         group_id = conn.execute(
#             "insert into groups (name, invite_code) values (%s, %s) returning id",
#             (TEST_GROUP_NAME, uuid.uuid4().hex[:8]),
#         ).fetchone()["id"]

#         trip_id = conn.execute(
#             "insert into trips (group_id, title) values (%s, %s) returning id",
#             (group_id, "Test trip"),
#         ).fetchone()["id"]

#         for name, bmin, bmax, start, dest, cond in TEST_PEOPLE:
#             email = f"{name.lower()}-{uuid.uuid4().hex[:6]}@{TEST_EMAIL_DOMAIN}"

#             # If users.id references auth.users(id), this insert will fail:
#             # create the user in Supabase Auth instead, or drop that foreign key in dev.
#             user_id = conn.execute(
#                 """insert into users (name, email, password_hash)
#                    values (%s, %s, %s) returning id""",
#                 (name, email, "not-a-real-hash"),
#             ).fetchone()["id"]

#             conn.execute(
#                 "insert into group_members (group_id, user_id) values (%s, %s)",
#                 (group_id, user_id),
#             )

#             conn.execute(
#                 """insert into trip_preferences
#                    (trip_id, user_id, budget_min, budget_max,
#                     starting_point, preferred_destination, conditions)
#                    values (%s, %s, %s, %s, %s, %s, %s)""",
#                 (trip_id, user_id, bmin, bmax, start, dest, cond),
#             )

#     print(f"Seeded trip {trip_id} with {len(TEST_PEOPLE)} people.")


# # ---------------------------------------------------------------- step 3
# def fetch():
#     """Read data back. This is the same query load_preferences will run in the graph."""
#     with get_conn() as conn:
#         trip = conn.execute(
#             "select id, title, status from trips order by created_at desc limit 1"
#         ).fetchone()
#         if not trip:
#             print("No trips found. Run the seed step first.")
#             return
#         print(f"Latest trip: {trip['title']} ({trip['id']}), status={trip['status']}\n")

#         # Query 1: preferences of everyone who submitted (the graph's query).
#         # %s is filled from the tuple; the trailing comma makes it a 1-item tuple.
#         prefs = conn.execute(
#             """select u.id::text as user_id, u.name,
#                       p.budget_min, p.budget_max, p.starting_point,
#                       p.preferred_destination, p.conditions
#                from trip_preferences p
#                join users u on u.id = p.user_id
#                where p.trip_id = %s
#                order by u.name""",
#             (trip["id"],),
#         ).fetchall()

#         print("Preferences:")
#         for p in prefs:
#             print(
#                 f"  {p['name']:<8} budget {p['budget_min']}-{p['budget_max']:<6} "
#                 f"from {p['starting_point']:<7} wants {p['preferred_destination']:<7} "
#                 f"({p['conditions']})"
#             )

#         # Query 2: LEFT JOIN from group members, to spot anyone who has not submitted.
#         members = conn.execute(
#             """select u.name, (p.id is null) as missing
#                from trips t
#                join group_members gm on gm.group_id = t.group_id
#                join users u on u.id = gm.user_id
#                left join trip_preferences p
#                       on p.trip_id = t.id and p.user_id = u.id
#                where t.id = %s
#                order by u.name""",
#             (trip["id"],),
#         ).fetchall()

#         missing = [m["name"] for m in members if m["missing"]]
#         print("\nMembers who have not submitted:", ", ".join(missing) or "nobody")

#         # Query 3: a computed value, to show SQL can do the maths for you.
#         stats = conn.execute(
#             """select min(budget_max) as lowest_max, max(budget_max) as highest_max
#                from trip_preferences where trip_id = %s""",
#             (trip["id"],),
#         ).fetchone()
#         print(
#             f"\nBudget ceilings range from {stats['lowest_max']} to {stats['highest_max']}"
#         )


# # ---------------------------------------------------------------- step 4
# def cleanup():
#     """Delete the test data. Deleting a group cascades to its members, trips,
#     preferences and itineraries because of ON DELETE CASCADE."""
#     with get_conn() as conn:
#         groups = conn.execute(
#             "delete from groups where name = %s", (TEST_GROUP_NAME,)
#         ).rowcount
#         users = conn.execute(
#             "delete from users where email like %s", (f"%@{TEST_EMAIL_DOMAIN}",)
#         ).rowcount
#     print(f"Deleted {groups} test group(s) and {users} test user(s).")


# COMMANDS = {"check": check, "seed": seed, "fetch": fetch, "cleanup": cleanup}

# if __name__ == "__main__":
#     command = sys.argv[1] if len(sys.argv) > 1 else "check"
#     if command not in COMMANDS:
#         sys.exit(f"Unknown command '{command}'. Use one of: {', '.join(COMMANDS)}")
#     try:
#         COMMANDS[command]()
#     except psycopg.Error as exc:
#         sys.exit(f"Database error:\n{exc}")