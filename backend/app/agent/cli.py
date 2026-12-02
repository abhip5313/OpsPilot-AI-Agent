"""Minimal terminal chat for manually trying the agent.

Run from the backend folder:  python -m app.agent.cli
"""

import uuid

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import MemorySaver

from app.agent.graph import build_agent_graph
from app.core.config import get_settings
from app.core.exceptions import AgentExecutionError, LLMConfigurationError
from app.llm.factory import create_chat_model
from app.llm.health import check_ollama


def main() -> None:
    """Run an interactive chat loop in the terminal."""
    settings = get_settings()

    if settings.llm_provider == "ollama":
        status = check_ollama(settings)
        if not status.reachable:
            print(f"Ollama is not reachable: {status.error}")
            return
        if not status.model_available:
            print(f"Model '{settings.ollama_model}' not found. Installed: {status.available_models}")
            return

    try:
        model = create_chat_model(settings)
    except LLMConfigurationError as exc:
        print(f"Configuration error: {exc}")
        return

    graph = build_agent_graph(model, checkpointer=MemorySaver())
    config: RunnableConfig = {"configurable": {"thread_id": str(uuid.uuid4())}}

    print("OpsPilot AI chat. Type 'exit' to quit.")
    while True:
        try:
            text = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if text.lower() in {"exit", "quit"}:
            break
        if not text:
            continue
        try:
            result = graph.invoke({"messages": [HumanMessage(content=text)]}, config=config)
        except AgentExecutionError as exc:
            print(f"error> {exc}")
            continue
        print(f"agent> {result['messages'][-1].content}")


if __name__ == "__main__":
    main()