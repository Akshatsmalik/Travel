# Group Travel Planner — Application Flow

## 1. LangGraph flow (current code)

```mermaid
flowchart TD
    CLI([python travilty.py]) --> ID["trip_id = 5f0a6891-..."]
    ID --> INIT["run(trip_id)<br/>initial TripState<br/>round = 0"]
    INIT --> LOAD

    subgraph GRAPH["LangGraph — app.invoke (MemorySaver, thread_id = trip_id)"]
        LOAD["<b>load_preferences</b><br/>DB: SELECT trip_preferences<br/>JOIN users<br/>WHERE trip_id"]
        LOAD --> NEGO["<b>load_negotiations</b><br/>DB: SELECT negotiations<br/>WHERE trip_id"]
        NEGO --> EVAL["<b>evaluate_conflicts</b><br/>Gemini → ConflictReport"]
        EVAL --> ROUTE{"conflicts present<br/>AND round &lt; 3 ?"}

        ROUTE -- "no conflicts" --> RESEARCH["<b>research_trip</b><br/>deep agent + Tavily<br/>→ TravelItinerary"]
        ROUTE -- "yes" --> PROPOSE["<b>propose_compromise</b><br/>Gemini: one concrete ask<br/>per conflicting person"]

        PROPOSE --> ASK["<b>ask_minority</b><br/>interrupt(): graph pauses"]
        ASK --> UPDATE["<b>update_preferences</b><br/>DB: INSERT negotiations<br/>UPDATE trip_preferences.conditions<br/>round = round + 1"]
        UPDATE --> EVAL

        RESEARCH --> ENDN([END])
    end

    ASK -. "human types y/n<br/>Command(resume=...)" .-> ASK
    ENDN --> OUT["print TravelItinerary<br/>(model_dump_json)"]
    OUT --> DONE([done])
```

## 2. Disabled / planned steps

These nodes exist but are currently commented out in `build_graph()`:

```mermaid
flowchart LR
    R[research_trip] -.-> S[split_person_plans<br/>LLM: one PersonPlan per member]
    S -.-> V[save_and_notify<br/>DB: INSERT itineraries<br/>+ person_plans, trip.status = planned]
    V -.-> E([END])
```

## 3. Nodes

| Node | Kind | What it does | Side effects |
|---|---|---|---|
| `load_preferences` | DB | Reads every member's row for the trip | none (SELECT) |
| `load_negotiations` | DB | Reads past offers/answers so nothing is asked twice | none (SELECT) |
| `evaluate_conflicts` | LLM | Compares the whole group, returns `ConflictReport` | none |
| `route_after_evaluation` | Router | `conflicts and round < 3` → compromise loop, else research | none |
| `propose_compromise` | LLM | Turns each clash into an accept/decline ask | none |
| `ask_minority` | Human | `interrupt()` pauses the graph until answers arrive | none (needs checkpointer) |
| `update_preferences` | DB | Saves answers, applies accepted changes to the real fields | `negotiations` INSERT, `trip_preferences` UPDATE (budget/destination only) |
| `research_trip` | Agent + LLM | Tavily research, then structured `TravelItinerary` | none |
| `split_person_plans` | LLM | One `PersonPlan` per member | disabled |
| `save_and_notify` | DB | Writes itinerary + person plans | disabled |

## 4. State (`TripState`)

```text
trip_id       : str
preferences   : list[dict]   ← load_preferences
negotiations  : list[dict]   ← load_negotiations
conflicts     : list[dict]   ← evaluate_conflicts / propose_compromise
round         : int          ← update_preferences (+1)
itinerary     : dict | None  ← research_trip
person_plans  : list[dict]   ← split_person_plans
```

## 5. External services

| Service | Used by | Purpose |
|---|---|---|
| Supabase Postgres | `dbquery.py` via `supabase_db.connect()` | users, groups, trips, trip_preferences, negotiations, itineraries, person_plans |
| Gemini (`ChatGoogleGenerativeAI`) | conflict detection, proposals, itinerary structuring | structured outputs |
| Tavily | `travily` tool inside `research_trip` | live price and place research |
| `MemorySaver` | graph compile | in-memory checkpoint so `interrupt()` can resume |

## 6. Rules

- `MAX_ROUNDS = 3`; after that the graph proceeds to `research_trip` even if conflicts remain.
- A declined compromise is appended to that person's `conditions` with "do not ask again".
- Preferences are reloaded from the DB at the start of every run.
- `save_itinerary` versions each plan (`MAX(version) + 1`), so regeneration keeps history.
