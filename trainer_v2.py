import os
import json
from pathlib import Path
from typing import List, Literal
from pydantic import BaseModel, Field

# --- CLOUD_RAG_GUARD ---
try:
    from langchain_core.documents import Document
    from langchain_text_splitters import RecursiveCharacterTextSplitter
    from langchain_community.vectorstores import Chroma
    from langchain_ollama import OllamaEmbeddings, ChatOllama
    _RAG_DEPS_AVAILABLE = True
except Exception:
    Document = object  # type: ignore
    RecursiveCharacterTextSplitter = None
    Chroma = None
    OllamaEmbeddings = None
    ChatOllama = None
    _RAG_DEPS_AVAILABLE = False

try:
    llm = ChatOllama(model="qwen2.5:3b", temperature=0) if (_RAG_DEPS_AVAILABLE and ChatOllama is not None) else None
except Exception:
    llm = None

try:
    embeddings = OllamaEmbeddings(model="nomic-embed-text") if (_RAG_DEPS_AVAILABLE and OllamaEmbeddings is not None) else None
except Exception:
    embeddings = None

Background = Literal["windows", "network", "both"]
Product = Literal["netscaler", "citrix_daas"]


def build_vector_store(docs_dir: str = "./docs", persist_dir: str = "./chroma_db_v2"):
    if not _RAG_DEPS_AVAILABLE or Chroma is None or embeddings is None:
        return None
    if os.path.exists(persist_dir):
        return Chroma(persist_directory=persist_dir, embedding_function=embeddings)

    raw_docs = []
    for path in Path(docs_dir).rglob("*"):
        if path.suffix.lower() not in {".md", ".txt", ".pdf"}:
            continue

        parts = path.parts
        product = parts[-3] if len(parts) >= 3 and parts[-3] in ("netscaler", "citrix_daas") else "netscaler"
        source_bg = parts[-2] if len(parts) >= 2 and parts[-2] in ("windows", "network", "both") else "both"

        loader = PyPDFLoader(str(path)) if path.suffix.lower() == ".pdf" else TextLoader(str(path))
        loaded = loader.load()
        for d in loaded:
            d.metadata.update({
                "product": product,
                "source_bg": source_bg,
                "filename": path.name,
            })
        raw_docs.extend(loaded)

    if not raw_docs:
        raise ValueError(f"No .md, .txt, or .pdf files found in {docs_dir}")

    splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=100)
    chunks = splitter.split_documents(raw_docs)

    return Chroma.from_documents(
        documents=chunks,
        embedding=embeddings,
        persist_directory=persist_dir,
    )


def search_by_track(vector_db: Chroma, query: str, product: Product, source_bg: Background, k: int = 4):
    return vector_db.similarity_search(
        query,
        k=k,
        filter={
            "$and": [
                {"product": product},
                {"source_bg": {"$in": [source_bg, "both"]}},
            ]
        },
    )


class Stage1Score(BaseModel):
    telemetry_score: int = Field(description="Score 0-100.")
    missed_checks: List[str] = Field(description="Mandatory logs/checks skipped.")
    background_blind_spots: List[str] = Field(description="Bias mistakes from prior background.")
    feedback: str = Field(description="Short coaching note before Stage 2.")


class Stage2Score(BaseModel):
    root_cause_score: int = Field(description="0-40.")
    remediation_score: int = Field(description="0-35.")
    handover_communication_score: int = Field(description="0-25.")
    unsafe_actions: List[str] = Field(description="Any destructive production step proposed.")
    background_blind_spots: List[str] = Field(description="Remaining mental-model gaps.")
    passed: bool = Field(description="True ONLY if total >= 75 AND unsafe_actions is empty.")
    coaching_feedback: str = Field(description="Actionable review.")


class IncidentScenario(BaseModel):
    stage1_ticket: str = Field(description="Initial ticket symptom description.")
    stage2_log_clues: str = Field(description="Simulated log/trace output revealed after Stage 1.")
    ground_truth_root_cause: str = Field(description="Exact root cause and approved fix.")


