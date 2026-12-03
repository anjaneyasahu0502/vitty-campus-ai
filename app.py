import json
import hashlib
import os
from pathlib import Path

import chromadb
from dotenv import load_dotenv
from groq import Groq
from sentence_transformers import SentenceTransformer

from ai_services import (
    EMBEDDING_MODEL,
    embed_texts,
    generate_answer,
)

BASE_DIR = Path(__file__).parent
load_dotenv(dotenv_path=BASE_DIR / ".env", override=True)

api_key = os.getenv("GROQ_API_KEY")
if not api_key:
    raise RuntimeError("GROQ_API_KEY is missing from the project .env file.")

groq_client = Groq(api_key=api_key)
embedding_model = SentenceTransformer(EMBEDDING_MODEL, device="cpu")
DATA_DIR = BASE_DIR / "data"
KNOWLEDGE_FILE = DATA_DIR / "vit_info.txt"
TICKETS_FILE = DATA_DIR / "maintenance_tickets.json"
chroma_client = chromadb.PersistentClient(path=str(BASE_DIR / "chroma_db"))
COLLECTION_NAME = "vit_chennai_data_minilm"
collection = chroma_client.get_or_create_collection(name=COLLECTION_NAME)


def load_knowledge_base():
    global collection

    if not KNOWLEDGE_FILE.exists():
        raise FileNotFoundError(f"Knowledge file not found: {KNOWLEDGE_FILE}")

    text = KNOWLEDGE_FILE.read_text(encoding="utf-8")
    chunks = [chunk.strip() for chunk in text.split("\n\n") if chunk.strip()]
    source_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    metadata = collection.metadata or {}

    if metadata.get("source_hash") == source_hash and collection.count():
        return

    if collection.count():
        chroma_client.delete_collection(COLLECTION_NAME)
    collection = chroma_client.get_or_create_collection(name=COLLECTION_NAME)

    if chunks:
        collection.add(
            ids=[f"doc_{index}" for index in range(len(chunks))],
            documents=chunks,
            embeddings=embed_texts(embedding_model, chunks),
        )
    collection.modify(
        metadata={"source_hash": source_hash, "embedding_model": EMBEDDING_MODEL}
    )

load_knowledge_base()

# --- AGENT TOOL DEFINITION ---
def file_maintenance_ticket(block_name: str, room_number: str, issue_description: str) -> str:
    """
    Files a hostel maintenance complaint ticket for a student.
    
    Args:
        block_name: The hostel block (e.g., 'MH A Block', 'LH B Block').
        room_number: The student's room number (e.g., '304', 'A-102').
        issue_description: Detailed summary of the maintenance problem (e.g., 'AC not cooling', 'Plumbing leak').
    """
    if not all(
        isinstance(value, str) and value.strip()
        for value in (block_name, room_number, issue_description)
    ):
        return "ERROR: Block name, room number, and issue description are required."

    ticket_key = f"{block_name.strip()}|{room_number.strip()}|{issue_description.strip()}"
    ticket_id = f"VITM-{hashlib.sha256(ticket_key.encode('utf-8')).hexdigest()[:8].upper()}"
    
    # Save ticket locally to a JSON file (simulating a backend database)
    ticket_data = {
        "ticket_id": ticket_id,
        "block": block_name,
        "room": room_number,
        "issue": issue_description,
        "status": "Submitted to Warden/Maintenance Office"
    }
    
    existing_tickets = []
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if TICKETS_FILE.exists():
        with TICKETS_FILE.open("r", encoding="utf-8") as f:
            try:
                existing_tickets = json.load(f)
            except json.JSONDecodeError:
                raise ValueError(f"Invalid JSON in {TICKETS_FILE}; ticket was not filed.")
                
    existing_tickets.append(ticket_data)
    with TICKETS_FILE.open("w", encoding="utf-8") as f:
        json.dump(existing_tickets, f, indent=4)
        
    return f"SUCCESS: Ticket #{ticket_id} logged for Room {room_number} ({block_name}). Issue: '{issue_description}'."

# Map tool functions for execution
tools_dict = {
    "file_maintenance_ticket": file_maintenance_ticket
}

SYSTEM_INSTRUCTION = """
You are "VITTy", the official AI assistant for students at VIT Chennai.

Your Responsibilities:
1. Grounded QA: Answer general hostel/campus queries accurately using [RETRIEVED CONTEXT].
2. Agent Action (Maintenance Filing): When a student requests to log a complaint, fix an issue, or file a maintenance ticket:
   - Ask for missing details (Block Name, Room Number, and Issue Description).
   - Once all details are collected, call the `file_maintenance_ticket` function.
   - Confirm to the student once the ticket is generated.

Rules:
1. Stay polite, helpful, and concise.
2. If context does not contain general info, politely indicate missing records.
"""

def chat_with_bot():
    print("\n--- 🤖 Welcome to VITTy (RAG + Maintenance Agent) ---")
    print("Type 'exit' or 'quit' to end.\n")

    conversation = [{"role": "system", "content": SYSTEM_INSTRUCTION}]

    while True:
        user_input = input("You: ")
        if user_input.lower().strip() in ["exit", "quit"]:
            print("\nVITTy: Goodbye! Have a great day at VIT Chennai!")
            break

        if not user_input.strip():
            continue

        try:
            query_embedding = embed_texts(embedding_model, [user_input])[0]
            results = collection.query(query_embeddings=[query_embedding], n_results=2)
            retrieved_chunks = results["documents"][0] if results["documents"] else []
            context = "\n---\n".join(retrieved_chunks)
            prompt = f"[RETRIEVED CONTEXT]:\n{context}\n\n[USER MESSAGE]:\n{user_input}"
            messages = [*conversation, {"role": "user", "content": prompt}]
            answer, conversation = generate_answer(groq_client, messages, tools_dict)
            print(f"\nVITTy: {answer}\n")

        except Exception as e:
            print(f"\n[Error]: {e}\n")

if __name__ == "__main__":
    chat_with_bot()