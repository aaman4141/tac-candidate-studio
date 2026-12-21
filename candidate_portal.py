import hashlib
import json
import os
import time
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

from portal_db import (
    get_candidate,
    get_day_progress,
    init_db,
    record_assessment_result,
    save_day_questions,
)
from tac_exam_bank import load_exam_bank
try:
    from attention_checks import is_day_unlocked, render_focus_guard, render_topic_with_checks
except ImportError:
    is_day_unlocked = None
    render_focus_guard = None
    render_topic_with_checks = None

from trainer_v2 import (
    DAY1_REVIEW_LINKS,
    OSI_CURRICULUM,
    ensure_day1_plan_for_candidate,
    generate_day_assessment,
    generate_topic_audio,
    grade_day_assessment,
    load_training_resources,
)

BASE_DIR = Path("/Users/ayushaman/engineer-trainer-ai")
GIF_DIR = BASE_DIR / "gif_cache"
GIF_DIR.mkdir(exist_ok=True)

DETAILED_LAYER_GUIDES = {
    7: {
        "title": "Application Layer (L7)",
        "simple": (
            "This is the actual screen, app, or API call a user interacts with—like opening Citrix Workspace, "
            "signing into NetScaler Gateway, or loading a support portal in Chrome."
        ),
        "how_it_works": (
            "When you type a URL and click Sign In, the browser builds an HTTP/HTTPS or ICA/HDX request. "
            "On NetScaler ADC, Content Switching (CS) and Load Balancing (LB) vservers inspect host headers, "
            "paths, and cookies to decide which backend service pool should handle the request."
        ),
        "example": (
            "A user reaches the NetScaler Gateway login page, enters credentials, and then sees HTTP 502/503. "
            "Because the login page loaded, basic network reachability already works—focus on backend service "
            "health monitors, AAA policies, or application server errors rather than cabling."
        ),
        "checks": [
            "Check vserver & service state (`show lb vserver`, `show cs vserver`)",
            "Verify HTTP status codes and responder/rewrite policies",
            "Confirm StoreFront / STA reachability for Citrix launches",
        ],
        "question": "If a user sees a 502 Bad Gateway page after typing the portal URL, did Layer 1–4 reach the VIP?",
        "answer": "Yes—TCP and edge reachability worked. Check backend monitors, SNIP reachability, or app/gateway responses.",
        "track_hint": "NetScaler",
        "flow": ["Browser (HTTPS/HDX)", "CS / LB VIP", "Auth / Policy", "Backend App / VDA"],
    },
    6: {
        "title": "Presentation Layer (L6)",
        "simple": (
            "Think of Layer 6 as the translator and security envelope. It handles encryption (TLS), certificates, "
            "SNI hostname matching, and compression so both sides agree on the format."
        ),
        "how_it_works": (
            "During a TLS handshake, the client sends ClientHello with SNI (which domain it wants) and supported "
            "ciphers. NetScaler matches the SNI cert binding, validates the chain, and either offloads TLS (decrypting "
            "for inspection) or bridges/re-encrypts to the backend."
        ),
        "example": (
            "A remote engineer hits a certificate error or TLS alert right after TCP connects. Even if ping and "
            "port 443 are open, an expired cert, missing intermediate CA, or mismatched cipher blocks the session."
        ),
        "checks": [
            "Verify cert expiration and full intermediate CA chain",
            "Confirm SNI cert bindings and SSL profile cipher suites",
            "Check TLS alerts in nstrace / Wireshark",
        ],
        "question": "When TLS fails immediately after a successful TCP 3-way handshake, is routing usually the root cause?",
        "answer": "Usually no—inspect SNI bindings, certificate chains, protocol versions, and cipher negotiation first.",
        "track_hint": "Networking Fundamentals",
        "flow": ["ClientHello + SNI", "Cert & Chain Check", "Cipher / Key Agree", "Encrypted Payload"],
    },
    5: {
        "title": "Session Layer (L5)",
        "simple": (
            "Layer 5 keeps a multi-step conversation alive so the system remembers who you are across clicks, "
            "reconnects, and brief network hiccups."
        ),
        "how_it_works": (
            "In ADC and Citrix environments, session continuity relies on persistence (cookies, SSL session IDs/tickets), "
            "Gateway AAA session state, and ICA session reliability/CGP reconnects."
        ),
        "example": (
            "A user logs in fine, then gets kicked back to the login screen every few clicks when traffic hits "
            "multiple backend nodes. Missing persistence or mismatched session timeouts breaks the workflow."
        ),
        "checks": [
            "Check persistence type and timeout on the LB vserver",
            "Review Gateway session/AAA timeouts and STA ticket validity",
            "Confirm client keep-alive behavior during idle periods",
        ],
        "question": "Why does a user randomly get logged out while switching pages behind a multi-server VIP?",
        "answer": "Session persistence (e.g., cookie/token affinity) or session timeout settings are missing or out of sync.",
        "track_hint": "NetScaler",
        "flow": ["Auth Token / Cookie", "Persistence Lookup", "Stateful Session", "Seamless Reconnect"],
    },
    4: {
        "title": "Transport Layer (L4)",
        "simple": (
            "Layer 4 chops application data into numbered chunks and manages delivery using ports. TCP is reliable "
            "and ordered; UDP/QUIC prioritizes low latency."
        ),
        "how_it_works": (
            "NetScaler uses split-leg TCP: one connection from the client to the VIP, and a separate connection "
            "from a SNIP/MIP to the backend server. Sequence numbers, ACKs, window sizes, and RST flags tell you "
            "who is stalling or resetting."
        ),
        "example": (
            "A client retries SYN packets with no SYN-ACK back, or you see RSTs from the SNIP side. In TAC, "
            "always separate front-end (client↔VIP) resets from back-end (SNIP↔server) resets."
        ),
        "checks": [
            "Compare client-side vs server-side PCBs in nstrace",
            "Look for SYN retransmissions, zero windows, and RST sources",
            "Confirm firewall ports (443, 1494, 2598, 4433) are open",
        ],
        "question": "In nstrace, why do you check both the client PCB and server PCB for a TCP RST?",
        "answer": "Split-leg TCP means a reset on the backend leg may not match the client leg—identifying the sender narrows blame fast.",
        "track_hint": "Networking Fundamentals",
        "flow": ["Client SYN (VIP)", "SYN-ACK / ACK", "SNIP → Server TCP", "Seq / Window / RST"],
    },
    3: {
        "title": "Network Layer (L3)",
        "simple": (
            "Layer 3 routes packets across different subnets and networks using IP addresses and routing tables."
        ),
        "how_it_works": (
            "Routers and L3 switches forward packets hop-by-hop based on longest-prefix match. On NetScaler, "
            "NSIP (management), VIP (service), and SNIP/MIP (backend/NAT) must have symmetric routing—especially "
            "with Policy-Based Routing (PBR) or Mac-Based Forwarding (MBF)."
        ),
        "example": (
            "Requests enter NetScaler on one VLAN, but backend servers send replies straight to a core router "
            "instead of back through the SNIP. Asymmetric routing causes dropped or hung connections."
        ),
        "checks": [
            "Verify routes (`show route`), PBRs, and SNIP reachability",
            "Check TTL expiry, fragmentation, and ICMP unreachables",
            "Confirm no overlapping subnets or ECMP flaps",
        ],
        "question": "What happens in TAC when backend return packets bypass NetScaler via a default gateway?",
        "answer": "Asymmetric routing—NetScaler lacks return state and drops/resets traffic unless PBR, MBF, or routes fix it.",
        "track_hint": "Networking Fundamentals",
        "flow": ["Src/Dst IP Lookup", "Route / PBR Table", "Hop-by-Hop Router", "Symmetric Return"],
    },
    2: {
        "title": "Data Link Layer (L2)",
        "simple": (
            "Layer 2 moves frames across a single local segment using MAC addresses and 802.1Q VLAN tags."
        ),
        "how_it_works": (
            "Before sending an IP packet to a local host or gateway, the device uses ARP to map IP→MAC. "
            "Switches forward frames using MAC tables, LACP port channels, and VLAN trunk allow-lists."
        ),
        "example": (
            "A newly deployed SNIP cannot reach its gateway. A switch port left in the wrong VLAN or missing "
            "from a trunk allow-list drops frames before Layer 3 routing ever happens."
        ),
        "checks": [
            "Inspect ARP tables (`show arp`) and MAC forwarding entries",
            "Confirm 802.1Q VLAN bindings and interface-to-VLAN mapping",
            "Check LACP bond health and HA heartbeat VLANs",
        ],
        "question": "If ARP fails for your default gateway, what should you verify on the switch first?",
        "answer": "Access/trunk VLAN membership, allowed VLAN lists, and LACP/link-aggregation status.",
        "track_hint": "Networking Fundamentals",
        "flow": ["ARP IP → MAC", "802.1Q VLAN Tag", "Switch MAC Table", "Next-Hop Frame"],
    },
    1: {
        "title": "Physical Layer (L1)",
        "simple": (
            "Layer 1 is the actual medium—fiber optics, SFP+ transceivers, copper cabling, or radio signals—"
            "carrying raw electrical/optical pulses."
        ),
        "how_it_works": (
            "Every higher layer is just bits riding on L1. If optics are dirty, mismatched (SR vs LR), or "
            "negotiating duplex/speed poorly, frames drop or throw CRC/FCS errors."
        ),
        "example": (
            "An HA pair flaps every few minutes with interface errors on one node. No amount of VIP or SSL "
            "tuning fixes a bad SFP+ module or loose patch cable."
        ),
        "checks": [
            "Check link up/down state, speed/duplex, and SFP+ DOM power",
            "Look for CRC/FCS errors, RX/TX drops, and interface flaps",
            "Swap suspected patch cable or transceiver during isolation",
        ],
        "question": "Should you troubleshoot SSL cipher suites first if a NetScaler interface is flapping with CRC errors?",
        "answer": "No—stabilize Layer 1 cabling, optics, and link errors before debugging upper-layer protocols.",
        "track_hint": "NetScaler",
        "flow": ["SFP+ / Copper Link", "Optical/Signal Bits", "CRC / Error Check", "Link Up to L2"],
    },
}


