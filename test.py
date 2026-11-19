import os
from typing import Literal
from dotenv import load_dotenv
from typing_extensions import TypedDict

from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import StateGraph, START, END
from langgraph.types import interrupt, Command
from langgraph.checkpoint.memory import MemorySaver

load_dotenv()

class GraphState(TypedDict):
    topic: str
    approved: bool
    output: str

MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

def get_llm(temp: float = 0.7) -> ChatGoogleGenerativeAI:
    if not (os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")):
        raise RuntimeError("Gemini API key is missing. Set GOOGLE_API_KEY or GEMINI_API_KEY.")
    return ChatGoogleGenerativeAI(model=MODEL, temperature=temp)


def set_input(state: GraphState):
    current_topic = state.get("topic")
    print(f"Current topic set to: '{current_topic}'")
    return {"topic": current_topic}


def human_approaval(state: GraphState) -> Command[Literal["llm", "input"]]:
    decision=interrupt({
        "question": f"Approve '{state['topic']}'?",       
        "instruction":"desicion should be either True or False"  
        })
    if decision.get("approved"):
        return Command(update={"approved":True},goto="llm")
    else:
        new_topic=decision.get("new_topic","Python")
        print(f"Changing topic to {new_topic}")
        return Command(update={"approved": False, "topic": new_topic}, goto="input")

# def human_approval(state: GraphState) -> Command[Literal["llm", "input"]]:
#     decision = interrupt({
#         "question": f"Do you approve generating a paragraph about '{state['topic']}'?",
#         "instructions": "Pass {'approved': True} or {'approved': False, 'new_topic': '...'}"
#     })
#     if decision.get("approved"):
#         print("[Approval Node] Approved! Moving to LLM...")
#         return Command(update={"approved": True}, goto="llm")
#     else:
#         new_topic = decision.get("new_topic", "Python")
#         print(f"[Approval Node] Rejected! Changing topic to '{new_topic}' and looping back...")
#         return Command(update={"approved": False, "topic": new_topic}, goto="input")


def generate_paragraph(state: GraphState):
    llm = get_llm(temp=0.8)
    prompt = f"Write a clear, engaging single paragraph explaining: {state['topic']}"
    response = llm.invoke(prompt)
    print("something is cooking")
    return {"output": response.content}


builder = StateGraph(GraphState)


builder.add_node("input", set_input)
builder.add_node("approval", human_approaval)
builder.add_node("llm", generate_paragraph)

builder.add_edge(START, "input")
builder.add_edge("input", "approval")
builder.add_edge("llm", END)

memory = MemorySaver()
graph = builder.compile(checkpointer=memory)

if __name__ == "__main__":
    config = {"configurable": {"thread_id": "session_1"}}
    topic = input("Enter initial topic: ")
    result = graph.invoke({"topic": topic}, config=config)

    while "__interrupt__" in result:
        print(result["__interrupt__"])
        approve = input("Approve? (yes/no): ").strip().lower()
        if approve=="yes":
            approve=True
        else:
            approve=False
        new_input = "" if approve else input("Enter the new topic: ")
        
        result = graph.invoke(
            Command(resume={"approved": approve, "new_topic": new_input}),
            config=config
        )

    print(result["output"])