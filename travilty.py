"""LangGraph flow for the group travel planner.

load_preferences -> evaluate_conflicts -> has_conflicts?
  no  -> research_trip -> split_person_plans -> save_and_notify -> END
  yes -> propose_compromise -> ask_minority -> update_preferences
         -> evaluate_conflicts (maximum 3 rounds)
"""

import os
from datetime import date
from functools import lru_cache
from typing import Literal
import uuid
from dotenv import load_dotenv
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from tavily import TavilyClient

import dbquery
from sqlschema import (
    ConflictReport,
    PersonPlanList,
    PersonPreference,
    TravelItinerary,
    TripState,
)

load_dotenv()

MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
MAX_ROUNDS = 3

RESEARCH_INSTRUCTIONS = """You are an expert travel researcher. Research a practical trip plan and estimated costs using the internet search tool.
Look for current prices relevant to the route and travel dates or duration if provided.
Clearly state assumptions, use the currency of the user's budget when identifiable, and distinguish researched prices from estimates.
Include separate estimates for round-trip transport, accommodation, meals, local transport, activities, and miscellaneous expenses.
Make the total equal the sum of those cost categories, and keep the plan within budget where practical.
"""


# --------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------

@lru_cache(maxsize=1)
def get_tavily_client() -> TavilyClient:
    api_key = os.getenv("TAVILY_API_KEY")
    if not api_key:
        raise RuntimeError(
            "Tavily API key is missing. Set the TAVILY_API_KEY environment variable."
        )
    return TavilyClient(api_key=api_key)


def travily(
    query: str,
    max_results: int = 5,
    topic: Literal["general"] = "general",
    include_raw_content: bool = False,
):
    """Run a web search."""
    return get_tavily_client().search(
        query,
        max_results=max_results,
        include_raw_content=include_raw_content,
        topic=topic,
    )


@lru_cache(maxsize=1)
def get_llm():
    from langchain_google_genai import ChatGoogleGenerativeAI  # slow import

    if not (os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")):
        raise RuntimeError(
            "Gemini API key is missing. Set GOOGLE_API_KEY or GEMINI_API_KEY."
        )
    return ChatGoogleGenerativeAI(model=MODEL, temperature=0)


def preferences_text(preferences: list[dict]) -> str:
    lines = []
    for p in preferences:
        lines.append(
            f"- {p['name']} ({p['user_id']}): from {p.get('starting_point')}; "
            f"budget_max {p.get('budget_max') or 'not given'}; "
            f"destination {p.get('preferred_destination') or 'any'}; "
            f"dates {p.get('available_from')} to {p.get('available_to')}; "
            f"conditions: {p.get('conditions') or 'none'}")
    return "\n".join(lines)


def message_text(message) -> str:
    content = getattr(message, "content", message)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            block if isinstance(block, str) else block.get("text", "")
            for block in content
            if isinstance(block, str) or isinstance(block, dict)
        )
    return str(content)




# --------------------------------------------------------------------------
# Nodes
# --------------------------------------------------------------------------


def evaluate_conflicts(state: TripState) -> dict:
    """LLM reads the whole group and returns a ConflictReport."""
    preferences = state.get("preferences") or []
    if not preferences:
        raise ValueError(
            f"No preferences found for trip {state['trip_id']}. "
            "Every member must fill in trip_preferences before planning."
        )
    print("preferences", preferences)
    negotiations = state.get("negotiations") or []
    if negotiations:
        history = "\n".join(
            f"- {n['user_id']} (round {n['round']}): "
            f"{n['suggested_change']} -> {n['status']}"
            for n in negotiations
        )
    else:
        history = "none"

    prompt = (
        "You are planning one trip for a group of friends.\n"
        "Compare the preferences below and report only real clashes: budgets "
        "far apart, incompatible dates, or conflicting destinations/conditions.\n"
        f"Compromise rounds used so far: {state.get('round', 0)}.\n\n"
        "Previous compromise offers for this trip:\n"
        f"{history}\n"
        "Never ask again for something that was declined. Treat an accepted "
        "offer as already agreed, so it is no longer a conflict.\n\n"
        f"Preferences:{preferences}"
    )
    report=get_llm().with_structured_output(
        ConflictReport,
        method="json_schema"
    )
    report1=report.invoke(prompt)
    # report = get_llm().with_structured_output(ConflictReport).invoke(prompt)
    if not report1.has_conflicts:
        return {'conflicts': []}
    else:
        conflicts = []
        for c in report1.conflicts:
            conflicts.append(c.model_dump())
        return {"conflicts": conflicts}

