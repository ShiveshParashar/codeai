from langgraph.graph import StateGraph, START, END

from app.agent.state import AgentState

from app.agent.advanced_nodes import (
    planner_node,
    executor_node,
    advanced_reasoning_node
)


def build_agent():

    graph = StateGraph(AgentState)

    graph.add_node("planner", planner_node)
    graph.add_node("executor", executor_node)
    graph.add_node("reasoning", advanced_reasoning_node)

    graph.add_edge(START, "planner")
    graph.add_edge("planner", "executor")
    graph.add_edge("executor", "reasoning")
    graph.add_edge("reasoning", END)

    return graph.compile()


agent = build_agent()


def run_investigation(repository_id: str, question: str):

    initial_state = {
        "repository_id": repository_id,
        "question": question,
        "errors": [],
        "tool_plan": {},
        "tool_results": {}
    }

    result = agent.invoke(initial_state)

    tool_results = result.get("tool_results", {})

    return {
        "repository_id": repository_id,
        "question": question,
        "selected_tools": result.get(
            "tool_plan", {}
        ).get("tools", []),
        "tool_plan": result.get("tool_plan", {}),
        "result": result.get("final_response", ""),
        "files_inspected": [
            item["file_path"]
            for item in tool_results.get("inspected_files", [])
        ],
        "errors": result.get("errors", []) + (
            tool_results.get("errors", [])
        )
    }