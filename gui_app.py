import hashlib
import json
import os
from pathlib import Path

import chromadb
import streamlit as st
from dotenv import load_dotenv
from groq import Groq
from sentence_transformers import SentenceTransformer
from streamlit.errors import StreamlitSecretNotFoundError

from ai_services import (
    EMBEDDING_MODEL,
    embed_texts,
    generate_answer,
)

BASE_DIR = Path(__file__).parent
load_dotenv(dotenv_path=BASE_DIR / ".env", override=True)

DATA_DIR = BASE_DIR / "data"
KNOWLEDGE_FILE = DATA_DIR / "vit_info.txt"
TICKETS_FILE = DATA_DIR / "maintenance_tickets.json"
CHROMA_PATH = BASE_DIR / "chroma_db"
COLLECTION_NAME = "vit_chennai_data_minilm"

SYSTEM_INSTRUCTION = """
You are "VITTy", the official AI assistant for students at VIT Chennai.

Responsibilities:
1. Answer general hostel/campus questions accurately using [RETRIEVED CONTEXT].
2. When a student requests maintenance help, collect Block Name, Room Number,
   and Issue Description, then call `file_maintenance_ticket`.
3. Confirm the ticket ID after the tool succeeds.

Rules:
1. Stay polite, helpful, and concise.
2. If the context does not contain the answer, say that you do not have that
   information and suggest contacting the relevant official department.
"""


@st.cache_resource
def get_clients():
    try:
        api_key = st.secrets["GROQ_API_KEY"]
    except (KeyError, StreamlitSecretNotFoundError):
        api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError(
            "Set GROQ_API_KEY in Streamlit secrets or the project .env file."
        )

    groq_client = Groq(api_key=api_key)
    embedding_model = SentenceTransformer(EMBEDDING_MODEL, device="cpu")
    chroma_client = chromadb.PersistentClient(path=str(CHROMA_PATH))
    collection = chroma_client.get_or_create_collection(name=COLLECTION_NAME)

    if not KNOWLEDGE_FILE.exists():
        raise FileNotFoundError(f"Knowledge file not found: {KNOWLEDGE_FILE}")

    knowledge_text = KNOWLEDGE_FILE.read_text(encoding="utf-8")
    source_hash = hashlib.sha256(knowledge_text.encode("utf-8")).hexdigest()
    chunks = [chunk.strip() for chunk in knowledge_text.split("\n\n") if chunk.strip()]

    collection_metadata = collection.metadata or {}
    if collection_metadata.get("source_hash") != source_hash:
        if collection.count():
            chroma_client.delete_collection(COLLECTION_NAME)
            collection = chroma_client.create_collection(name=COLLECTION_NAME)

        if chunks:
            embeddings = embed_texts(embedding_model, chunks)
            collection.add(
                ids=[f"doc_{index}" for index in range(len(chunks))],
                documents=chunks,
                embeddings=embeddings,
            )
        collection.modify(metadata={"source_hash": source_hash, "embedding_model": EMBEDDING_MODEL})

    return groq_client, embedding_model, collection


def retrieve_context(embedding_model, collection, query: str) -> str:
    query_embedding = embed_texts(embedding_model, [query])[0]
    results = collection.query(query_embeddings=[query_embedding], n_results=2)
    documents = results.get("documents", [[]])[0]
    return "\n---\n".join(documents)


def file_maintenance_ticket(
    block_name: str, room_number: str, issue_description: str
) -> str:
    if not all(
        isinstance(value, str) and value.strip()
        for value in (block_name, room_number, issue_description)
    ):
        return "ERROR: Block name, room number, and issue description are required."

    block_name = block_name.strip()
    room_number = room_number.strip()
    issue_description = issue_description.strip()
    ticket_key = f"{block_name}|{room_number}|{issue_description}"
    ticket_id = f"VITM-{hashlib.sha256(ticket_key.encode('utf-8')).hexdigest()[:8].upper()}"
    ticket_data = {
        "ticket_id": ticket_id,
        "block": block_name,
        "room": room_number,
        "issue": issue_description,
        "status": "Submitted to Warden/Maintenance Office",
    }

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    existing_tickets = []
    if TICKETS_FILE.exists():
        try:
            existing_tickets = json.loads(TICKETS_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError as error:
            raise ValueError(f"Invalid JSON in {TICKETS_FILE}; ticket was not filed.") from error

    existing_tickets.append(ticket_data)
    TICKETS_FILE.write_text(json.dumps(existing_tickets, indent=4), encoding="utf-8")
    return (
        f"SUCCESS: Ticket #{ticket_id} logged for Room {room_number} "
        f"({block_name}). Issue: '{issue_description}'."
    )


TOOLS = {"file_maintenance_ticket": file_maintenance_ticket}


st.set_page_config(page_title="VITTy - VIT Chennai Assistant", page_icon="🤖")
st.title("🤖 VITTy: Campus AI Assistant")
st.caption("Official AI Assistant for VIT Chennai | RAG & Maintenance Agent")

with st.container(border=True):
    st.markdown("**How to use VITTy**")
    st.markdown("Ask about campus information, or copy one of these examples:")
    st.code("What dining options are available in the hostel mess?", language="text")
    st.markdown("For a maintenance ticket, include your block, room number, and issue:")
    st.code(
        "Please report a leaking bathroom tap in Block A, Room 210.",
        language="text",
    )

try:
    groq_client, embedding_model, collection = get_clients()
except Exception as error:
    st.error(f"Unable to initialize VITTy: {error}")
    st.stop()

if "messages" not in st.session_state:
    st.session_state.messages = []
if "api_messages" not in st.session_state:
    st.session_state.api_messages = [{"role": "system", "content": SYSTEM_INSTRUCTION}]

for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        st.markdown(message["content"])

if user_input := st.chat_input("Ask VITTy or report a hostel issue..."):
    st.session_state.messages.append({"role": "user", "content": user_input})
    with st.chat_message("user"):
        st.markdown(user_input)

    with st.chat_message("assistant"):
        try:
            context = retrieve_context(embedding_model, collection, user_input)
            prompt = f"[RETRIEVED CONTEXT]:\n{context}\n\n[USER MESSAGE]:\n{user_input}"
            messages = [
                *st.session_state.api_messages,
                {"role": "user", "content": prompt},
            ]
            answer, updated_messages = generate_answer(groq_client, messages, TOOLS)
            st.session_state.api_messages = updated_messages
            st.markdown(answer)
            st.session_state.messages.append({"role": "assistant", "content": answer})
        except Exception as error:
            st.error(f"Unable to process your request: {error}")