def propose_compromise(state: TripState) -> dict:
    """Turn each conflict into one short, concrete request for that person."""
    conflicts = state.get("conflicts") or []
    print("Conflicts",conflicts)
    if not conflicts:
        return {}
    
    prompt = (
        "For each clash below, write one short, concrete request that the person "
        "can accept or decline, for example 'raise your budget to 15000' or "
        "'shift your dates by two days'. Keep the same user_id for each entry.\n"
        "If the request is about the budget, also set new_budget_max to the "
        "numeric ceiling you propose. If it is about the destination, set "
        "new_destination. Leave both null for any other kind of request.\n\n"
        f"Current preferences:\n{state.get('preferences')}\n\n"
        f"Clashes:\n{conflicts}"
    )
    report = get_llm().with_structured_output(ConflictReport)
    x=report.invoke(prompt)
    return {"conflicts": [c.model_dump() for c in x.conflicts]}



# NotE SO LETS SAY EACH HAVE DIFFERENT PLACES TO GO 
# OPTION 1 - PICK THE PLACE WITH MAJORITY LIKE 3 PEEPS WANNA GO CHANDIGARH WE GO CHANDIGARH USING A FREQ COUNTER
# OPTION 2 - IF LET SAY SOMEHOW EACH ONE HAVE DIFFERENT PLACES ASK FOR EACH OF THEM TO CHANGE IWTH RANDOM PLACES
# OPTION 3 - IF BUDGET IS THE ISSUE START FROM THE MIDDLE (BINARY SEARCH TYPES SHIT) AND KEEP ADJUSTING UNTIL ROUND IS OVER 
def ask_minority(state: TripState) -> dict:
    """Pause the graph until the asked people answer (needs a checkpointer)."""
    conflicts = state.get("conflicts") or []
    print("conflicts", conflicts)
    if not conflicts:
        return {}

    requests = [
        {
            "user_id": conflict["user_id"],
            "issue": conflict["issue"],
            "suggested_change": conflict["suggested_change"],
        }
        for conflict in conflicts
    ]
    answers = interrupt(
        {"round": state.get("round", 0) + 1, 
         "requests": requests} #it would stop the graph to ask for a user input (request here)
    )
    answers = answers or {}

    return {
        "conflicts": [
            {**c, "accepted": bool(answers.get(c["user_id"], False))} #if the answers is null meaning user hasnt entered anything then it would reutrn to False
            for c in conflicts
        ]}

def update_preferences(state: TripState) -> dict:
    """Store the answers and add one round."""
    conflicts = state.get("conflicts") or []
    if not conflicts:
        return {}

    for conflict in conflicts:
        dbquery.save_negotiation(
            state, conflict, accepted=bool(conflict.get("accepted"))
        )

    # Reload so the next evaluate_conflicts sees accepted changes and the
    # new negotiation history instead of the stale values in state.
    return {
        "round": state.get("round", 0) + 1,
        "conflicts": [],
        **dbquery.load_preferences(state),
        **dbquery.load_negotiations(state),
    }
    
def chaeck_state(state:TripState):
    trip_id=state["trip_id"]
    preferences=state["preferences"]
    conflicts=state["conflicts"]
    round=state["round"]
    itinerary=state["itinerary"]
    person_plans=state["person_plans"]
    return trip_id,preferences,conflicts,round,itinerary,person_plans

chaeck_state(TripState)

def research_trip(state: TripState) -> dict:
    """Agent + Tavily research, then structure the result as a TravelItinerary."""
    from deepagents import create_deep_agent  # slow import, only needed here

    preferences = state.get("preferences") or []
    budgets = [p["budget_max"] for p in preferences if p.get("budget_max")]

    user_request = (
        "Plan a group trip for these people.\n"
        "Use their budget_max, starting_point, preferred_destination, "
        "available dates and conditions as the primary inputs.\n"
        f"Group budget ceiling: {max(budgets) if budgets else 'unknown'}\n\n"
        f"Preferences:\n{preferences_text(preferences)}\n\n"
        "The plan is shared by everyone: one destination, one date range, "
        "and a cost breakdown for the whole group."
    )

    agent = create_deep_agent(
        model=f"google_genai:{MODEL}",
        tools=[travily],
        system_prompt=RESEARCH_INSTRUCTIONS,
    )
    result = agent.invoke({"messages": [{"role": "user", 
                                         "content": user_request}]})
    raw_content = message_text(result["messages"][-1])

    itinerary = get_llm().with_structured_output(TravelItinerary).invoke(
        "Convert the following travel research into the required structured "
        "format. Include an itemized cost breakdown for round-trip transport, "
        "accommodation, meals, local transport, activities, and miscellaneous "
        "expenses. Make total_estimated_cost equal the sum of the breakdown "
        f"items.\n\n{raw_content}"
    )
    return {"itinerary": itinerary.model_dump()}

# --------------------------------------------------------------------------
# Graph
# --------------------------------------------------------------------------

