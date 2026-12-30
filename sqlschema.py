from typing import TypedDict
from pydantic import BaseModel, EmailStr, Field, model_validator
from typing import List, Optional
from datetime import date

#input llm will take 
class PersonPreference(BaseModel):
    user_id: str
    name: str
    budget_max: Optional[int] = None
    starting_point: str
    preferred_destination: Optional[str] = None
    available_from: Optional[date] = None
    available_to: Optional[date] = None
    conditions: str = Field(default='', description='Dealbreakers and free-text wishes')


# ---------- LLM output: conflict detection ----------
class Conflict(BaseModel):
    user_id: str = Field(description='The person whose preference clashes with the group')
    issue: str = Field(description='What clashes, for example budget far below the group median')
    suggested_change: str = Field(description='The compromise to ask this person for')
    new_budget_max: Optional[int] = Field(
        default=None,
        description='Set only when the ask is to change the budget: the new budget_max to apply if accepted',
    )
    new_destination: Optional[str] = Field(
        default=None,
        description='Set only when the ask is to change the destination: the destination to apply if accepted',
    )


class ConflictReport(BaseModel):
    has_conflicts: bool
    conflicts: List[Conflict] = Field(default_factory=list)


# ---------- LLM output: the group itinerary ----------
class DayPlan(BaseModel):
    day: int = Field(description='The day number')
    activities: List[str] = Field(description='List of activities for the day')


class CostItem(BaseModel):
    category: str = Field(description='Expense category, such as transport or lodging')
    estimated_cost: int = Field(description='Estimated cost for this category')
    estimate_basis: str = Field(description='What this estimate covers and its assumptions')


#final output schema llm  
class TravelItinerary(BaseModel):
    destination: str = Field(description='The final destination')
    currency: str = Field(description='Currency used for all cost estimates')
    total_estimated_cost: int = Field(description='Estimated total cost for the trip')
    cost_breakdown: List[CostItem]
    accommodation_suggestions: List[str]
    daily_itinerary: List[DayPlan]
    travel_tips: str


    @model_validator(mode='after')
    def total_matches_breakdown(self):
        # Do not trust the LLM's arithmetic: recompute the total
        self.total_estimated_cost = sum(i.estimated_cost for i in self.cost_breakdown)
        return self


# ---------- LLM output: one plan per person ----------
#output by llm (for whole group)
class PersonPlan(BaseModel):
    user_id: str
    name: str
    starting_point: str
    destination: str
    budget: int = Field(description='The most this person can spend')
    travel_cost: int = Field(description='Round-trip transport from their starting point')
    personal_total: int = Field(description='Their share of the whole trip, including travel')
    travel_date: Optional[date] = None


class PersonPlanList(BaseModel):
    plans: List[PersonPlan]


# ---------- LangGraph state (replaces the old mystate) ----------
#(state of langgraph) contains people's preference
class TripState(TypedDict):
    trip_id: str
    preferences: List[dict]      # filled by load_preferences
    negotiations: List[dict]     # filled by load_negotiations
    conflicts: List[dict]        # filled by evaluate_conflicts
    round: int                   # compromise rounds used so far
    itinerary: Optional[dict]    # filled by research_trip
    person_plans: List[dict]     # filled by split_person_plans