from typing import Any, Optional


class TokenCounter:
    """Network-free estimates for context budgeting, not provider billing."""

    @staticmethod
    def count_text(text: str, model_name: Optional[str] = None) -> int:
        return (len(text.encode("utf-8", errors="replace")) + 2) // 3

    @classmethod
    def count_message(cls, message: dict[str, Any], model_name: Optional[str] = None) -> int:
        total = 4 + cls.count_text(message.get("content") or "", model_name)
        for call in message.get("tool_calls") or []:
            function = call.get("function", {})
            total += cls.count_text(function.get("name", ""), model_name)
            total += cls.count_text(function.get("arguments", ""), model_name) + 4
        if message.get("role") == "tool":
            total += 4
        total += cls.count_text(message.get("reasoning_content") or "", model_name)
        return total

    @classmethod
    def count_messages(cls, messages: list[dict[str, Any]], model_name: Optional[str] = None) -> int:
        return 2 + sum(cls.count_message(message, model_name) + 3 for message in messages) if messages else 0

    @staticmethod
    def format_budget_status(current: int, budget: int) -> str:
        percentage = (current / budget * 100) if budget > 0 else 0
        return f"{current}/{budget} ({percentage:.1f}%)"
