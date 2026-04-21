import requests
from config import API_URL
import mimetypes
import json


def upload_pdfs_api(files, session_id=None):
    """
    Upload medical files to the backend for indexing.
    
    Args:
        files: List of uploaded file objects
        
    Returns:
        Response object from the API
    """
    files_payload = []
    for f in files:
        mime_type = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
        files_payload.append(("files", (f.name, f.read(), mime_type)))
    payload = {}
    if session_id:
        payload["session_id"] = session_id
    return requests.post(f"{API_URL}/upload/", files=files_payload, data=payload)


def ask_question(
    question,
    session_id=None,
    latest_upload_id=None,
    latest_file_name=None,
    uploaded_files=None,
    user_location=None,
    user_lat=None,
    user_lon=None,
):
    """
    Send a question to the AI agent.
    
    Args:
        question: User's question string
        session_id: Optional session ID for conversation continuity
        
    Returns:
        Response object from the API
    """
    payload = {"question": question}
    
    if session_id:
        payload["session_id"] = session_id
    if latest_upload_id:
        payload["latest_upload_id"] = latest_upload_id
    if latest_file_name:
        payload["latest_file_name"] = latest_file_name
    if uploaded_files:
        payload["uploaded_files_json"] = json.dumps(uploaded_files)
    if user_location:
        payload["user_location"] = user_location
    if user_lat is not None:
        payload["user_lat"] = str(user_lat)
    if user_lon is not None:
        payload["user_lon"] = str(user_lon)
    
    return requests.post(
        f"{API_URL}/ask/",
        data=payload
    )