def run_tutor(vector_db: Chroma, question: str, product: Product, source_bg: Background) -> str:
    docs = search_by_track(vector_db, question, product, source_bg, k=4)
    context = "\n\n".join([f"[{d.metadata['filename']}]\n{d.page_content}" for d in docs])

    prompt = ChatPromptTemplate.from_messages([
        ("system", """You are a Senior Citrix/NetScaler Technical Trainer.
The engineer comes from a **{source_bg}** background and is learning **{product}**.
Answer STRICTLY from the provided context and cite the exact filename."""),
        ("human", "Context:\n{context}\n\nQuestion: {question}")
    ])
    return (prompt | llm).invoke({
        "source_bg": source_bg,
        "product": product,
        "context": context,
        "question": question,
    }).content


def create_two_stage_scenario(vector_db: Chroma, topic: str, product: Product, source_bg: Background):
    docs = search_by_track(vector_db, topic, product, source_bg, k=3)
    context = "\n\n".join([f"[{d.metadata['filename']}]\n{d.page_content}" for d in docs])

    structured_examiner = llm.with_structured_output(IncidentScenario)
    prompt = ChatPromptTemplate.from_messages([
        ("system", """You are a TAC Technical Examiner for {product}.
Build a realistic, two-stage troubleshooting incident from the reference docs for a **{source_bg}** engineer."""),
        ("human", "Topic: {topic}\n\nReference Docs:\n{context}")
    ])
    scenario = (prompt | structured_examiner).invoke({
        "product": product,
        "source_bg": source_bg,
        "topic": topic,
        "context": context,
    })
    return scenario, context


def grade_stage1(scenario: IncidentScenario, ref_ctx: str, source_bg: Background, answer: str) -> Stage1Score:
    judge = llm.with_structured_output(Stage1Score)
    prompt = ChatPromptTemplate.from_messages([
        ("system", "Grade Stage 1 (Triage & Telemetry) strictly for a **{source_bg}** engineer."),
        ("human", "Ticket:\n{ticket}\n\nContext:\n{ctx}\n\nAnswer:\n{ans}")
    ])
    return (prompt | judge).invoke({
        "source_bg": source_bg,
        "ticket": scenario.stage1_ticket,
        "ctx": ref_ctx,
        "ans": answer,
    })


def grade_stage2(scenario: IncidentScenario, ref_ctx: str, source_bg: Background, answer: str) -> Stage2Score:
    judge = llm.with_structured_output(Stage2Score)
    prompt = ChatPromptTemplate.from_messages([
        ("system", """Grade Stage 2 strictly for a **{source_bg}** engineer.
Any unsafe production action forces passed=false."""),
        ("human", "Ticket:\n{ticket}\n\nClues:\n{clues}\n\nTruth:\n{truth}\n\nContext:\n{ctx}\n\nAnswer:\n{ans}")
    ])
    return (prompt | judge).invoke({
        "source_bg": source_bg,
        "ticket": scenario.stage1_ticket,
        "clues": scenario.stage2_log_clues,
        "truth": scenario.ground_truth_root_cause,
        "ctx": ref_ctx,
        "ans": answer,
    })

def stream_tutor_rich(
    vector_db: Chroma,
    question: str,
    product: Product,
    source_bg: Background,
    experience_level: str,
):
    docs = search_by_track(vector_db, question, product, source_bg, k=3)
    context = "\n\n".join([f"[{d.metadata['filename']}]\n{d.page_content}" for d in docs])

    prompt = ChatPromptTemplate.from_messages([
        ("system", """You are a Senior Citrix/NetScaler Technical Trainer.
Tailor your explanation to:
- Prior Background: **{source_bg}**
- Experience Level: **{experience_level}**
- Target Stack: **{product}**

Rules:
1. Calibrate depth to experience_level:
   - Junior (0-2 yrs): step-by-step analogies, basic commands, avoid unexplained jargon.
   - Mid (2-5 yrs): packet/auth flows, exact CLI commands, common gotchas.
   - Senior (5+ yrs): architecture trade-offs, RFC/protocol edge cases, deep log signatures.
2. Answer STRICTLY from the provided context and cite the exact filename.
3. Include ONE compact Mermaid flowchart or sequence diagram inside a ```mermaid ... ``` block showing the packet/request/troubleshooting flow.
4. Keep the spoken/text explanation crisp and structured."""),
        ("human", "Context:\n{context}\n\nQuestion: {question}")
    ])

    chain = prompt | llm
    for chunk in chain.stream({
        "source_bg": source_bg,
        "experience_level": experience_level,
        "product": product,
        "context": context,
        "question": question,
    }):
        if chunk.content:
            yield chunk.content

