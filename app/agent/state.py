from typing import TypedDict, Optional, List, Dict, Any


class AgentState(TypedDict, total=False):
    repository_id: str
    question: str

    investigation_results: Dict[str, Any]
    repository_context: List[Dict[str, Any]]

    analysis: str
    recommendations: List[str]

    final_response: str
    errors: List[str]
from typing import TypedDict, Dict, Any, List


class AgentState(TypedDict, total=False):

    repository_id: str
    question: str

    tool_plan: Dict[str, Any]
    tool_results: Dict[str, Any]

    analysis: str
    final_response: str

    errors: List[str]