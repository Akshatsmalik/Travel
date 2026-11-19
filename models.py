SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL,
    email VARCHAR(255) NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS groups (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(100) NOT NULL,
    invite_code VARCHAR(12) NOT NULL UNIQUE,
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS group_members (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role VARCHAR(20) NOT NULL DEFAULT 'member',
    joined_at TIMESTAMPTZ DEFAULT now(),
    CONSTRAINT unique_group_member UNIQUE (group_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_group_members_user ON group_members(user_id);

CREATE TABLE IF NOT EXISTS trips (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    group_id UUID NOT NULL REFERENCES groups(id) ON DELETE CASCADE,
    title VARCHAR(150),
    status VARCHAR(20) NOT NULL DEFAULT 'collecting',
    currency VARCHAR(10) DEFAULT 'INR',
    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_trips_group ON trips(group_id);

CREATE TABLE IF NOT EXISTS trip_preferences (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    trip_id UUID NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    budget_min INTEGER,
    budget_max INTEGER,
    starting_point VARCHAR(255),
    preferred_destination VARCHAR(255),
    available_from DATE,
    available_to DATE,
    conditions TEXT,
    updated_at TIMESTAMPTZ DEFAULT now(),
    CONSTRAINT unique_trip_pref UNIQUE (trip_id, user_id)
);

CREATE TABLE IF NOT EXISTS negotiations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    trip_id UUID NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    target_user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    round INTEGER NOT NULL DEFAULT 1,
    issue TEXT NOT NULL,
    suggested_change TEXT NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'pending',
    created_at TIMESTAMPTZ DEFAULT now(),
    responded_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_negotiations_trip ON negotiations(trip_id);

CREATE TABLE IF NOT EXISTS itineraries (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    trip_id UUID NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    version INTEGER NOT NULL DEFAULT 1,
    destination VARCHAR(255),
    currency VARCHAR(10),
    total_estimated_cost INTEGER,
    cost_breakdown JSONB,
    accommodation JSONB,
    daily_itinerary JSONB,
    travel_tips TEXT,
    generated_at TIMESTAMPTZ DEFAULT now(),
    CONSTRAINT unique_trip_version UNIQUE (trip_id, version)
);
CREATE INDEX IF NOT EXISTS idx_itineraries_trip ON itineraries(trip_id);

CREATE TABLE IF NOT EXISTS person_plans (
    itinerary_id UUID NOT NULL REFERENCES itineraries(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    starting_point VARCHAR(255),
    travel_cost INTEGER,
    personal_total INTEGER,
    travel_date DATE,
    notes TEXT,
    PRIMARY KEY (itinerary_id, user_id)
);

-- Supabase publishes everything in the public schema through its REST API.
-- Requests carrying the anon/authenticated key are subject to row level
-- security, while the app's own Postgres connection (postgres role, table
-- owner) bypasses it. Enabling RLS without policies therefore keeps the HTTP
-- API locked down until you deliberately add the rules you want, e.g.
--   CREATE POLICY "members can read their trips" ON trips FOR SELECT
--   USING (group_id IN (SELECT group_id FROM group_members
--                       WHERE user_id = auth.uid()));
ALTER TABLE users           ENABLE ROW LEVEL SECURITY;
ALTER TABLE groups          ENABLE ROW LEVEL SECURITY;
ALTER TABLE group_members   ENABLE ROW LEVEL SECURITY;
ALTER TABLE trips           ENABLE ROW LEVEL SECURITY;
ALTER TABLE trip_preferences ENABLE ROW LEVEL SECURITY;
ALTER TABLE negotiations    ENABLE ROW LEVEL SECURITY;
ALTER TABLE itineraries     ENABLE ROW LEVEL SECURITY;
ALTER TABLE person_plans    ENABLE ROW LEVEL SECURITY;
"""