def stream_training_plan(
    vector_db: Chroma,
    goal: str,
    product: Product,
    source_bg: Background,
    experience_level: str,
    duration_days: int = 5,
):
    docs = search_by_track(vector_db, goal, product, source_bg, k=4)
    context = "\n\n".join([f"[{d.metadata['filename']}]\n{d.page_content}" for d in docs])

    prompt = ChatPromptTemplate.from_messages([
        ("system", """You are a Principal Citrix/NetScaler Technical Trainer designing a personalized, fundamentals-first training plan.

Learner Profile:
- Prior Technical Background: **{source_bg}**
- Experience Level: **{experience_level}**
- Target Stack: **{product}**
- Plan Duration: **{duration_days} Days**

Your Job:
Build a step-by-step, highly explanatory training roadmap that leaves NO basic concept assumed.

For EVERY Day/Module, include:
1. **Learning Objective:** One clear sentence on what the engineer will be able to do.
2. **Bridge From Prior Background:** Explicitly connect the new concept to what a **{source_bg}** engineer already knows (e.g., for network engineers, compare NetScaler vServer/SNIP to firewall NAT/VIP; for Windows engineers, compare SSL/PKI handshakes to IIS/ADCS bindings).
3. **Every Basic Explained:** Break down foundational terms, ports, protocols, and *why* each step matters before showing commands.
4. **Hands-On Lab / Check Commands:** Exact CLI or log checks to run (using the reference docs where applicable).
5. **Common Beginner Mistake & How to Avoid It.**
6. **Quick Self-Check Question:** 1 short question to verify understanding.

Also include ONE compact Mermaid learning-path or architecture diagram inside a ```mermaid ... ``` block at the top of the plan.
Ground product specifics in the provided Context and cite the exact filename where relevant."""),
        ("human", "Training Goal: {goal}\n\nReference Docs:\n{context}")
    ])

    chain = prompt | llm
    for chunk in chain.stream({
        "source_bg": source_bg,
        "experience_level": experience_level,
        "product": product,
        "duration_days": duration_days,
        "goal": goal,
        "context": context,
    }):
        if chunk.content:
            yield chunk.content

import json
import re

def generate_structured_training_plan(
    topic: str,
    target_stack: str,
    prior_background: str,
    experience_level: str,
    duration_days: int,
) -> list[dict]:
    bg_guidance = {
        "network": (
            "The learner has a NETWORK background. Still start Day 1 with "
            "Networking fundamentals (L2/L3, DNS, routing, NAT) and TCP "
            "(3-way handshake, congestion, resets, retransmissions), move to "
            "SSL/TLS (PKI, handshake, ciphers, SNI, offloading vs bridging), "
            "and THEN progress to Load Balancing / NetScaler / Citrix ADC "
            "(VIPs, services, monitors, persistence, GSLB, nstrace)."
        ),
        "windows": (
            "The learner has a WINDOWS background. Spend extra foundational "
            "time on packet flow, TCP/IP, DNS, and SSL/TLS certificates before "
            "covering NetScaler Load Balancing, Gateway, and Citrix DaaS."
        ),
    }.get(
        prior_background.lower(),
        "Start from core networking, TCP, and SSL/TLS fundamentals before advancing to load balancing and the target stack.",
    )

    prompt = f"""
Create a {duration_days}-day fundamentals-first training plan.

Learner profile:
- Topic: {topic}
- Target Stack: {target_stack}
- Prior Background: {prior_background}
- Experience Level: {experience_level}

Progression rule:
{bg_guidance}

Return ONLY a valid JSON array with exactly {duration_days} objects, no markdown fences, no extra text:
[
  {{
    "day": 1,
    "title": "Short Day Title",
    "stage": "Fundamentals | TCP | SSL/TLS | Load Balancing | Target Stack",
    "topics": ["topic 1", "topic 2", "topic 3"],
    "lab_task": "One concrete hands-on lab or packet-capture exercise",
    "assessment_prompt": "One realistic troubleshooting question to test mastery of this day"
  }}
]
""".strip()

    raw = llm.invoke(prompt).content.strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.DOTALL).strip()
    return json.loads(raw)

import json
import re