def route_after_evaluation(state: TripState) -> str:
    if state.get("conflicts") and state.get("round", 0) < MAX_ROUNDS:
        return "propose_compromise"
    return "research_trip"


def build_graph():
    graph = StateGraph(TripState)

    graph.add_node("load_preferences", dbquery.load_preferences)
    graph.add_node("load_negotiations", dbquery.load_negotiations)
    graph.add_node("evaluate_conflicts", evaluate_conflicts)
    graph.add_node("propose_compromise", propose_compromise) #loop here
    graph.add_node("ask_minority", ask_minority) #here too
    graph.add_node("update_preferences", update_preferences)
    graph.add_node("research_trip", research_trip)
    # graph.add_node("split_person_plans", split_person_plans)
    # graph.add_node("save_and_notify", save_and_notify)

    graph.add_edge(START, "load_preferences")
    graph.add_edge("load_preferences", "load_negotiations")
    graph.add_edge("load_negotiations", "evaluate_conflicts")
    graph.add_conditional_edges(
        "evaluate_conflicts",
        route_after_evaluation,
        ["propose_compromise", "research_trip"],
    )
    graph.add_edge("propose_compromise", "ask_minority")
    graph.add_edge("ask_minority", "update_preferences")
    graph.add_edge("update_preferences", "evaluate_conflicts")
    graph.add_edge("research_trip", END)
    # graph.add_edge("split_person_plans", "save_and_notify")
    # graph.add_edge("save_and_notify", END)

    return graph.compile(checkpointer=dbquery.get_checkpointer())


app = build_graph()


def run(trip_id: str) -> dict:
    config = {"configurable": {"thread_id": trip_id}}
    state = {
        "trip_id": trip_id,
        "preferences": [],
        "negotiations": [],
        "conflicts": [],
        "round": 0,
        "itinerary": None,
        "person_plans": [],
    }
    result = app.invoke(state, config=config)
    return result


from dbquery import load_preferences, load_negotiations


# def test_run(state: TripState):
#     conflicts = evaluate_conflicts(state)
#     state['conflicts']=conflicts
#     while conflicts != []:
#         input1=input("to exit the loop print y: ")
#         if input1=='y':
#             break
#         compormise=propose_compromise(state)
#         state['conflicts']=compormise
#         print(state['negotiations'])
#         minority=ask_minority(state)
#         print(state['conflicts'])
#     state['preferences']=update_preferences(state)
    
#     # print(state)
#     return conflicts,state['preferences'],state['negotiations']



def test_run(state: TripState):
    conflicts = evaluate_conflicts(state)
    state['conflicts'] = conflicts['conflicts']

    while state['conflicts'] != []:
        input1 = input("to exit the loop print y: ")
        if input1 == 'y':
            break

        compormise = propose_compromise(state)
        state['conflicts'] = compormise['conflicts']
        print(state['negotiations'])

        for c in state['conflicts']:
            print(c['user_id'], '->', c['suggested_change'])
            c['accepted'] = input("accept? (y/n): ").strip().lower() == 'y'

        print(state['conflicts'])

        # local update_preferences (no DB)
        prefs = {p['user_id']: p for p in state['preferences']}
        history = list(state['negotiations'])
        rnd = state.get('round', 0) + 1

        for c in state['conflicts']:
            if c['accepted']:
                p = prefs[c['user_id']]
                if c.get('new_budget_max') is not None:
                    p['budget_max'] = c['new_budget_max']
                if c.get('new_destination'):
                    p['preferred_destination'] = c['new_destination']

            history.append({
                'user_id': c['user_id'],
                'round': rnd,
                'issue': c['issue'],
                'suggested_change': c['suggested_change'],
                'status': 'accepted' if c['accepted'] else 'declined',
            })

        state['preferences'] = list(prefs.values())
        state['negotiations'] = history
        state['round'] = rnd
        state['conflicts'] = []

        conflicts = evaluate_conflicts(state)
        state['conflicts'] = conflicts['conflicts']
    
    research = research_trip(state)
    state.update(research)
    return state


def test_load_state(state: TripState):
    state.update(load_preferences(state))
    state.update(load_negotiations(state))
    return test_run(state)


if __name__ == "__main__":
    print(test_load_state({"trip_id": "5f0a6891-e250-11f1-b468-005056c00008"}))

# if __name__ == "__main__":
#     trip_id = "5f0a6891-e250-11f1-b468-005056c00008"
#     prefernces=load_preferences(TripState)
#     print(prefernces)
#     # add_people(trip_id)
#     final = run(trip_id)

#     if final.get("itinerary") is None:
#         raise RuntimeError(
#             "The trip planner finished without generating an itinerary."
#         )
#     print("\nTravelItinerary:\n")
#     print(TravelItinerary(**final["itinerary"]).model_dump_json(indent=2))
