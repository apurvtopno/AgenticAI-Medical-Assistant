# 📅 AI Medical Assistant Chatbot — RAG-based Application

![Medical Assistant Thumbnail](./assets/medicalAssistant.png)

> 🎥 **Watch the full project walkthrough:** [YouTube Video](https://youtu.be/BOhKnkrr4Yc)
>
> 🗂️ **Architecture PDF:** [View Architecture](./assets/MedicalAssistant.pdf)

---

## 🧠 Project Overview

This application is a **Medical Domain Chatbot** built using **Retrieval-Augmented Generation (RAG)**. It allows users to upload their own medical documents (e.g., textbooks, reports), and the system intelligently answers queries by retrieving the most relevant content before generating a final response.

---

## 🎓 What is RAG?

**RAG (Retrieval-Augmented Generation)** enhances language models by supplying relevant external context from a knowledge base, preventing hallucinations and improving accuracy, especially for factual or specialized domains like **medicine**.

---

## 🔄 Architecture

```
User Input
   ↓
Query Embedding → Pinecone Vector DB ← Embedded Chunks ← Chunking ← Document Loader + OCR
   ↓
Retrieved Docs
   ↓
     RAG Chain (Groq + LangChain)
   ↓
LLM-generated Answer
```

For a detailed view, refer to the **[MedicalAssistant.pdf](./assets/MedicalAssistant.pdf)**

---

## 📚 Features

- Upload medical documents (PDF, PNG, JPG, JPEG, TXT, CSV, DOCX)
- Auto-extracts text (OCR for images/scanned PDFs) and splits into semantic chunks
- Embeds using HuggingFace sentence-transformers (all-MiniLM-L6-v2)
- Stores vectors in **Pinecone DB**
- Uses **Groq's Llama 3.3 70B** via LangChain
- FastAPI backend with endpoints for file upload and Q\&A
- Optional local doctor referral search (OpenStreetMap + Tavily)

---

## 🌐 Tech Stack

| Component  | Tech Used                  |
| ---------- | -------------------------- |
| LLM        | Groq API (Llama 3.3 70B)   |
| Embeddings | HuggingFace (all-MiniLM-L6-v2) |
| Vector DB  | Pinecone                   |
| Framework  | LangChain                  |
| Backend    | FastAPI                    |
| Deployment | Render                     |

---

## 📚 API Endpoints

```http
POST /upload/ --- Upload one or more documents (form field: `files`)

POST /ask/ --- Ask a question --- Form field: `question`

```

---

## 📁 Folder Structure

```
├── assets/
│   ├── DIABETES.pdf
│   ├── MedicalAssistant.pdf
│   └── medicalAssistant.png
├── client/
│   ├── app.py
│   ├── components/
│   ├── utils/
│   └── requirements.txt
└── server/
    ├── agent/
    ├── middlewares/
    ├── modules/
    ├── routes/
    ├── tools/
    ├── uploaded_docs/
    ├── logger.py
    ├── main.py
    └── requirements.txt
```

---

## ⚡ Quick Setup

### 📋 Prerequisites

Before you begin, ensure you have the following installed:
- **Python 3.11+** ([Download](https://www.python.org/downloads/))
- **pip** (comes with Python)
- **uv** (fast Python package manager): `pip install uv`
- **Git** ([Download](https://git-scm.com/))

#### Optional (for OCR support):
- **Tesseract OCR** ([Installation Guide](https://github.com/UB-Mannheim/tesseract/wiki))
- **Poppler** ([Installation Guide](https://github.com/oschwartz10612/poppler-windows/releases/))

---

### 🔑 API Keys Required

You'll need to sign up for these services (most offer free tiers):

1. **Groq API Key** → [https://console.groq.com/keys](https://console.groq.com/keys)
2. **Pinecone API Key** → [https://app.pinecone.io](https://app.pinecone.io)
3. **Tavily API Key** (optional, for doctor search) → [https://tavily.com](https://tavily.com)

---

### 🚀 Installation Steps

#### **Step 1: Clone the Repository**
```bash
git clone https://github.com/apurvtopno/medicalAssistant.git
cd medicalAssistant
```

#### **Step 2: Setup Server**
```bash
cd server

# Create virtual environment
uv venv
# Activate it:
# Windows:
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate

# Install dependencies
uv pip install -r requirements.txt
```

#### **Step 3: Configure Environment Variables**

Create a `.env` file in the `server/` directory:

```env
# Required
GROQ_API_KEY=your_groq_api_key_here
PINECONE_API_KEY=your_pinecone_api_key_here

# Optional
PINECONE_INDEX_NAME=medicalindex-final
TAVILY_API_KEY=your_tavily_api_key_here

# Optional: Doctor referral location (for local search)
USER_LOCATION=San Francisco
USER_LATITUDE=37.7749
USER_LONGITUDE=-122.4194
```

**⚠️ Never commit `.env` files to GitHub** — they contain sensitive credentials!

#### **Step 4: Run the Backend Server**
```bash
# From server/ directory
uvicorn main:app --reload --port 8000
```

Server will be available at: `http://localhost:8000`

---

#### **Step 5: Setup Client (in a new terminal)**
```bash
cd client

# Create virtual environment
uv venv
# Activate it:
# Windows:
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate

# Install dependencies
uv pip install -r requirements.txt
```

#### **Step 6: Configure Client (if needed)**

Check `client/config.py` and update the backend URL if running on a different host:
```python
BACKEND_URL = "http://localhost:8000"  # Change if needed
```

#### **Step 7: Run the Frontend**
```bash
# From client/ directory
streamlit run app.py
```

Frontend will be available at: `http://localhost:8501`

---

### ✅ Verify Setup

Once everything is running:

1. **Server is working**: Visit `http://localhost:8000/docs` (FastAPI Swagger UI)
2. **Client is working**: Visit `http://localhost:8501` (Streamlit UI)
3. **Upload a document** and ask a question to test the full pipeline

---

### 📦 Optional: OCR Setup (for Scanned PDFs)

If you need to process scanned PDFs with OCR:

**Windows:**
```bash
# Using Chocolatey (if installed):
choco install tesseract poppler

# Or download manually from:
# - Tesseract: https://github.com/UB-Mannheim/tesseract/wiki
# - Poppler: https://github.com/oschwartz10612/poppler-windows/releases
```

**macOS:**
```bash
brew install tesseract poppler
```

**Linux:**
```bash
sudo apt-get install tesseract-ocr poppler-utils
```

Then update the Tesseract path in `server/tools/document_ingestion_tool.py` if needed.

---

### 🐛 Troubleshooting

| Issue | Solution |
|-------|----------|
| `ModuleNotFoundError` | Run `uv pip install -r requirements.txt` again |
| `GROQ_API_KEY not found` | Create `.env` file in `server/` with your keys |
| `Pinecone connection error` | Verify API key and index name in `.env` |
| `Port 8000/8501 already in use` | Change port: `uvicorn main:app --port 8001` |
| `Tesseract not found` | Install OCR dependencies (see Optional section) |

---

### 📞 Need Help?

- Check the [Architecture PDF](./assets/MedicalAssistant.pdf)
- Watch the [Project Walkthrough](https://youtu.be/BOhKnkrr4Yc)
- Review the [Documentation Index](./DOCUMENTATION_INDEX.md)

---

## 🌐 Deployment

- Hosted on [Render](https://render.com)
- Configure `start command` as:

  ```bash
  uvicorn main:app --host 0.0.0.0 --port 10000
  ```

---

## 🌟 Credits

- Built by Apurv Topno
- Inspired by LangChain, Groq, Pinecone, and FastAPI ecosystems

---

## 🎉 License

This project is licensed under the MIT License.