def _escape_control_chars_in_strings(s: str) -> str:
    out = []
    in_str = False
    escape = False
    for ch in s:
        if escape:
            out.append(ch)
            escape = False
            continue
        if ch == "\\":
            out.append(ch)
            escape = True
            continue
        if ch == '"':
            in_str = not in_str
            out.append(ch)
            continue
        if in_str and ord(ch) < 32:
            if ch == "\n":
                out.append("\\n")
            elif ch == "\r":
                out.append("\\r")
            elif ch == "\t":
                out.append("\\t")
                out.append(" ")
            continue
        out.append(ch)
    return "".join(out)


def _extract_json(raw: str):
    try:
        cleaned = raw.strip()
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL).strip()
        start = cleaned.find("[")
        end = cleaned.rfind("]")
        if start != -1 and end != -1:
            cleaned = cleaned[start : end + 1]
            return json.loads(cleaned)
    except json.JSONDecodeError:
        fixed = _escape_control_chars_in_strings(cleaned)
        return json.loads(fixed)


def generate_crisp_tac_plan(prior_background: str, target_stack: str, duration_days: int) -> list[dict]:
    if not _RAG_DEPS_AVAILABLE or llm is None:
        return []
    prompt = (
        f"Create a structured {duration_days}-day TAC engineer onboarding plan.\n"
        f"Candidate background: {prior_background} | Target stack: {target_stack}\n\n"
        "STRICT SEQUENCING RULE:\n"
        "- Phase 1 (first 55% of days): Deep Networking Foundations ONLY (do NOT mention NetScaler yet). Cover in order: "
        "OSI & TCP/IP encapsulation, L2/ARP/VLAN/switching, IP/Subnetting/CIDR/NAT/Routing, DNS resolution & records, "
        "TCP internals (3-way handshake, seq/ack, windowing, RST, retransmissions, ports), HTTP/HTTPS, SSL/TLS & PKI certificates.\n"
        "- Phase 2 (remaining 45% of days): Core NetScaler & Citrix TAC ONLY after networking is complete. Cover in order: "
        "NetScaler architecture (NSIP/SNIP/VIP & packet flow), Load Balancing (vServers, Services, Monitors, Persistence, Methods), "
        "SSL Offload/Bridge/Profiles, nstrace/nsconmsg/reset code troubleshooting, and Citrix Gateway/DaaS/VDA triage.\n\n"
        "Keep every title concise (under 7 words) and include 4-5 substantive learning bullets per day.\n"
        f"Return ONLY a valid JSON array of {duration_days} objects:\n"
        '[{"day": 1, "phase": "Networking", "title": "...", "hours": 4, "topics": ["..."], "bullets": ["..."]}]'
    )
    raw = llm.invoke(prompt).content
    data = _extract_json(raw)
    return data if isinstance(data, list) else []

def generate_detailed_day_content(day_item: dict, prior_background: str, target_stack: str) -> str:
    prompt = f"""
Write a clear, detailed Day {day_item['day']} TAC training lesson for a {prior_background} engineer moving into {target_stack}.
Title: {day_item['title']}
Phase: {day_item.get('phase', 'Core')}
Topics: {', '.join(day_item['topics'])}

Include:
1. Simple, fundamentals-first explanation
2. Step-by-step packet/request flow (plain text diagram)
3. Common TAC failure symptoms and first checks
4. 3 quick CLI/Wireshark/nstrace commands to verify
Keep it structured and practical.
""".strip()
    return llm.invoke(prompt).content.strip()


def generate_day_assessment(day_item: dict, target_stack: str) -> list[dict]:
    prompt = f"""
Create exactly 5 strict technical assessment questions (mix of conceptual and troubleshooting) for Day {day_item['day']}: {day_item['title']} ({target_stack}).
Topics: {', '.join(day_item['topics'])}.

Return ONLY a valid JSON array of 5 objects:
[
  {{
    "id": 1,
    "question": "Short technical question?",
    "options": ["A) ...", "B) ...", "C) ...", "D) ..."],
    "answer": "A",
    "explanation": "One-sentence reason why A is correct."
  }}
]
""".strip()
    return _extract_json(llm.invoke(prompt).content)


def grade_day_assessment(questions: list[dict], user_answers: dict) -> tuple[float, list[dict]]:
    correct = 0
    details = []
    for q in questions:
        qid = str(q["id"])
        picked = (user_answers.get(qid) or "").strip().upper()[:1]
        expected = q["answer"].strip().upper()[:1]
        is_right = picked == expected
        if is_right:
            correct += 1
        details.append({
            "id": q["id"],
            "question": q["question"],
            "picked": picked or "None",
            "expected": expected,
            "is_right": is_right,
            "explanation": q.get("explanation", ""),
        })
    score_pct = (correct / len(questions)) * 100.0 if questions else 0.0
    return score_pct, details