LAYER_DEFINITIONS = {
    7: {
        "VIP (Virtual IP)": "The public or internal IP address clients connect to on NetScaler; it represents the service, not a single server.",
        "CS / LB vserver": "Content Switching evaluates URLs/headers to route traffic; Load Balancing distributes it across healthy backend services.",
        "HTTP 502 / 503": "502 (Bad Gateway) usually means an invalid/upstream response; 503 (Service Unavailable) often means no healthy backend is up.",
        "ICA / HDX": "Citrix remoting protocols that deliver desktop/app screens, input, and audio/video to the client.",
    },
    6: {
        "TLS (Transport Layer Security)": "Encrypts traffic in transit so eavesdroppers cannot read payloads (successor to SSL).",
        "SNI (Server Name Indication)": "Extension inside TLS ClientHello telling the server which hostname is requested so the right cert is picked.",
        "Cert Chain / Intermediate CA": "The leaf certificate plus intermediate issuer certs needed for clients to trust the server's identity.",
        "SSL Offload vs Bridge": "Offload decrypts at NetScaler for inspection/caching; Bridge passes encrypted traffic straight to the backend.",
    },
    5: {
        "Persistence": "Keeps a user's requests pinned to the same backend server (e.g., COOKIEINSERT or SOURCEIP).",
        "STA (Secure Ticket Authority)": "Citrix service issuing short-lived launch tickets so NetScaler Gateway can validate ICA/HDX sessions.",
        "AAA Session": "Authentication, Authorization, and Auditing state tracking a signed-in user's portal/Gateway session.",
    },
    4: {
        "TCP 3-Way Handshake": "SYN → SYN-ACK → ACK setup that confirms two-way reachability before app data flows.",
        "RST (Reset)": "Immediate connection teardown—checking which side sent RST tells you if a firewall, ADC, or server aborted it.",
        "PCB (Protocol Control Block)": "NetScaler's internal connection state record; comparing client vs. server PCBs is core to nstrace triage.",
        "Retransmission / Zero Window": "Resent segments indicate packet loss; a zero window means the receiver's buffer is full and cannot accept data.",
    },
    3: {
        "NSIP / SNIP / MIP": "NSIP manages the appliance; SNIP (Subnet IP) and MIP (Mapped IP) source backend connections and health monitors.",
        "PBR (Policy-Based Routing)": "Overrides normal routing tables using source/dest IP, port, or VLAN rules—vital for multi-ISP or return-path control.",
        "Asymmetric Routing": "Request and reply take different paths; if return packets skip NetScaler, stateful flows break.",
        "TTL (Time to Live)": "Hop counter decremented by each router so looping packets expire instead of circulating forever.",
    },
    2: {
        "ARP (Address Resolution Protocol)": "Resolves a Layer 3 IPv4 address to a Layer 2 MAC address inside the local broadcast domain.",
        "MAC Address": "Hardware identifier burned into a NIC (or virtualized) used for hop-by-hop delivery on a local segment.",
        "802.1Q VLAN Tag": "Header tag inserted into Ethernet frames to separate broadcast domains over shared switch trunks.",
        "LACP": "Link Aggregation Control Protocol bundles multiple physical links into one logical pipe for throughput and failover.",
    },
    1: {
        "CRC / FCS": "Cyclic Redundancy Check / Frame Check Sequence—error-detection math verifying bits weren't corrupted on the wire.",
        "SFP+ / DOM": "Pluggable optical/copper transceivers; DOM (Digital Optical Monitoring) exposes TX/RX light levels to spot bad optics.",
        "Link Flap": "Repeated up/down transitions on an interface, usually caused by cabling, duplex/speed mismatch, or failing optics.",
    },
}

init_db()
st.set_page_config(page_title="TAC Candidate Studio", layout="wide")


def _has_real_gif(path: Path) -> bool:
    return path.exists() and path.is_file() and os.path.getsize(path) > 1024



