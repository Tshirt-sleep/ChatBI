from pathlib import Path


PROMPT_DIR = Path(__file__).resolve().parent


def load_prompt(name: str, *, raw: bool = False) -> str:
    if name not in {"query_planner_system.txt", "result_interpreter_system.txt", "sql_generator_system.txt", "query_plan.schema.json"}:
        raise ValueError("Unknown prompt template")
    path = PROMPT_DIR / name
    content = path.read_text(encoding="utf-8")
    return content if raw else content.strip()