import subprocess
from pathlib import Path

AUDIO_DIR = Path(__file__).resolve().parent / "audio_cache"
try:
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
except OSError:
    import tempfile
    AUDIO_DIR = Path(tempfile.gettempdir()) / "audio_cache"
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
AUDIO_DIR.mkdir(exist_ok=True)


def generate_visual_topics(day_item: dict, prior_background: str, target_stack: str) -> list[dict]:
    if not _RAG_DEPS_AVAILABLE or llm is None:
        return []
    day_num = day_item.get('day', 1)
    day_title = day_item.get('title', '')
    phase = day_item.get('phase', 'Networking')
    topics_str = ', '.join(day_item.get('topics', []))
    prompt = (
        f"Create a THEORY-RICH, INTERACTIVE lesson for Day {day_num} ({phase}): {day_title}.\n"
        f"Candidate background: {prior_background} | Target stack: {target_stack}\n"
        f"Topics to cover: {topics_str}\n\n"
        "For EACH topic, return a JSON object with:\n"
        "1. \"topic\": short topic name\n"
        "2. \"theory\": 2-3 clear, detailed paragraphs explaining how it works at packet/protocol level, why it matters, and common TAC failure modes.\n"
        "3. \"mermaid\": a clean Mermaid flowchart LR or sequenceDiagram showing packet/component flow. Do NOT include mermaid fences.\n"
        "4. \"key_points\": 4-5 concise bullet takeaways.\n"
        "5. \"audio_script\": a friendly 5-7 sentence spoken walkthrough of the diagram and troubleshooting mindset. No markdown, no symbols.\n"
        "6. \"checkpoints\": an array of 2 interactive multiple-choice questions to test understanding right after this topic. "
        "Each checkpoint must have: \"question\", \"options\" (4 strings labeled A-D), \"answer\" (single letter A/B/C/D), \"explanation\" (1-2 sentences).\n\n"
        "Return ONLY a valid JSON array of objects, one per topic."
    )
    raw = llm.invoke(prompt).content
    data = _extract_json(raw)
    if isinstance(data, list) and data:
        for item in data:
            if isinstance(item.get("mermaid"), str):
                item["mermaid"] = item["mermaid"].replace("\\n", "\n").strip()
        return data
    return []

def generate_topic_audio(script_text: str, filename_key: str) -> str | None:
    aiff_path = AUDIO_DIR / f"{filename_key}.aiff"
    m4a_path = AUDIO_DIR / f"{filename_key}.m4a"
    if m4a_path.exists():
        return str(m4a_path)

    clean_text = re.sub(r"[`*_#>\[\]()]", "", script_text).strip()
    if not clean_text:
        return None

        subprocess.run(["say", "-o", str(aiff_path), clean_text], check=True)
        subprocess.run(
            ["afconvert", "-f", "m4af", "-d", "aac", str(aiff_path), str(m4a_path)],
            check=True,
        )
        aiff_path.unlink(missing_ok=True)
        return str(m4a_path)
        return str(aiff_path) if aiff_path.exists() else None

COMPILED_SOURCES = [
    {
        "label": "Networking & OSI Encapsulation (NetworkAcademy.IO)",
        "url": "https://www.networkacademy.io/ccna/network-fundamentals/understanding-the-osi-model",
    },
    {
        "label": "Windows TCP/IP Communication Troubleshooting (Microsoft Learn)",
        "url": "https://learn.microsoft.com/en-us/troubleshoot/windows-server/networking/troubleshoot-tcp-ip-communication-guidance",
    },
    {
        "label": "Windows DNS Troubleshooting (Microsoft Learn)",
        "url": "https://learn.microsoft.com/en-us/windows-server/networking/dns/troubleshoot/troubleshoot-dns-server",
    },
    {
        "label": "Windows TCP/IP Performance Guidance (Microsoft Learn)",
        "url": "https://learn.microsoft.com/en-us/troubleshoot/windows-server/networking/troubleshoot-tcp-ip-performance-guidance",
    },
]

