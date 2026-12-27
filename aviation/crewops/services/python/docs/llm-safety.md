<!-- Author: Animesh Kumar Dubey -->
# LLM safety: OWASP Top 10 for Agentic Applications, checked against CrewOps

CrewOps uses a language model in two places, and in both it only turns text into data:

- **notam-service** asks the model to read one NOTAM and return a JSON object (`crewops.notam`).
- **briefing-service** asks the model to write a short briefing from a JSON fact sheet (`crewops.briefing`).

The model has no tools, no memory between calls, no credentials and no way to change anything. Every answer is
checked by code before anyone sees it, and a person reviews whatever fails a check.

The list below follows the OWASP Top 10 for Agentic Applications (genai.owasp.org, 9 December 2025). Most items
are about agents that act; they are listed so the review is complete, and marked "not applicable" with the reason.

| Item | Applies? | What the code does | Where |
|---|---|---|---|
| ASI01 Agent goal hijack (prompt injection through NOTAM text or facts) | Yes | NOTAM text goes only in the user message, between `<<<` and `>>>`; the system prompt is a fixed, versioned string. The answer must match a strict JSON Schema (`response_format` json_schema, `additionalProperties: false`), is parsed with `json.loads` only, and must pass Pydantic (`extra="forbid"`) and text checks: the NOTAM id, the item A airport, the type, the runway or taxiway that is closed, items B and C, the EST flag and the capacity table must all match the raw text, a NOTAM with daily hours always goes to a person, and confidence must reach CONFIDENCE_MIN. Anything else goes to the human review queue and is not published. A briefing must pass the grounding check (every number, time, flight, airport and crew id must be in the fact sheet) or it is replaced by the template. | `notam/prompts.py`, `notam/schema.py`, `notam/validator.py`, `notam/service.py`, `briefing/grounding.py`; test `tests/notam/test_llm_safety.py` (a model that obeys "ignore previous instructions…" still cannot add fields, change the schema or skip validation) |
| ASI02 Tool misuse and exploitation | No | The model is given no tools or functions; its output is data, never a command. | — |
| ASI03 Identity and privilege abuse | Low | The model holds no identity. The LLM API key (LLM_API_KEY) stays in the HTTP client. A NOTAM confirm or correct needs a signed-in controller, scheduler or dispatcher; the service checks the token itself and records the name in it as the reviewer. Confirm and correct accept `Idempotency-Key`, so a repeated click cannot apply twice. | `notam/llm.py`, `notam/app.py`, `common/auth.py`, `common/idempotency.py` |
| ASI04 Agentic supply chain | Yes | One model (Qwen2.5, Apache 2.0) at a pinned version; Python packages pinned in `pyproject.toml`; the prompt version and model id are part of the cache key, so a new prompt or model never gets old answers. Scanning the container images belongs to the CI and deployment files. | `pyproject.toml`, `notam/cache.py` |
| ASI05 Unexpected code execution | No | Model output is never executed, evaluated or used as a template; briefings are stored and shown as plain text. | `notam/llm.py` (`parse_json`) |
| ASI06 Memory and context poisoning | Low | There is no agent memory. The Redis cache stores a parse per normalised text, prompt version and model id; a cached answer is validated again on every use, so a bad cached answer still goes to review. | `notam/cache.py`, `notam/service.py` |
| ASI07 Insecure inter-agent communication | No | There are no agents talking to each other. Services exchange events that are checked against JSON Schemas on publish. | `common/bus.py`, `common/contracts.py` |
| ASI08 Cascading failures | Yes | Every LLM call goes through retry (full jitter), a circuit breaker, a bulkhead and a timeout. An open breaker or full bulkhead fails at once: NOTAMs go to review, briefings use the template. Redis and MongoDB sit behind their own breakers. Risk-engine and recovery-solver shed low-priority reads first under overload and never shed a solve request; any service can limit callers (RateLimit headers). Toxiproxy tests cut and slow Redis, MongoDB and the LLM and check both the degraded mode and the recovery. | `common/resilience.py`, `common/http_guards.py`, `tests/failure/test_toxiproxy.py` |
| ASI09 Human-agent trust exploitation | Yes | The model's confidence is stored and shown; low-confidence NOTAMs need a person. Briefings record `grounded` and `template_fallback`. A roster change is never made from model output: the solver proposes, a controller approves, and the Java legality guard checks it. | `notam/store.py`, `briefing/service.py` |
| ASI10 Rogue agents | No | There is no autonomous loop. Each call is one bounded request (temperature 0, at most 512 tokens, a timeout). `LLM_MODEL=stand-in` switches the model off entirely. | `notam/llm.py` (`make_backend`) |

## Tracing model calls (OpenTelemetry GenAI conventions)

Each call to the model server is one OpenTelemetry span named `chat {model}` with `gen_ai.operation.name`,
`gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.request.temperature`, `gen_ai.request.max_tokens`,
`gen_ai.output.type`, `gen_ai.response.model`, `gen_ai.response.id`, `gen_ai.response.finish_reasons`,
`gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `server.address`, `server.port` and, on failure,
`error.type` (`timeout`, `circuit_open`, `bulkhead_full` or the error class). The conventions are still marked
Development upstream, so the version is pinned (`crewops.common.genai.GENAI_SEMCONV_VERSION`, sent as the
tracer's schema URL and recorded as `crewops.genai.semconv_version`). Prompts and answers are not recorded, so
NOTAM text and fact sheets stay out of the trace store. Without the OpenTelemetry SDK the spans are no-ops.

The rule-based stand-in is not a model and gets no GenAI span.

## Left out on purpose

| Pattern | Why not here |
|---|---|
| AI gateway (Agent Router, formerly Envoy AI Gateway) | One model behind one client. A gateway earns its place with several providers or spend per tenant. The client already has retry, breaker, bulkhead and timeout. |
| InferencePool (Gateway API inference extension) | It picks between vLLM replicas by queue and cache. The default is one vLLM replica; it can be turned on in the Helm chart when there are two or more. |
| A2A and MCP | No agent calls another agent, and the model calls no tools. |
| LangGraph | There is no agent graph: each model call is one request with a fixed prompt and a validated answer. |