OSI_FIRST_TRACK = [
    {"id": "osi_overview", "part": "Part 1: OSI Model Foundation", "name": "OSI Overview (Why Order Matters)", "layer": 0},
    {"id": "osi_l7", "part": "Part 1: OSI Model Foundation", "name": "Layer 7 — Application", "layer": 7},
    {"id": "osi_l6", "part": "Part 1: OSI Model Foundation", "name": "Layer 6 — Presentation", "layer": 6},
    {"id": "osi_l5", "part": "Part 1: OSI Model Foundation", "name": "Layer 5 — Session", "layer": 5},
    {"id": "osi_l4", "part": "Part 1: OSI Model Foundation", "name": "Layer 4 — Transport", "layer": 4},
    {"id": "osi_l3", "part": "Part 1: OSI Model Foundation", "name": "Layer 3 — Network", "layer": 3},
    {"id": "osi_l2", "part": "Part 1: OSI Model Foundation", "name": "Layer 2 — Data Link", "layer": 2},
    {"id": "osi_l1", "part": "Part 1: OSI Model Foundation", "name": "Layer 1 — Physical", "layer": 1},
]

REAL_LIFE_DEVICE_HOPS = [
    {
        "device": "User Laptop / Browser",
        "role": "Origin",
        "encap": "HTTP/HDX + TLS ClientHello + Ephemeral Port",
        "tac": "Confirm local proxy/PAC settings and DNS cache before blaming ADC.",
    },
    {
        "device": "Access Switch (L2)",
        "role": "VLAN & MAC",
        "encap": "802.1Q VLAN Tag + Src/Dst MAC Frame",
        "tac": "Check access/trunk VLAN allow-lists, LACP bonds, and ARP table.",
    },
    {
        "device": "Default Gateway / Router (L3)",
        "role": "Routing",
        "encap": "TTL - 1, New L2 Frame Header → Next Hop",
        "tac": "Verify routing table, ECMP paths, and no ICMP/MTU blackholes.",
    },
    {
        "device": "Internet / ISP Edge",
        "role": "WAN Transit",
        "encap": "BGP Path Selection → Public VIP IP",
        "tac": "Isolate ISP packet loss/jitter from internal datacenter issues.",
    },
    {
        "device": "NetScaler VIP (Front-End)",
        "role": "ADC Ingress",
        "encap": "TCP/TLS Termination + CS/LB Policy Match",
        "tac": "Check VIP state, SNI cert binding, and front-end PCB in nstrace.",
    },
    {
        "device": "NetScaler SNIP → App/VDA",
        "role": "Split-Leg Egress",
        "encap": "New Server TCP Leg (SNIP → Backend IP)",
        "tac": "Confirm health monitors are UP and return path is symmetric.",
    },
    {
        "device": "Return to User",
        "role": "Response Path",
        "encap": "Backend → SNIP → VIP → Encrypted Reply",
        "tac": "Compare client vs. server RSTs if session drops mid-transfer.",
    },
]


BASIC_NETWORK_HOPS = [
    {"short": "1. Client", "device": "Client Host / Browser", "role": "Origin", "encap": "DNS Query -> TCP SYN / TLS ClientHello", "tac": "Check local IP, subnet mask, DNS resolver, and client firewall."},
    {"short": "2. L2 Switch", "device": "Access Switch", "role": "Layer 2", "encap": "Ethernet Frame + 802.1Q VLAN + MAC Lookup", "tac": "Verify access/trunk VLAN ID, MAC table, and link errors."},
    {"short": "3. Gateway", "device": "Default Gateway / Router", "role": "Layer 3", "encap": "TTL - 1 -> Route Lookup -> Next-Hop Frame", "tac": "Confirm routing table, ARP entry for gateway, and MTU."},
    {"short": "4. WAN / ISP", "device": "Transit / Backbone", "role": "Path", "encap": "Multi-Hop IP Forwarding & Retransmit Window", "tac": "Look for packet loss, jitter, or asymmetric return paths."},
    {"short": "5. Server", "device": "Destination Server", "role": "Endpoint", "encap": "SYN-ACK / TLS ServerHello / App Response", "tac": "Confirm listening port, service health, and local firewall."},
    {"short": "6. Return", "device": "Return Path to Client", "role": "Response", "encap": "ACK / FIN / RST Back Through Hops", "tac": "Check who sent RST and whether ACK numbers match."},
]


