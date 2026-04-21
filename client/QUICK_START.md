# 🚀 Quick Start Guide - AI Medical Assistant UI

## 📋 Prerequisites

1. **Backend Running:**
   ```bash
   cd server
   uvicorn main:app --reload
   ```
   ✅ Should be accessible at `http://localhost:8000`

2. **Frontend Dependencies:**
   ```bash
   cd client
   pip install -r requirements.txt
   ```

---

## 🎬 LAUNCH THE UI

```bash
cd client
streamlit run app.py
```

**UI will open at:** `http://localhost:8501`

---

## 🎯 FIRST TIME SETUP

### **Step 1: Check System Status**
Look at the header - all badges should be green:
- 🟢 API Online
- 📚 RAG Enabled
- 🌐 Web Search Ready
- 💾 Memory Active

### **Step 2: Upload Documents (Optional)**
1. Go to sidebar → **Document Management**
2. Click "Choose PDF files"
3. Select medical PDFs
4. Click "⬆️ Upload to Database"
5. Wait for success message + balloons 🎈

### **Step 3: Start Chatting**
1. Type in the chat input at bottom
2. Watch the agent process your query (step-by-step)
3. See which tool was used (📚 RAG, 🌐 Web, or 🔄 Both)
4. Get verified answer with safety warnings

---

## 💡 TRY THESE QUERIES

### **RAG-Based (Document Knowledge):**
```
What is diabetes?
Explain hypertension symptoms
What causes heart disease?
```

### **Web Search (Latest Info):**
```
Latest COVID-19 treatment guidelines 2026
Recent FDA drug approvals
Current flu season updates
```

### **Follow-Up (Memory):**
```
First: "What is diabetes?"
Then: "What are its symptoms?"
Then: "How is it treated?"
```

### **Emergency Detection:**
```
I have severe chest pain and trouble breathing
My child has a high fever and stiff neck
```
*(Should trigger urgent warnings)*

---

## 🎨 UI FEATURES TO DEMO

### **1. Session Management**
- **New Session** button - Creates fresh conversation
- **Clear Chat** button - Clears current messages
- Session ID shown in sidebar

### **2. Agent Transparency**
- Watch "Agent Processing..." status
- See steps: Analyzing → Selecting → Executing → Verifying
- Tool indicator on each response

### **3. Document Tracking**
- Uploaded docs listed in sidebar
- Upload count shown
- Success animations

### **4. Export Options**
- 📄 Download as Text (formatted)
- 📋 Download as JSON (with metadata)

### **5. System Information**
- Click "ℹ️ System Information" expander
- See agent capabilities, features, stack

### **6. How Agent Works**
- Expand "🤖 How Agent Works" in sidebar
- See decision flow diagram
- Understand tool selection logic

---

## 🎭 DEMO SCRIPT (5 minutes)

### **Opening (30 sec)**
"This is an agentic AI medical assistant powered by LangGraph..."

**Point out:**
- ✅ All systems online (header badges)
- ✅ Session-based memory
- ✅ Multi-tool architecture

---

### **Demo 1: Document Upload (1 min)**
1. Click "Choose PDF files"
2. Upload sample medical PDF
3. Click "Upload to Database"
4. Show success + document list

**Talking point:**
"Documents are indexed into Pinecone vector database for RAG retrieval"

---

### **Demo 2: RAG Query (1 min)**
Ask: "What is diabetes?"

**Point out:**
1. Agent steps showing in real-time
2. 📚 RAG tool indicator
3. Verified answer with disclaimer

**Talking point:**
"Agent automatically selected RAG because of medical keywords"

---

### **Demo 3: Web Search (1 min)**
Ask: "Latest COVID-19 treatment guidelines 2026"

**Point out:**
1. 🌐 Web Search tool indicator
2. Real-time information
3. Sources from Tavily

**Talking point:**
"Agent detected time-sensitive query and used web search"

---

### **Demo 4: Conversation Memory (1 min)**
Ask: "What are its symptoms?"

**Point out:**
1. No document name mentioned
2. Agent understood "its" = diabetes
3. Used conversation memory

**Talking point:**
"SQLite-based memory enables natural follow-up questions"

---

### **Demo 5: Session Management (30 sec)**
1. Click "New Session"
2. Show previous conversation cleared
3. New session ID generated

**Talking point:**
"Each user gets isolated conversation history"

---

### **Closing (30 sec)**
**Recap:**
- ✅ Intelligent tool routing
- ✅ Conversation memory
- ✅ Answer verification
- ✅ Professional UI

**Export demo:**
- Show both export options

---

## 🐛 TROUBLESHOOTING

### **Backend not connecting:**
```bash
# Check if backend is running
curl http://localhost:8000/health

# Should return: {"status": "healthy"}
```

### **UI shows "🔴 Offline":**
- Ensure backend is running on port 8000
- Check `config.py` has correct URL
- Verify no firewall blocking

### **Upload fails:**
- Check PDF is valid
- Ensure Pinecone credentials in backend `.env`
- Check backend logs for errors

### **Chat not working:**
- Verify session_id is being sent
- Check browser console for errors
- Ensure backend `/ask/` endpoint is working

---

## 📸 SCREENSHOTS TO TAKE

For documentation/presentation:

1. **Full UI** - Show complete layout
2. **Header** - System status badges
3. **Sidebar** - Document management
4. **Chat - Processing** - Agent status steps
5. **Chat - RAG Response** - With tool indicator
6. **Chat - Web Response** - With web indicator
7. **Session Info** - Session management
8. **Export** - Download options
9. **System Info** - Expanded panel
10. **How Agent Works** - Decision flow

---

## 🎓 USER TRAINING

### **For End Users:**
1. Start with example queries
2. Show session management
3. Explain tool indicators
4. Demonstrate follow-up questions
5. Export conversation

### **For Developers:**
1. Show file structure
2. Explain component modularity
3. API integration points
4. State management
5. Customization options

---

## 🔥 ADVANCED FEATURES

### **Custom CSS:**
- Edit `app.py` lines 37-128 for styling
- Change colors, fonts, spacing
- Add new badge types

### **New Components:**
- Create new file in `components/`
- Import in `app.py`
- Call in layout section

### **API Extensions:**
- Modify `utils/api.py` for new endpoints
- Add error handling
- Add retry logic

---

## 📊 SUCCESS METRICS

**Good Demo Indicators:**
- ✅ All status badges green
- ✅ Fast response times (<5 sec)
- ✅ Correct tool selection
- ✅ Follow-up questions work
- ✅ No errors in console

---

## 🎉 YOU'RE READY!

**The UI is now:**
- ✅ Professional and polished
- ✅ Demo-ready
- ✅ User-friendly
- ✅ Feature-complete
- ✅ Production-grade

**Go impress your audience! 🚀**
