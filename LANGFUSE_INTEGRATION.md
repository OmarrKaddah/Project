# Langfuse Integration

This project uses [Langfuse](https://langfuse.com) for LLM observability and tracing across all phases of the test generation pipeline.

## What's Tracked

### 🔍 **Full Pipeline Traces**
Each test generation run creates a complete trace with:
- URL being tested
- All LLM calls with prompts/responses
- Token usage and costs
- Timing for each phase

### 📊 **Phase-Level Spans**
- **Phase 1: Exploration** - DOM analysis and element selection
- **Phase 2: Design** - Test plan generation
- **Phase 3: Implementation** - Code generation
- **Phase 4: Verification** - Test execution
- **Phase 4+: AutoFix** - Automatic test repair

### 💬 **LLM Generation Details**
Every LLM call tracks:
- Model used (e.g., Qwen/Qwen3-Coder-480B-A35B-Instruct)
- Input prompts (system + user messages)
- Output responses (parsed JSON)
- Token usage (input/output/total)
- Errors and failures

## Setup

### 1. Create Langfuse Account
- Go to https://cloud.langfuse.com
- Sign up for free
- Create a new project

### 2. Get API Keys
- In Langfuse dashboard, go to **Settings** → **API Keys**
- Copy your `Secret Key` and `Public Key`

### 3. Configure Environment
Add to your `.env` file:

```env
LANGFUSE_SECRET_KEY=sk-lf-...
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_HOST=https://cloud.langfuse.com
```

### 4. Restart Backend
```bash
# Stop uvicorn (Ctrl+C)
# Restart
uvicorn backend.main:app --reload
```

## Usage

Once configured, Langfuse **automatically tracks everything**:

1. Run your test generation workflow normally
2. Visit Langfuse dashboard to see traces
3. Click on traces to drill down into:
   - Individual LLM calls
   - Token usage per phase
   - Error messages and failures
   - Timing breakdowns

## Features

### 🎯 **Debug Failed Tests**
When tests fail, trace back to see:
- What prompts were sent to the LLM
- What the LLM actually generated
- Where parsing or validation failed

### 💰 **Monitor Costs**
- Track token usage across all phases
- See which phases use the most tokens
- Optimize prompts to reduce costs

### 📈 **Compare Runs**
- Compare different URLs
- Test different models
- Evaluate prompt variations

### 🔄 **Trace Autofix Iterations**
- See how many autofix attempts were made
- Compare original vs fixed code
- Track success rate of automatic repairs

## Optional: Disable Langfuse

If you want to run without Langfuse:
- Simply remove or comment out the `LANGFUSE_*` variables in `.env`
- The system will continue to work normally without tracing

## Architecture

```
┌─────────────────────────────────────────────────┐
│            Streamlit Frontend                   │
└─────────────────────────────────────────────────┘
                     ↓
┌─────────────────────────────────────────────────┐
│      FastAPI Backend (TestingAgent)             │
│                                                 │
│  ┌─────────────────────────────────────────┐   │
│  │ @observe(name="test_generation_run")    │   │
│  │                                         │   │
│  │  Phase 1: Exploration                   │   │
│  │  Phase 2: Design                        │   │
│  │  Phase 3: Implementation                │   │
│  │  Phase 4: Verification                  │   │
│  │  Phase 4+: AutoFix                      │   │
│  └─────────────────────────────────────────┘   │
│                     ↓                           │
│  ┌─────────────────────────────────────────┐   │
│  │   HuggingFaceRouterClient               │   │
│  │   .chat_json() [tracks generations]     │   │
│  └─────────────────────────────────────────┘   │
└─────────────────────────────────────────────────┘
                     ↓
        ┌────────────────────────┐
        │  Langfuse Cloud        │
        │  (Traces & Analytics)  │
        └────────────────────────┘
```

## Implementation Details

### Trace Hierarchy
```
web_test_generation (trace)
├── test_generation_run (span)
│   ├── phase_2_design (span)
│   │   └── llm_chat_json (generation)
│   ├── phase_3_implement (span)
│   │   └── llm_chat_json (generation)
│   ├── phase_4_verify (span)
│   └── phase_4_autofix (span)
│       └── llm_chat_json (generation)
```

### Files Modified
- ✅ `requirements.txt` - Added langfuse dependency
- ✅ `backend/llm/langfuse_client.py` - Client initialization
- ✅ `backend/llm/huggingface_router.py` - Generation tracking
- ✅ `backend/agent/agent.py` - Trace and span decorators
- ✅ `.env.example` - Documentation for env vars

### Key Functions
- `get_langfuse_client()` - Singleton client with lazy initialization
- `is_langfuse_enabled()` - Check if credentials are configured
- `@observe()` - Decorator for creating spans
- `langfuse_context.generation()` - Track individual LLM calls
- `langfuse_context.update_current_trace()` - Add metadata to trace

## Troubleshooting

**Q: I see import errors**  
A: Install langfuse: `pip install langfuse>=2.0.0`

**Q: Nothing appears in Langfuse dashboard**  
A: Check that your `.env` has correct `LANGFUSE_SECRET_KEY` and `LANGFUSE_PUBLIC_KEY`

**Q: How do I disable tracing?**  
A: Remove or comment out `LANGFUSE_*` variables in `.env`

**Q: Does this work with self-hosted Langfuse?**  
A: Yes! Set `LANGFUSE_HOST` to your self-hosted URL

## Resources

- [Langfuse Documentation](https://langfuse.com/docs)
- [Python SDK Reference](https://langfuse.com/docs/sdk/python)
- [Decorators Guide](https://langfuse.com/docs/sdk/python/decorators)