def render_clickable_device_flow(topic_key: str, layer_num: int, is_netscaler_topic: bool = False):
    state_key = f"active_hop_{topic_key}"
    st.session_state.setdefault(state_key, 0)
    active_idx = st.session_state[state_key]

    gif_path = GIF_DIR / f"osi_layer_{layer_num}.gif"
    fallback_gif = GIF_DIR / "packet_step_4.gif"
    if _has_real_gif(gif_path):
        st.image(str(gif_path), caption=f"Packet Flow GIF — {topic_key}", use_container_width=True)
    elif _has_real_gif(fallback_gif):
        st.image(str(fallback_gif), caption=f"Packet Flow GIF — {topic_key}", use_container_width=True)

    st.markdown("**Clickable Real-Life Device-to-User Packet Flow** *(click any device to inspect)*:")
    cols = st.columns(len(REAL_LIFE_DEVICE_HOPS))
    hops = REAL_LIFE_DEVICE_HOPS if is_netscaler_topic else BASIC_NETWORK_HOPS
    for i, hop in enumerate(hops):
        label = f"{'▶ ' if i == active_idx else ''}{hop['device'].split(' (')[0]}"
        if cols[i].button(label, key=f"hop_btn_{topic_key}_{i}", use_container_width=True):
            st.session_state[state_key] = i
            st.rerun()

    active_idx = min(active_idx, len(hops) - 1)
    hop = hops[active_idx]
    st.markdown(
        f"""
        <div style="background:#0b1220;border:1px solid #38bdf8;border-radius:12px;padding:14px;color:#f8fafc;margin-top:6px;">
          <div style="display:flex;justify-content:space-between;align-items:center;">
            <strong style="color:#38bdf8;font-size:15px;">Hop {active_idx + 1}: {hop['device']}</strong>
            <span style="background:#1e293b;padding:2px 9px;border-radius:999px;font-size:11px;">{hop['role']}</span>
          </div>
          <div style="margin-top:8px;font-size:13px;"><b>Packet / Frame Action:</b> <code>{hop['encap']}</code></div>
          <div style="margin-top:6px;font-size:13px;color:#cbd5e1;"><b>TAC Triage Tip:</b> {hop['tac']}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_layer_packet_flow_visual(layer_num: int, layer_name: str, hops: list[str]):
    gif_path = GIF_DIR / f"osi_layer_{layer_num}.gif"
    fallback_gif = GIF_DIR / "packet_step_4.gif"
    if _has_real_gif(gif_path):
        st.image(str(gif_path), caption=f"Packet Flow GIF — Layer {layer_num} ({layer_name})", use_container_width=True)
        return
    if _has_real_gif(fallback_gif):
        st.image(str(fallback_gif), caption=f"Packet Flow GIF — Layer {layer_num} ({layer_name})", use_container_width=True)
        return

    boxes = "".join(
        f'<div class="hop" style="animation-delay:{i * 0.65}s">{h}</div>'
        for i, h in enumerate(hops)
    )
    html = f"""
    <div style="background:#0b1220;border:1px solid #334155;border-radius:12px;padding:16px;font-family:sans-serif;color:#f8fafc;">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
        <strong style="color:#38bdf8;font-size:14px;">Animated Flow — Layer {layer_num}: {layer_name}</strong>
        <span style="font-size:11px;color:#94a3b8;">Drop real GIF at gif_cache/osi_layer_{layer_num}.gif to override</span>
      </div>
      <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;">
        {boxes}
      </div>
    </div>
    <style>
      .hop {{
        flex:1;min-width:140px;text-align:center;padding:12px 10px;border-radius:8px;
        background:#1e293b;border:1px solid #38bdf8;font-size:12px;font-weight:700;
        animation:pulse 2.6s infinite;
      }}
      @keyframes pulse {{
        0%,100% {{ background:#1e293b; transform:translateY(0); }}
        50% {{ background:#0284c7; transform:translateY(-3px); }}
      }}
    </style>
    """
    components.html(html, height=130)



def render_exam_cursor_lock_guard(enabled: bool):
    if not enabled:
        return
    html = """
    <div id="exam-warn-banner" style="display:none;position:fixed;top:12px;left:50%;transform:translateX(-50%);z-index:99998;background:#991b1b;color:#fff;padding:10px 18px;border-radius:10px;font-family:sans-serif;font-size:13px;font-weight:700;box-shadow:0 8px 24px rgba(0,0,0,0.45);">
      Exam Proctoring Warning: Keep cursor inside the window! Locking in <span id="exam-cd">10</span>s...
    </div>
    <div id="exam-lock-overlay" style="display:none;position:fixed;inset:0;z-index:100000;background:rgba(2,6,23,0.96);color:#f8fafc;font-family:sans-serif;align-items:center;justify-content:center;flex-direction:column;text-align:center;padding:24px;">
      <div style="max-width:520px;background:#0f172a;border:2px solid #ef4444;border-radius:16px;padding:28px;">
        <h2 style="margin:0 0 10px;color:#f87171;">Exam Screen Locked</h2>
        <p style="margin:0 0 18px;color:#cbd5e1;font-size:14px;">
          Your cursor left the TAC Engineer Exam Portal window for more than 10 seconds.
        </p>
        <button id="exam-unlock-btn" style="background:#ef4444;color:#fff;border:none;padding:10px 20px;border-radius:8px;font-weight:700;cursor:pointer;">
          Return to Exam &amp; Acknowledge
        </button>
      </div>
    </div>
    <script>
      (function() {
        const LIMIT_MS = 10000;
        let awaySince = null;
        let locked = false;
        const banner = document.getElementById("exam-warn-banner");
        const cdEl = document.getElementById("exam-cd");
        const overlay = document.getElementById("exam-lock-overlay");
        const unlockBtn = document.getElementById("exam-unlock-btn");

        function markAway() {
          if (locked) return;
          if (awaySince === null) awaySince = Date.now();
        }
        function markBack() {
          if (locked) return;
          awaySince = null;
          if (banner) banner.style.display = "none";
        }

        document.addEventListener("mouseleave", markAway);
        window.addEventListener("blur", markAway);
        document.addEventListener("visibilitychange", () => {
          if (document.hidden) markAway();
          else markBack();
        });
        document.addEventListener("mouseenter", markBack);
        window.addEventListener("focus", () => {
          if (!locked) markBack();
        });

        if (unlockBtn) {
          unlockBtn.addEventListener("click", () => {
            locked = false;
            awaySince = null;
            if (overlay) overlay.style.display = "none";
            if (banner) banner.style.display = "none";
          });
        }

        setInterval(() => {
          if (locked || awaySince === null) return;
          const elapsed = Date.now() - awaySince;
          const rem = Math.max(0, Math.ceil((LIMIT_MS - elapsed) / 1000));
          if (banner) {
            banner.style.display = "block";
            if (cdEl) cdEl.textContent = String(rem);
          }
          if (elapsed >= LIMIT_MS) {
            locked = true;
            if (banner) banner.style.display = "none";
            if (overlay) overlay.style.display = "flex";
          }
        }, 250);
      })();
    </script>
    """
    components.html(html, height=0)


def render_corner_cam_pip(manual_paused: bool):
    paused_js = "true" if manual_paused else "false"
    html = f"""
    <div style="position:fixed;right:14px;bottom:14px;width:210px;z-index:9999;background:#0f172a;color:#f8fafc;border:2px solid #38bdf8;border-radius:12px;padding:8px;font-family:sans-serif;box-shadow:0 10px 25px rgba(0,0,0,0.45);">
      <div style="display:flex;justify-content:space-between;align-items:center;font-size:11px;margin-bottom:5px;">
        <strong>Face Cam</strong>
        <span id="pip-badge" style="background:#334155;padding:2px 7px;border-radius:999px;font-weight:700;">INIT</span>
      </div>
      <video id="pip-video" autoplay playsinline muted style="width:100%;height:105px;object-fit:cover;border-radius:8px;background:#1e293b;"></video>
      <canvas id="pip-canvas" width="200" height="140" style="display:none;"></canvas>
      <div id="pip-note" style="font-size:10px;color:#cbd5e1;margin-top:4px;">Checking presence...</div>
    </div>
    <script>
      const PAUSED = {paused_js};
      const video = document.getElementById('pip-video');
      const canvas = document.getElementById('pip-canvas');
      const ctx = canvas.getContext('2d', {{ willReadFrequently: true }});
      const badge = document.getElementById('pip-badge');
      const note = document.getElementById('pip-note');
      const detector = ('FaceDetector' in window) ? new FaceDetector({{ fastMode: true, maxDetectedFaces: 1 }}) : null;
      let miss = 0;

      function setBadge(text, color, msg) {{
        badge.textContent = text;
        badge.style.background = color;
        note.textContent = msg;
      }}

      async function tick() {{
        if (PAUSED) {{
          setBadge('PAUSED', '#b45309', 'Clock paused.');
          return;
        }}
        if (video.readyState < 2) return;
        ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
        let ok = false;
        if (detector) {{
          try {{
            const faces = await detector.detect(canvas);
            ok = faces && faces.length > 0;
          }} catch (e) {{ ok = false; }}
        }} else {{
          const d = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
          let skin = 0, total = 0;
          for (let i = 0; i < d.length; i += 16) {{
            total++;
            if (d[i] > 70 && d[i+1] > 40 && d[i+2] > 20 && d[i] > d[i+1] && d[i] > d[i+2]) skin++;
          }}
          ok = (skin / Math.max(total, 1)) > 0.06;
        }}
        if (ok) {{
          miss = 0;
          setBadge('ACTIVE', '#15803d', 'Face detected.');
        }} else {{
          miss++;
          if (miss >= 2) setBadge('NO FACE', '#b91c1c', 'Step into frame.');
        }}
      }}

      (async () => {{
        try {{
          const stream = await navigator.mediaDevices.getUserMedia({{ video: true, audio: false }});
          video.srcObject = stream;
          setInterval(tick, 1500);
        }} catch (e) {{
          setBadge('CAM OFF', '#b91c1c', 'Camera blocked.');
        }}
      }})();
    </script>
    """
    components.html(html, height=195)


def reply_from_layer_bot(question: str, layer_num: int, layer_name: str, guide: dict) -> str:
    try:
        from trainer_v2 import ask_tac_bot_safe
        return ask_tac_bot_safe(question, layer_num, layer_name, "netscaler")
    except Exception:
        checks = "\n".join(f"- {c}" for c in guide.get("checks", []))
        return (
            f"**{topic['name']}:** {guide['simple']}\n\n"
            f"**Example:** {guide['example']}\n\n"
            f"**Checks:**\n{checks}"
        )


if "candidate_email" not in st.session_state:
    st.title("NetScaler & Citrix TAC — Candidate Studio")
    email_in = st.text_input("Registered Email ID")
    if st.button("Enter Studio", type="primary"):
        cand = get_candidate(email_in)
        if cand:
            st.session_state["candidate_email"] = cand["email"]
            st.session_state["clock_running"] = True
            st.session_state["last_tick"] = time.time()
            st.session_state["study_seconds"] = 0.0
            st.session_state["qa_history"] = []
            st.session_state["completed_layers"] = set()
            st.session_state["studio_stage"] = "topics"
            st.rerun()
        else:
            st.error("Email not found.")
    st.stop()

email = st.session_state["candidate_email"]
cand = get_candidate(email) or {"email": email, "name": "New Hire", "target_stack": "netscaler", "plan_json": "[]"}
plan = ensure_day1_plan_for_candidate(email, cand)

st.session_state.setdefault("clock_running", True)
st.session_state.setdefault("last_tick", time.time())
st.session_state.setdefault("study_seconds", 0.0)
st.session_state.setdefault("qa_history", [])
st.session_state.setdefault("completed_layers", set())
st.session_state.setdefault("studio_stage", "topics")

now = time.time()
if st.session_state["clock_running"]:
    st.session_state["study_seconds"] += max(0.0, now - st.session_state["last_tick"])
st.session_state["last_tick"] = now

strict_gate = st.session_state.get("strict_gate_enabled", False)
if strict_gate:
    unlocked_max = 1
    for d in plan:
        prog = get_day_progress(email, d["day"])
        if prog and prog["passed"]:
            unlocked_max = max(unlocked_max, d["day"] + 1)
else:
    unlocked_max = max((d["day"] for d in plan), default=1)

with st.sidebar:
    st.markdown(f"### {cand['name']}")
    st.caption(email)
    mins = int(st.session_state["study_seconds"] // 60)
    secs = int(st.session_state["study_seconds"] % 60)
    st.metric("Study Clock", f"{mins:02d}:{secs:02d}")
    c1, c2 = st.columns(2)
    if c1.button("Start", key="clock_start_btn", use_container_width=True):
        st.session_state["clock_running"] = True
        st.session_state["last_tick"] = time.time()
        st.rerun()
    if c2.button("Pause", key="clock_pause_btn", use_container_width=True):
        st.session_state["clock_running"] = False
        st.rerun()
    st.divider()
    st.markdown(f"**Stage:** {'Assessment' if st.session_state.get('studio_stage') == 'assessment' else 'Topics'}")
    if DAY1_REVIEW_LINKS:
        ref = DAY1_REVIEW_LINKS[0]
        st.markdown(f"**Reference:** [{ref['label']}]({ref['url']})")
    if st.button("Sign Out", use_container_width=True):
        del st.session_state["candidate_email"]
        st.rerun()

def render_corner_cam_pip(manual_paused: bool):
    paused_js = "true" if manual_paused else "false"
    html = f"""
    <div style="position:fixed;right:14px;bottom:14px;width:210px;z-index:9999;background:#0f172a;color:#f8fafc;border:2px solid #38bdf8;border-radius:12px;padding:8px;font-family:sans-serif;box-shadow:0 10px 25px rgba(0,0,0,0.45);">
      <div style="display:flex;justify-content:space-between;align-items:center;font-size:11px;margin-bottom:5px;">
        <strong>Face Cam</strong>
        <span id="pip-badge" style="background:#334155;padding:2px 7px;border-radius:999px;font-weight:700;">INIT</span>
      </div>
      <video id="pip-video" autoplay playsinline muted style="width:100%;height:105px;object-fit:cover;border-radius:8px;background:#1e293b;"></video>
      <canvas id="pip-canvas" width="200" height="140" style="display:none;"></canvas>
      <div id="pip-note" style="font-size:10px;color:#cbd5e1;margin-top:4px;">Checking presence...</div>
    </div>
    <script>
      const PAUSED = {paused_js};
      const video = document.getElementById('pip-video');
      const canvas = document.getElementById('pip-canvas');
      const ctx = canvas.getContext('2d', {{ willReadFrequently: true }});
      const badge = document.getElementById('pip-badge');
      const note = document.getElementById('pip-note');
      const detector = ('FaceDetector' in window) ? new FaceDetector({{ fastMode: true, maxDetectedFaces: 1 }}) : null;
      let miss = 0;

      function setBadge(text, color, msg) {{
        badge.textContent = text;
        badge.style.background = color;
        note.textContent = msg;
      }}

      async function tick() {{
        if (PAUSED) {{
          setBadge('PAUSED', '#b45309', 'Clock paused.');
          return;
        }}
        if (video.readyState < 2) return;
        ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
        let ok = false;
        if (detector) {{
          try {{
            const faces = await detector.detect(canvas);
            ok = faces && faces.length > 0;
          }} catch (e) {{ ok = false; }}
        }} else {{
          const d = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
          let skin = 0, total = 0;
          for (let i = 0; i < d.length; i += 16) {{
            total++;
            if (d[i] > 70 && d[i+1] > 40 && d[i+2] > 20 && d[i] > d[i+1] && d[i] > d[i+2]) skin++;
          }}
          ok = (skin / Math.max(total, 1)) > 0.06;
        }}
        if (ok) {{
          miss = 0;
          setBadge('ACTIVE', '#15803d', 'Face detected.');
        }} else {{
          miss++;
          if (miss >= 2) setBadge('NO FACE', '#b91c1c', 'Step into frame.');
        }}
      }}

      (async () => {{
        try {{
          const stream = await navigator.mediaDevices.getUserMedia({{ video: true, audio: false }});
          video.srcObject = stream;
          setInterval(tick, 1500);
        }} catch (e) {{
          setBadge('CAM OFF', '#b91c1c', 'Camera blocked.');
        }}
      }})();
    </script>
    """
    components.html(html, height=195)


def reply_from_layer_bot(question: str, layer_num: int, layer_name: str, guide: dict) -> str:
    try:
        from trainer_v2 import ask_tac_bot_safe
        return ask_tac_bot_safe(question, layer_num, layer_name, "netscaler")
    except Exception:
        checks = "\n".join(f"- {c}" for c in guide.get("checks", []))
        return (
            f"**{topic['name']}:** {guide['simple']}\n\n"
            f"**Example:** {guide['example']}\n\n"
            f"**Checks:**\n{checks}"
        )


if "candidate_email" not in st.session_state:
    st.title("NetScaler & Citrix TAC — Candidate Studio")
    email_in = st.text_input("Registered Email ID")
    if st.button("Enter Studio", type="primary"):
        cand = get_candidate(email_in)
        if cand:
            st.session_state["candidate_email"] = cand["email"]
            st.session_state["clock_running"] = True
            st.session_state["last_tick"] = time.time()
            st.session_state["study_seconds"] = 0.0
            st.session_state["qa_history"] = []
            st.session_state["completed_layers"] = set()
            st.session_state["studio_stage"] = "topics"
            st.rerun()
        else:
            st.error("Email not found.")
    st.stop()

email = st.session_state["candidate_email"]
cand = get_candidate(email) or {"email": email, "name": "New Hire", "target_stack": "netscaler", "plan_json": "[]"}
plan = ensure_day1_plan_for_candidate(email, cand)

st.session_state.setdefault("clock_running", True)
st.session_state.setdefault("last_tick", time.time())
st.session_state.setdefault("study_seconds", 0.0)
st.session_state.setdefault("qa_history", [])
st.session_state.setdefault("completed_layers", set())
st.session_state.setdefault("studio_stage", "topics")

now = time.time()
if st.session_state["clock_running"]:
    st.session_state["study_seconds"] += max(0.0, now - st.session_state["last_tick"])
st.session_state["last_tick"] = now

strict_gate = st.session_state.get("strict_gate_enabled", False)
if strict_gate:
    unlocked_max = 1
    for d in plan:
        prog = get_day_progress(email, d["day"])
        if prog and prog["passed"]:
            unlocked_max = max(unlocked_max, d["day"] + 1)
else:
    unlocked_max = max((d["day"] for d in plan), default=1)


render_corner_cam_pip(not st.session_state["clock_running"])

st.title("NetScaler & Citrix TAC — Interactive Candidate Studio")

portal_mode = st.radio(
    "Portal Mode",
    ["Candidate Training Studio", "TAC Engineer Exam Portal"],
    horizontal=True,
    key="portal_mode_selector",
)

if portal_mode == "TAC Engineer Exam Portal":
    render_exam_cursor_lock_guard(True)
    st.subheader("Existing TAC Engineer Calibration Exam")
    exam_track_label = st.selectbox(
        "Select Product Track",
        ["NetScaler ADC Exam", "Citrix & DaaS Exam"],
        key="tac_exam_track_select",
    )
    track_key = "netscaler" if "NetScaler" in exam_track_label else "citrix_daas"
    bank = load_exam_bank(track_key)
    st.caption(f"Grounded in product docs & TAC triage patterns · {len(bank)} questions")

    user_answers = {}
    with st.form(f"tac_exam_form_{track_key}"):
        for idx, item in enumerate(bank, start=1):
            st.markdown(f"**Q{idx}. [{item['domain']}] {item['question']}**")
            st.caption(f"Source: {item['source']}")
            radio_key = f"tac_q_{track_key}_{item['id']}"
            st.session_state.setdefault(radio_key, None)
            user_answers[item["id"]] = st.radio(
                f"Select answer for {item['id']}",
                item["options"],
                index=None,
                key=radio_key,
                label_visibility="collapsed",
            )
        submitted = st.form_submit_button("Grade TAC Exam", type="primary")

    if submitted:
        correct = 0
        domain_stats = {}
        for item in bank:
            dom = item["domain"]
            domain_stats.setdefault(dom, [0, 0])
            domain_stats[dom][1] += 1
            if user_answers.get(item["id"]) == item["answer"]:
                correct += 1
                domain_stats[dom][0] += 1
        pct = (correct / max(1, len(bank))) * 100.0
        st.metric("Calibration Score", f"{pct:.0f}% ({correct}/{len(bank)})")
        for dom, (ok, tot) in domain_stats.items():
            st.markdown(f"- **{dom}:** {ok}/{tot}")
        for idx, item in enumerate(bank, start=1):
            is_ok = user_answers.get(item["id"]) == item["answer"]
            st.markdown(f"{'✅' if is_ok else '❌'} Q{idx}: {item['explanation']}")
    st.stop()


day_labels = [f"Day {d['day']}: {d['title']}" for d in plan]
selected_idx = st.selectbox("Training Day", range(len(plan)), format_func=lambda i: day_labels[i])
current = plan[selected_idx]
day_num = current["day"]

if day_num > unlocked_max:
    st.warning(f"Day {day_num} is locked. Score 90%+ on Day {day_num - 1} to unlock.")
    st.stop()


DAY_MODULES = {
    2: {
        "subtitle": "TCP State Machine, Retransmissions, TLS 1.2/1.3, PKI & SNI",
        "topics": [
            {
                "id": "tcp_fsm",
                "name": "TCP Handshake, Windowing & RSTs",
                "simple": "Tracks reliability, ordering, and flow control between client, ADC VIP, and backend servers.",
                "example": "A user sees a spin/hang on login. Checking client vs. server PCBs in nstrace shows whether SYN-ACK was dropped or RST came from the VIP.",
                "defs": {
                    "3-Way Handshake": "SYN -> SYN-ACK -> ACK confirming two-way reachability.",
                    "Retransmission": "Duplicate segments sent after ACK timeouts; points to loss or asymmetric return routing.",
                    "Zero Window": "Receiver buffer is full (0 bytes available), throttling the sender.",
                },
                "checks": ["Filter nstrace by client IP & VIP", "Check RST source IP and TCP flags", "Verify MTU / PMTUD blackholes"],
                "question": "If you see client SYN retransmits with no SYN-ACK, what is the first check?",
                "answer": "Verify firewall/ACL drops on the VIP and confirm asymmetric return paths aren't bypassing NetScaler.",
                "track_hint": "Networking Fundamentals",
                "flow": ["Client SYN", "VIP SYN-ACK", "Client ACK", "RST / PCB Check"],
            },
            {
                "id": "tls_pki",
                "name": "TLS 1.2/1.3, SNI & Certificate Chains",
                "simple": "Negotiates encryption, verifies server identity, and selects the right cert for the requested hostname.",
                "example": "Two sites share one VIP IP: SNI in ClientHello tells NetScaler which cert/SSL profile to apply.",
                "defs": {
                    "SNI": "Server Name Indication extension in ClientHello used for hostname-based cert selection.",
                    "Intermediate CA": "Bridge certificate linking the leaf cert to a trusted root in the client store.",
                    "SSL Offload": "NetScaler terminates TLS at the VIP and optionally re-encrypts to backends.",
                },
                "checks": ["Inspect cert expiry & chain linking", "Confirm SNI cert bindings", "Check SSL profile cipher suites"],
                "question": "Why does a browser show a trust error even when the leaf cert is valid?",
                "answer": "Missing or improperly linked intermediate CA certificates in the chain.",
                "track_hint": "Networking Fundamentals",
                "flow": ["ClientHello(SNI)", "Cert Chain", "Key Exchange", "Encrypted App"],
            },
        ],
    },
    3: {
        "subtitle": "NetScaler Packet Flow: VIP, SNIP, Monitors, Persistence & SSL",
        "topics": [
            {
                "id": "split_leg",
                "name": "Split-Leg Forwarding (VIP vs SNIP/MIP)",
                "simple": "NetScaler terminates the client leg on the VIP and opens a separate server leg from a SNIP/MIP.",
                "example": "Backend logs show the SNIP IP instead of the client IP unless USIP/TCP-IP headers are configured.",
                "defs": {
                    "VIP": "Virtual IP receiving client traffic.",
                    "SNIP": "Subnet IP used for backend connections, health monitors, and HA/routing.",
                    "USIP": "Use Source IP—preserves client IP on backend connections (watch for return-path issues).",
                },
                "checks": ["Verify SNIP subnet & route reachability", "Correlate client & server PCBs in nstrace", "Check monitor probes"],
                "question": "What breaks most often when enabling USIP on a NetScaler service?",
                "answer": "Asymmetric return routing if backend servers reply directly to the client instead of back through NetScaler.",
                "track_hint": "NetScaler",
                "flow": ["Client -> VIP", "LB / CS Policy", "SNIP -> Server", "200 OK Return"],
            },
            {
                "id": "monitors_persist",
                "name": "Health Monitors & Session Persistence",
                "simple": "Monitors decide if a backend is UP; persistence keeps a user's requests pinned to the same server.",
                "example": "A service shows DOWN because the monitor expects HTTP 200 but the app returns 302 redirect.",
                "defs": {
                    "Monitor": "Active/passive probe validating backend health.",
                    "COOKIEINSERT": "NetScaler-injected HTTP cookie pinning returning clients to their backend.",
                    "SOURCEIP": "Persistence keyed by client IP (can over-group NATed users).",
                },
                "checks": ["Test monitor response codes & intervals", "Verify persistence timeout vs idle timeout", "Check service state"],
                "question": "Why might a VIP stay DOWN even when curl from the NetScaler shell succeeds?",
                "answer": "The bound monitor may have a stricter expected response, wrong port, or different source IP/VLAN.",
                "track_hint": "NetScaler",
                "flow": ["Probe / Monitor", "State Evaluation", "Persistence Map", "Selected Node"],
            },
        ],
    },
    4: {
        "subtitle": "Citrix DaaS & Gateway: StoreFront, STA, HDX/ICA & VDA",
        "topics": [
            {
                "id": "gateway_hdx",
                "name": "Gateway Auth, STA Tickets & HDX Launch",
                "simple": "Authenticates remote users, validates STA launch tickets, and proxies ICA/HDX traffic to VDAs.",
                "example": "Enumeration works, but launching a desktop fails with a ticket/timeout error.",
                "defs": {
                    "STA": "Secure Ticket Authority issuing short-lived session tickets.",
                    "StoreFront": "Aggregates resources and coordinates ICA file generation.",
                    "HDX / ICA": "Citrix remoting protocol carrying display, input, and virtual channels.",
                },
                "checks": ["Verify STA URLs & clock sync (NTP)", "Confirm callback URLs & Gateway session policies", "Check ICA proxy ports"],
                "question": "What happens if NTP drift is large between Gateway, StoreFront, and STA?",
                "answer": "Token/ticket validation and TLS checks can fail intermittently.",
                "track_hint": "Citrix",
                "flow": ["Gateway Auth", "StoreFront / STA", "ICA File", "HDX Session"],
            },
        ],
    },
    5: {
        "subtitle": "TAC Operations: nstrace, PBR, Asymmetric Routing & Escalation",
        "topics": [
            {
                "id": "nstrace_pbr",
                "name": "nstrace Captures, PBR & Root-Cause Notes",
                "simple": "Captures packet-level evidence with NetScaler context and fixes asymmetric paths with PBR.",
                "example": "Attaching filtered nstrace + techsupport + exact timestamps speeds up L3/engineering escalation.",
                "defs": {
                    "nstrace": "Native NetScaler capture format preserving PCB and interface metadata.",
                    "PBR": "Policy-Based Routing rule overriding default route tables.",
                    "TechSupport": "Bundle containing ns.conf, logs, counters, and diagnostics.",
                },
                "checks": ["Capture both client & server legs", "Document exact repro time & IP/port tuple", "Validate PBR rule order"],
                "question": "Why should you avoid unfiltered continuous nstrace in production?",
                "answer": "High packet volume can fill disk/memory and impact performance under heavy load.",
                "track_hint": "NetScaler",
                "flow": ["Filter Tuple", "nstrace / PCB", "PBR Check", "TAC Bundle"],
            },
        ],
    },
}


def get_topics_for_day(day_num: int, current_day: dict) -> list[dict]:
    osi_done = all(
        f"osi_track_{item['id']}" in st.session_state.get("completed_layers", set())
        for item in OSI_FIRST_TRACK
    )
    bypass_osi = st.session_state.get("bypass_osi_gate_for_test", True)

    if day_num == 1 or (not osi_done and not bypass_osi):
        topics = []
        for item in OSI_FIRST_TRACK:
            if item["layer"] == 0:
                topics.append({
                    "id": "track_osi_overview",
                    "name": "OSI Overview — Why L7→L1 Order Matters",
                    "simple": "Before touching NetScaler VIPs or policies, every TAC engineer must know how data wraps down the OSI stack and unwraps at the destination.",
                    "example": "A user can't open Citrix Workspace. Checking L1–L4 first prevents wasting hours inside LB/CS policies when a VLAN trunk or cert chain is broken.",
                    "defs": {
                        "Encapsulation": "Adding headers (L7→L2) and bits (L1) as data leaves a host.",
                        "Decapsulation": "Stripping headers as data arrives at the destination.",
                        "TAC Rule": "Prove lower-layer reachability before tuning application features.",
                    },
                    "checks": ["Complete all 7 layers (L7 → L1) in order", "Map each layer to a real device", "Practice one nstrace/capture check per layer"],
                    "question": "Why do we master all 7 OSI layers before NetScaler-specific topics?",
                    "answer": "NetScaler features sit on top of L1–L4/L7—knowing OSI tells you whether a bug is cabling, routing, TLS, or ADC policy.",
                    "track_hint": "Networking Fundamentals",
                    "flow": ["OSI Overview", "L7→L4 Stack", "L3→L1 Wire", "NetScaler Ready"],
                })
            else:
                g = DETAILED_LAYER_GUIDES[item["layer"]]
                topics.append({
                    "id": f"track_{item['id']}",
                    "name": g["title"],
                    "simple": g["simple"],
                    "example": g["example"],
                    "defs": LAYER_DEFINITIONS.get(item["layer"], {}),
                    "checks": g["checks"],
                    "question": g["question"],
                    "answer": g["answer"],
                    "track_hint": g["track_hint"],
                    "flow": g["flow"],
                })
        return topics

    if day_num == 1:
        topics = []
        for item in OSI_CURRICULUM:
            g = DETAILED_LAYER_GUIDES[item["layer"]]
            topics.append({
                "id": f"l{item['layer']}",
                "name": g["title"],
                "simple": g["simple"],
                "example": g["example"],
                "defs": LAYER_DEFINITIONS.get(item["layer"], {}),
                "checks": g["checks"],
                "question": g["question"],
                "answer": g["answer"],
                "track_hint": g["track_hint"],
                "flow": g["flow"],
            })
        return topics
    if day_num in DAY_MODULES:
        return DAY_MODULES[day_num]["topics"]
    raw_topics = current_day.get("topics") or [current_day.get("title", f"Day {day_num} Topic")]
    return [
        {
            "id": f"d{day_num}_t{i}",
            "name": t,
            "simple": f"Core focus for Day {day_num}: {t}.",
            "example": f"Triage a live {cand.get('target_stack', 'NetScaler/Citrix')} ticket involving {t}.",
            "defs": {"Day Objective": current_day.get("title", f"Day {day_num}")},
            "checks": ["Verify config & health state", "Capture baseline trace/logs", "Confirm symmetric routing"],
            "question": f"What is your first verification step when troubleshooting {t}?",
            "answer": "Confirm baseline reachability and logs/captures before modifying production bindings.",
            "track_hint": "NetScaler",
            "flow": ["Symptom", "Isolate Leg", "Verify Config", "Confirm Fix"],
        }
        for i, t in enumerate(raw_topics)
    ]

if st.session_state["studio_stage"] == "topics":
    day_topics = get_topics_for_day(day_num, current)
    day_done_count = sum(1 for t in day_topics if f"d{day_num}_{t['id']}" in st.session_state["completed_layers"])
    st.caption(f"Completed: {day_done_count}/{len(day_topics)}")
    day_subtitle = DAY_MODULES.get(day_num, {}).get("subtitle", current.get("title", ""))
    col_lesson, col_bot = st.columns([7, 4], gap="large")

    with col_lesson:
        st.subheader(f"Day {day_num} Topics")
        if day_subtitle:
            st.caption(day_subtitle)
        topic_choice = st.radio(
            f"Select Day {day_num} Topic",
            [t["name"] for t in day_topics],
            key=f"topic_radio_day_{day_num}",
            horizontal=True,
        )
        topic = next(t for t in day_topics if t["name"] == topic_choice)
        topic_key = f"d{day_num}_{topic['id']}"

        render_clickable_device_flow(topic_key, day_num if day_num <= 7 else 3, is_netscaler_topic=(topic.get("track_hint") == "NetScaler" and day_num >= 3))

        defs_preview = "; ".join(
            f"{k}: {v}" for k, v in list((topic.get("defs") or {}).items())[:2]
        )
        checks_preview = (topic.get("checks") or [""])[0]
        narration = (
            f"{topic['name']}. In plain words: {topic['simple']} "
            f"Real-world example: {topic['example']} "
            f"{'Key terms: ' + defs_preview + '. ' if defs_preview else ''}"
            f"{'First check: ' + checks_preview if checks_preview else ''}"
        )
        aud_key = hashlib.md5(f"{topic_key}_{email}".encode()).hexdigest()[:10]
        aud_path = generate_topic_audio(narration, aud_key)
        if aud_path:
            st.audio(aud_path)

        st.markdown(f"### {topic['name']}")
        st.markdown(f"**In plain words:** {topic['simple']}")
        st.markdown(f"**Real-world TAC example:** {topic['example']}")

        if topic.get("defs"):
            st.markdown("**Key Terms & Definitions (Plain English):**")
            for term, meaning in topic["defs"].items():
                st.markdown(f"- **{term}:** {meaning}")

        st.markdown("**What to check first:**")
        for chk in topic.get("checks", []):
            st.markdown(f"- {chk}")

        with st.expander(f"Check your understanding: {topic['question']}", expanded=True):
            st.write(topic["answer"])

        docs = [
            r for r in load_training_resources(track=topic.get("track_hint", "NetScaler"), verified_only=True)
            if r.get("URL", "").startswith("http")
        ]
        if docs:
            r = docs[0]
            st.markdown(f"**Reference:** [{r['Resource']}]({r['URL']})")

        if st.button(f"Mark Topic Complete ({topic['name'][:28]})", key=f"done_{topic_key}", type="primary"):
            st.session_state["completed_layers"].add(topic_key)
            st.rerun()

    with col_bot:
        st.subheader("🤖 TAC Study Bot")
        st.caption(f"Context: Day {day_num} — {topic['name']}")

        chat_container = st.container(height=340)
        with chat_container:
            if not st.session_state["qa_history"]:
                with st.chat_message("assistant", avatar="🤖"):
                    st.write(f"Ask me how {topic['name']} behaves in NetScaler/Citrix triage or request another example.")
            for msg in st.session_state["qa_history"]:
                avatar = "🤖" if msg["role"] == "assistant" else "🧑‍💻"
                with st.chat_message(msg["role"], avatar=avatar):
                    st.markdown(msg["content"])

        with st.form(f"bot_form_{topic_key}", clear_on_submit=True):
            q_text = st.text_input("Ask TAC Bot", placeholder="e.g. Give me a quick example of this layer")
            send = st.form_submit_button("Ask 🤖", type="primary", use_container_width=True)

        if send and q_text.strip():
            st.session_state["qa_history"].append({"role": "user", "content": q_text.strip()})
            ans = reply_from_layer_bot(q_text.strip(), day_num, topic["name"], topic)
            st.session_state["qa_history"].append({"role": "assistant", "content": ans})
            st.rerun()

    st.divider()
    all_done = day_done_count >= len(day_topics)
    if all_done:
        if st.button("All Topics Done — Start Day Assessment", type="primary"):
            st.session_state["studio_stage"] = "assessment"
            st.rerun()
    else:
        st.info("Complete all 7 OSI layers (L7 → L1) to unlock the Assessment screen at the end of your training.")

else:
    if st.button("← Back to Topics"):
        st.session_state["studio_stage"] = "topics"
        st.rerun()

    st.subheader(f"Day {day_num} Assessment (90% Pass Gate)")
    prog = get_day_progress(email, day_num)
    questions = json.loads(prog["questions_json"]) if (prog and prog["questions_json"]) else None
    if not questions:
        questions = generate_day_assessment(current, cand.get("target_stack", "netscaler"))
        save_day_questions(email, day_num, questions)

    answers = {}
    with st.form(f"day_{day_num}_exam"):
        for q in questions:
            st.markdown(f"**Q{q['id']}. {q['question']}**")
            answers[str(q["id"])] = st.radio(
                f"Q{q['id']}", q["options"], key=f"q_{day_num}_{q['id']}", label_visibility="collapsed"
            )
        done = st.form_submit_button("Submit Assessment", type="primary")

    if done:
        score_pct, details = grade_day_assessment(questions, answers)
        passed = record_assessment_result(email, day_num, score_pct, pass_mark=90.0)
        if passed:
            st.success(f"PASSED ({score_pct:.0f}%). Next day unlocked.")
        else:
            st.error(f"Score {score_pct:.0f}% — 90% required.")
        for item in details:
            st.markdown(f"{'✅' if item['is_right'] else '❌'} Q{item['id']}: {item['explanation']}")
