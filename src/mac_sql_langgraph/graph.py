"""How the nodes connect. The diagrams are in docs/approach.md."""

from langgraph.graph import END, START, StateGraph

from src.mac_sql_langgraph import nodes
from src.mac_sql_langgraph.models import State


def build_baseline(selector=nodes.selector):
    """Version A: MAC-SQL, without the additions in src/improved."""
    graph = StateGraph(State)
    graph.add_node("selector", selector)
    graph.add_node("decomposer", nodes.decomposer)
    graph.add_node("run_sql", nodes.run_sql)
    graph.add_node("refiner", nodes.refiner)

    graph.add_edge(START, "selector")
    graph.add_edge("selector", "decomposer")
    graph.add_edge("decomposer", "run_sql")
    graph.add_conditional_edges("run_sql", after_run_sql, {"fix": "refiner", "done": END})
    graph.add_edge("refiner", "run_sql")
    return graph.compile()


def after_run_sql(state: State) -> str:
    return "fix" if state["fix_request"] else "done"
