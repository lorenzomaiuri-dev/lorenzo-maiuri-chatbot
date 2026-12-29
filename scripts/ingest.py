#!/usr/bin/env python3
"""
Syncs the Firestore vector collections with case_studies.json and projects.json.

Runs after every deploy (.github/workflows/deploy.yml). Only new or changed texts are
embedded, and documents that are no longer in the data are deleted.

Prerequisites, to run it by hand:
  1. Run `terraform apply` (creates the Firestore database)
  2. Create vector indexes (one-time, see below)
  3. Set GEMINI_API_KEY and GCP_PROJECT_ID in .env

Create vector indexes before first run:
    gcloud alpha firestore indexes composite create \
      --project=$GCP_PROJECT_ID \
      --collection-group=case_study_embeddings \
      --query-scope=COLLECTION \
      --field-config field-path=embedding,vector-config='{"dimension":"768","flat":"{}"}'

    gcloud alpha firestore indexes composite create \
      --project=$GCP_PROJECT_ID \
      --collection-group=project_embeddings \
      --query-scope=COLLECTION \
      --field-config field-path=embedding,vector-config='{"dimension":"768","flat":"{}"}'

Usage:
    uv run scripts/ingest.py
"""

import json
import logging
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import httpx
from dotenv import load_dotenv
from google.cloud.firestore import Client
from google.cloud.firestore_v1.vector import Vector

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).parent.parent / "data"
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GCP_PROJECT_ID = os.getenv("GCP_PROJECT_ID")
GEMINI_EMBEDDING_MODEL = os.getenv("GEMINI_EMBEDDING_MODEL", "gemini-embedding-2")

if not GEMINI_API_KEY:
    raise SystemExit("GEMINI_API_KEY is required")


EMBEDDING_DIMENSIONS = 768
MAX_ATTEMPTS = 5


def embed_text(text: str) -> list[float]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_EMBEDDING_MODEL}:embedContent"
    payload = {
        "model": f"models/{GEMINI_EMBEDDING_MODEL}",
        "content": {"parts": [{"text": text}]},
        "outputDimensionality": EMBEDDING_DIMENSIONS,
    }

    for attempt in range(1, MAX_ATTEMPTS + 1):
        resp = httpx.post(
            url,
            headers={"x-goog-api-key": GEMINI_API_KEY or ""},
            json=payload,
            timeout=15.0,
        )
        if attempt == MAX_ATTEMPTS or (resp.status_code != 429 and resp.status_code < 500):
            break
        time.sleep(2**attempt * 2)  # 4, 8, 16, 32 seconds

    resp.raise_for_status()
    return resp.json()["embedding"]["values"]


def case_study_documents() -> dict[str, dict]:
    documents = {}
    for study in json.loads((DATA_DIR / "case_studies.json").read_text()):
        slug = study["slug"]
        title = study["title"]
        sections: dict[str, str] = {
            "challenge": study.get("challenge", ""),
            "approach": study.get("approach", ""),
            "results": study.get("results", ""),
            "retrospective": study.get("retrospective", ""),
        }
        for i, decision in enumerate(study.get("decisions", [])):
            sections[f"decision_{i}"] = decision

        for section, text in sections.items():
            if text:
                documents[f"{slug}__{section}"] = {
                    "slug": slug,
                    "section": section,
                    "title": title,
                    "content": f"{title} — {section}: {text}",
                }
    return documents


def project_documents() -> dict[str, dict]:
    documents = {}
    for project in json.loads((DATA_DIR / "projects.json").read_text()):
        tech = ", ".join(project.get("technologies", []))
        documents[project["slug"]] = {
            "slug": project["slug"],
            "title": project["title"],
            "category": project.get("category", ""),
            "type": project.get("type", ""),
            "status": project.get("status", ""),
            "content": f"{project['title']}: {project.get('description', '')} Technologies: {tech}",
        }
    return documents


def is_current(stored: dict | None, wanted: dict) -> bool:
    """True if the stored document has the same fields, embedded with the current settings."""
    if stored is None or len(stored.get("embedding") or []) != EMBEDDING_DIMENSIONS:
        return False
    return {k: v for k, v in stored.items() if k != "embedding"} == wanted


def sync_collection(db: Client, name: str, documents: dict[str, dict]) -> None:
    collection = db.collection(name)
    stored = {doc.id: doc.to_dict() for doc in collection.stream()}
    written = 0

    for doc_id, fields in documents.items():
        wanted = {**fields, "model": GEMINI_EMBEDDING_MODEL}
        if is_current(stored.get(doc_id), wanted):
            continue
        embedding = embed_text(fields["content"])
        collection.document(doc_id).set({**wanted, "embedding": Vector(embedding)})
        written += 1

    stale = stored.keys() - documents.keys()
    for doc_id in stale:
        collection.document(doc_id).delete()

    logger.info(
        "%s: %d written, %d unchanged, %d deleted",
        name,
        written,
        len(documents) - written,
        len(stale),
    )


def main() -> None:
    db = Client(project=GCP_PROJECT_ID or None)
    logger.info("Connected to Firestore project: %s", GCP_PROJECT_ID or "(default ADC)")
    sync_collection(db, "case_study_embeddings", case_study_documents())
    sync_collection(db, "project_embeddings", project_documents())
    logger.info("Ingest complete.")


if __name__ == "__main__":
    main()