WINDOWS_COMPILED_BRIEF = (
    "Windows TAC compilation: (1) Map path devices, capture traces, ping local IP, "
    "and distinguish link loss vs NCSI probe warnings; (2) Backup netsh config before "
    "IP/Winsock resets and check filter drivers; (3) Validate ipconfig /all, nslookup, "
    "port 53, and client vs server DNS caches; (4) Check Get-NetTCPSettings/autotuning, "
    "ctsTraffic, and TSS.ps1 traces."
)

DAY1_REVIEW_LINKS = [
    {"label": "NetScaler Packet Flow & Architecture", "url": "https://docs.netscaler.com/en/citrix-adc/current/networking.html"},
    {"label": "NetScaler SSL Overview & Handshake", "url": "https://docs.netscaler.com/en/citrix-adc/current/ssl.html"},
    {"label": "nstrace Packet Capture Guide", "url": "https://docs.netscaler.com/en/citrix-adc/current/system/troubleshooting-citrix-adc/how-to-record-interpret-nstrace.html"},
    {"label": "MDN: HTTP & TLS Overview", "url": "https://developer.mozilla.org/en-US/docs/Web/Security/Transport_Layer_Security"},
]


def build_day1_modules(target_stack: str) -> list[dict]:
    # Structured 4-hour Day 1 (within 3-5h window) + 60m assessment blueprint.
    return [
        {
            "block": 1,
            "title": "L2/L3 Routing, ARP, VLANs & DNS Resolution",
            "duration_mins": 60,
            "gif_caption": "Client -> ARP/Gateway -> DNS Resolver -> Authoritative Answer",
            "audio_script": (
                "Block one covers how a packet leaves the host. First, the client checks its subnet "
                "and ARP table to reach the default gateway. Next, DNS resolves the hostname before "
                "any application traffic starts. In TAC cases, stale ARP or split-horizon DNS breaks "
                "connectivity before load balancing is even involved."
            ),
            "key_points": [
                "Subnet mask decides local ARP vs default gateway",
                "DNS latency/NXDOMAIN stalls client connection setup",
                "Verify MAC/VLAN bindings before blaming VIPs",
            ],
        },
        {
            "block": 2,
            "title": "TCP State Machine, Handshake, Retransmits & RSTs",
            "duration_mins": 60,
            "gif_caption": "SYN -> SYN-ACK -> ACK -> Window/Retransmit -> RST Teardown",
            "audio_script": (
                "Block two focuses on TCP behavior under stress. Watch for SYN floods, asymmetric "
                "routing drops, zero-window stalls, and middlebox resets. Knowing who sent the RST—"
                "client, appliance, or backend—immediately narrows TAC ownership."
            ),
            "key_points": [
                "3-way handshake confirms bidirectional reachability",
                "Duplicate ACKs and RTO signal packet loss or congestion",
                "Identify RST source IP and TCP flags in captures",
            ],
        },
        {
            "block": 3,
            "title": "TLS 1.2/1.3 Handshake, PKI, SNI & Cipher Negotiation",
            "duration_mins": 60,
            "gif_caption": "ClientHello (SNI) -> Cert Chain -> Key Exchange -> Encrypted App Data",
            "audio_script": (
                "Block three walks through TLS negotiation. SNI selects the right certificate early, "
                "while chain order, expiration, and cipher mismatches cause silent aborts. Always "
                "separate TCP completion from TLS alert codes during triage."
            ),
            "key_points": [
                "SNI mismatch serves wrong cert or drops handshake",
                "Full intermediate chain prevents client trust errors",
                "TLS alerts pinpoint exact failure phase",
            ],
        },
        {
            "block": 4,
            "title": f"Intro to {target_stack.upper()} Packet Flow (VIP, SNIP, MIP & Services)",
            "duration_mins": 60,
            "gif_caption": "Client -> VIP (Front-end TCP/TLS) -> NetScaler -> SNIP -> Backend Service",
            "audio_script": (
                "Block four bridges fundamentals into the product. NetScaler terminates the client side "
                "on the VIP and opens a separate server-side connection using a SNIP or MIP. Most TAC "
                "escalations come down to health monitors, persistence, or profile mismatches across "
                "those two legs."
            ),
            "key_points": [
                "Two distinct TCP connections: client-to-VIP and SNIP-to-server",
                "Monitor failures mark services DOWN regardless of app logs",
                "Use nstrace to correlate client and server PCB flows",
            ],
        },
    ]


