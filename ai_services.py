import json
from collections.abc import Callable, Mapping
from typing import Any

from groq import Groq
from sentence_transformers import SentenceTransformer

CHAT_MODEL = "openai/gpt-oss-20b"
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
MAX_TOOL_ROUNDS = 4

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "file_maintenance_ticket",
            "description": (
                "File a hostel maintenance complaint after the block name, "
                "room number, and issue description are known."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "block_name": {
                        "type": "string",
                        "description": "Hostel block name.",
                    },
                    "room_number": {
                        "type": "string",
                        "description": "Student's room number.",
                    },
                    "issue_description": {
                        "type": "string",
                        "description": "Description of the maintenance issue.",
                    },
                },
                "required": ["block_name", "room_number", "issue_description"],
                "additionalProperties": False,
            },
        },
    }
]


def embed_texts(model: SentenceTransformer, texts: list[str]) -> list[list[float]]:
    if not texts:
        return []

    vectors = model.encode(
        texts,
        convert_to_numpy=True,
        normalize_embeddings=True,
        show_progress_bar=False,
    )
    if len(vectors) != len(texts):
        raise RuntimeError(
            "The embedding model returned a different number of vectors than inputs."
        )
    return [list(map(float, vector)) for vector in vectors]


def generate_answer(
    client: Groq,
    messages: list[dict[str, Any]],
    tool_handlers: Mapping[str, Callable[..., str]],
) -> tuple[str, list[dict[str, Any]]]:
    working_messages = [dict(message) for message in messages]

    for round_number in range(MAX_TOOL_ROUNDS):
        completion = client.chat.completions.create(
            model=CHAT_MODEL,
            messages=working_messages,
            tools=TOOL_DEFINITIONS,
            tool_choice="auto",
        )
        if not completion.choices:
            raise RuntimeError("Groq returned no chat choices.")

        assistant_message = completion.choices[0].message
        tool_calls = assistant_message.tool_calls or []
        assistant_entry: dict[str, Any] = {
            "role": "assistant",
            "content": assistant_message.content or "",
        }
        if tool_calls:
            assistant_entry["tool_calls"] = [
                {
                    "id": tool_call.id,
                    "type": "function",
                    "function": {
                        "name": tool_call.function.name,
                        "arguments": tool_call.function.arguments,
                    },
                }
                for tool_call in tool_calls
            ]
        working_messages.append(assistant_entry)

        if not tool_calls:
            answer = assistant_message.content or "I could not generate a response."
            return answer, working_messages
        if round_number == MAX_TOOL_ROUNDS - 1:
            raise RuntimeError("Groq exceeded the maximum number of tool-call rounds.")

        for tool_call in tool_calls:
            function_name = tool_call.function.name
            handler = tool_handlers.get(function_name)
            if handler is None:
                raise ValueError(f"Groq requested unknown tool: {function_name}")

            try:
                arguments = json.loads(tool_call.function.arguments)
            except json.JSONDecodeError as error:
                raise ValueError(
                    f"Groq returned invalid JSON arguments for {function_name}."
                ) from error
            if not isinstance(arguments, dict):
                raise ValueError(f"Groq returned non-object arguments for {function_name}.")

            result = handler(**arguments)
            working_messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "content": result,
                }
            )

    raise RuntimeError("Groq did not finish the response.")
