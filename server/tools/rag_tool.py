"""
RAG Tool - Reusable Retrieval-Augmented Generation Pipeline
Extracts and wraps the existing RAG logic into a clean, reusable function.
"""

import os
from typing import List
from pathlib import Path
from dotenv import load_dotenv

from langchain_core.documents import Document
from langchain_core.runnables import RunnablePassthrough
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate

from langchain_groq import ChatGroq
from langchain_community.embeddings import HuggingFaceEmbeddings

from pinecone import Pinecone

from logger import logger


# ✅ Load environment variables
env_path = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(dotenv_path=env_path)


def _extractive_fallback_summary(query: str, docs: List[Document]) -> str:
    if not docs:
        return "I could not find enough report details to explain this safely. Please upload a clearer report and try again."
    snippets = []
    for idx, doc in enumerate(docs[:3], start=1):
        text = " ".join(str(doc.page_content or "").split())
        if not text:
            continue
        snippets.append(f"{idx}. {text[:420]}")
    summary = "\n".join(snippets) if snippets else "No readable retrieved content."
    return (
        "Based on your uploaded report, here are the key findings:\n"
        f"{summary}\n\n"
        "Please consult your doctor for clinical interpretation."
    )


def rag_tool(
    query: str,
    session_id: str = "",
    upload_id: str = "",
    latest_file: str = "",
    upload_ids: list[str] | None = None,
) -> str:
    """
    Reusable RAG pipeline that takes a user query and returns the final answer.
    
    Process:
    1. Embeds the user query
    2. Retrieves relevant documents from Pinecone vector store
    3. Builds context from retrieved documents
    4. Generates answer using LLM with the context
    
    Args:
        query (str): User's question
        
    Returns:
        str: Final answer from the LLM
        
    Raises:
        Exception: If any step in the RAG pipeline fails
    """
    try:
        logger.info(
            f"RAG tool processing query: {query} | session_id={session_id} upload_id={upload_id} "
            f"upload_ids_count={len(upload_ids or [])}"
        )
        
        # ✅ 1. Initialize Pinecone
        pc = Pinecone(api_key=os.environ["PINECONE_API_KEY"])
        index_name = os.getenv("PINECONE_INDEX_NAME", "medicalindex-final")
        index = pc.Index(index_name)
        
        # ✅ 2. Initialize embedding model
        embed_model = HuggingFaceEmbeddings(
            model_name="sentence-transformers/all-MiniLM-L6-v2"
        )
        
        # ✅ 3. Embed the query
        embedded_query = embed_model.embed_query(query)
        
        # ✅ 4. Query Pinecone vector store
        metadata_filter = {}
        if session_id:
            metadata_filter["session_id"] = {"$eq": session_id}
        if upload_ids:
            cleaned_ids = [u for u in upload_ids if u]
            if cleaned_ids:
                metadata_filter["upload_id"] = {"$in": cleaned_ids}
        elif upload_id:
            metadata_filter["upload_id"] = {"$eq": upload_id}
        if latest_file:
            metadata_filter["filename"] = {"$eq": latest_file}

        logger.info(f"Pinecone retrieval filter: {metadata_filter if metadata_filter else 'NONE'}")

        query_args = {
            "vector": embedded_query,
            "top_k": 3,
            "include_metadata": True,
            "namespace": "default",
        }
        if metadata_filter:
            query_args["filter"] = metadata_filter

        res = index.query(**query_args)
        
        # ✅ 5. Convert results to LangChain documents
        docs: List[Document] = [
            Document(
                page_content=match["metadata"].get("text", ""),
                metadata=match["metadata"]
            )
            for match in res.get("matches", [])
        ]

        per_file_counts = {}
        for doc in docs:
            name = doc.metadata.get("filename", "unknown")
            per_file_counts[name] = per_file_counts.get(name, 0) + 1
        logger.info(f"Pinecone retrieved chunks per file: {per_file_counts}")

        # ✅ 🚨 ADD THIS BLOCK (NO DOC CHECK)
        if not docs:
            logger.warning(f"No documents found in vector DB for session_id={session_id} upload_id={upload_id}")
            return "⚠️ No medical documents found. Please upload PDFs first to enable document-based answers."
        
        # ✅ 6. Build context from retrieved documents
        context = "\n\n".join([doc.page_content for doc in docs])
        
        # ✅ 7. Initialize LLM
        llm = ChatGroq(
            groq_api_key=os.getenv("GROQ_API_KEY"),
            model_name="llama-3.3-70b-versatile",
            temperature=0.3
        )
        
        # ✅ 8. Create prompt template
        prompt = ChatPromptTemplate.from_template(
            "You are a helpful medical assistant.\n"
            "Answer ONLY from the provided context.\n\n"
            "Context:\n{context}\n\n"
            "Question:\n{question}"
        )
        
        # ✅ 9. Build and execute the chain
        chain = (
            {
                "context": lambda _: context,
                "question": RunnablePassthrough(),
            }
            | prompt
            | llm
            | StrOutputParser()
        )
        
        try:
            result = chain.invoke(query)
        except Exception as llm_exc:
            msg = str(llm_exc)
            if "429" in msg or "RateLimitError" in msg or "rate limit" in msg.lower():
                logger.warning("Groq rate limit encountered in rag_tool; using extractive fallback")
                return _extractive_fallback_summary(query, docs)
            raise
        
        logger.info("RAG tool query successful")
        
        return result
        
    except Exception as e:
        logger.exception("Error in RAG tool")
        raise