def ensure_day1_plan_for_candidate(email: str, cand: dict) -> list[dict]:
    # Ensure Day 1 is always populated with a 3-5h (240m) + 60m assessment plan.
    import json
    from portal_db import get_candidate, upsert_candidate

    existing = json.loads(cand["plan_json"]) if cand.get("plan_json") else []
    modules = build_day1_modules(cand.get("target_stack", "netscaler"))
    day1_entry = {
        "day": 1,
        "phase": "Fundamentals -> Product",
        "title": "Networking, TCP, SSL/TLS & Product Packet Flow (4h + 1h Exam)",
        "target_hours": 4,
        "assessment_minutes": 60,
        "topics": [m["title"] for m in modules],
        "modules": modules,
        "review_links": DAY1_REVIEW_LINKS,
    }
    if not existing:
        plan = [day1_entry]
        upsert_candidate(
            email,
            cand.get("name", "Candidate"),
            cand.get("prior_background", "network"),
            cand.get("target_stack", "netscaler"),
            cand.get("experience_level", "Junior"),
            plan,
        )
        return plan

    # Normalize Day 1 while preserving any later days
    normalized = [day1_entry]
    for item in existing:
        if item.get("day") != 1:
            normalized.append(item)
    return normalized

OSI_CURRICULUM = [
    {"layer": 7, "name": "Application", "device": "ADC / L7 Load Balancer / WAF", "example": "Browser requesting support portal over HTTPS", "protocols": "HTTP/3, HTTPS, DNS, ICA/HDX, RDP"},
    {"layer": 6, "name": "Presentation", "device": "SSL Offload / Proxy", "example": "TLS termination, cert validation, compression", "protocols": "TLS 1.2/1.3, X.509, gzip, ASN.1"},
    {"layer": 5, "name": "Session", "device": "Citrix Gateway / Auth Broker", "example": "Maintaining SSO tokens & reconnect state", "protocols": "RPC, SIP, TLS tickets, Kerberos"},
    {"layer": 4, "name": "Transport", "device": "Stateful Firewall / L4 VIP", "example": "Tracking ports, retransmits, windowing, RSTs", "protocols": "TCP, UDP, QUIC"},
    {"layer": 3, "name": "Network", "device": "Router / L3 Switch", "example": "Routing packets across subnets & WAN links", "protocols": "IPv4, IPv6, ICMP, OSPF, BGP, IPSec"},
    {"layer": 2, "name": "Data Link", "device": "Ethernet Switch / NIC", "example": "MAC forwarding inside VLAN & trunk tagging", "protocols": "Ethernet 802.3, ARP, 802.1Q, LACP"},
    {"layer": 1, "name": "Physical", "device": "SFP+ Transceiver / Fiber / Cabling", "example": "Optical/electrical link-up & CRC error checks", "protocols": "10GBASE-SR/LR, Cat6A, PAM4"},
]

SUBNET_EXAMPLES = [
    {"cidr": "/30", "mask": "255.255.255.252", "hosts": 2, "tac_use": "Point-to-point router or HA heartbeat link"},
    {"cidr": "/28", "mask": "255.255.255.240", "hosts": 14, "tac_use": "Dedicated management / NSIP + SNIP pool"},
    {"cidr": "/24", "mask": "255.255.255.0", "hosts": 254, "tac_use": "Standard server/VDA or client access VLAN"},
]

ROUTING_PROTOCOLS_GUIDE = [
    {"protocol": "OSPF", "scope": "Interior (IGP)", "metric": "Cost (bandwidth)", "tac_note": "Check area mismatches, MTU, and ECMP paths"},
    {"protocol": "BGP", "scope": "Exterior (EGP)", "metric": "Path attributes (AS-PATH, LocalPref)", "tac_note": "Verify prefix advertisements & GSLB egress"},
    {"protocol": "Static / PBR", "scope": "Host / Appliance", "metric": "Admin distance / rule order", "tac_note": "Fixes asymmetric SNIP return routing in NetScaler"},
]


def load_training_resources(track: str = "NetScaler", verified_only: bool = True) -> list[dict]:
    """Fallback resource loader when no external catalog is present."""
    links = globals().get("DAY1_REVIEW_LINKS") or []
    items = []
    for item in links:
        if isinstance(item, dict):
            row = dict(item)
            row.setdefault("track", track)
            row.setdefault("verified", True)
            if not verified_only or row.get("verified", True):
                items.append(row)
    return items
