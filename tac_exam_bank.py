import json
from pathlib import Path

CUSTOM_BANK_PATH = Path("/Users/ayushaman/engineer-trainer-ai/tac_exam_questions.json")

DEFAULT_EXAM_BANK = {
    "netscaler": [
        {
            "id": "ns_1",
            "domain": "Packet Flow & PCBs",
            "source": "NetScaler Docs + TAC Triage",
            "question": "A client hits a NetScaler VIP and gets an immediate RST, while backend servers show zero incoming connections. What is the strongest first hypothesis?",
            "options": [
                "Front-end TCP/policy rejection or VIP/service state issue before SNIP egress",
                "Corrupted VDA machine account password",
                "StoreFront STA clock skew of 2 seconds",
                "Browser cookie size exceeding 64 KB",
            ],
            "answer": "Front-end TCP/policy rejection or VIP/service state issue before SNIP egress",
            "explanation": "Split-leg forwarding separates front-end (client-to-VIP) and back-end (SNIP-to-server) PCBs. Correlate both legs in nstrace before blaming backend apps.",
        },
        {
            "id": "ns_2",
            "domain": "TLS & SNI",
            "source": "NetScaler SSL Docs + TAC Field Notes",
            "question": "After an upgrade, one hostname on a shared SSL VIP fails TLS handshake while another works. What should you check first?",
            "options": [
                "SNI certificate binding, cert-key chain linking, and SSL profile cipher overlap",
                "Disable ARP on the NSIP",
                "Change LACP mode from active to static on all trunks",
                "Delete all persistence monitors",
            ],
            "answer": "SNI certificate binding, cert-key chain linking, and SSL profile cipher overlap",
            "explanation": "Hostname-specific TLS failures on shared VIPs usually trace to SNI bindings, expired/unlinked intermediates, or cipher mismatches.",
        },
        {
            "id": "ns_3",
            "domain": "Routing & Asymmetry",
            "source": "CTX109304 / nstrace Guide",
            "question": "When collecting evidence for a suspected asymmetric routing issue on NetScaler, what pairing is essential?",
            "options": [
                "Filtered nstrace covering both client/VIP and SNIP/server legs plus techsupport",
                "Only a screenshot of the dashboard summary",
                "Client browser history export",
                "Clearing newnslog before capture",
            ],
            "answer": "Filtered nstrace covering both client/VIP and SNIP/server legs plus techsupport",
            "explanation": "TAC triage relies on correlating both sides of the flow alongside ns.conf, counters, and logs.",
        },
    ],
    "citrix_daas": [
        {
            "id": "daas_1",
            "domain": "HDX / Session Launch",
            "source": "Citrix DaaS Docs + TAC Triage",
            "question": "Users enumerate resources in Workspace, but desktop launches fail intermittently with ticket/launch errors. Which dependency belongs on your primary checklist?",
            "options": [
                "STA availability, NTP time sync, and Gateway/StoreFront callback reachability",
                "Replacing SFP+ transceivers on the print server",
                "Disabling TLS on external Gateway VIPs",
                "Renaming the Delivery Controller NetBIOS suffix",
            ],
            "answer": "STA availability, NTP time sync, and Gateway/StoreFront callback reachability",
            "explanation": "Launch failures after enumeration commonly point to STA/ticket validation, clock drift, or ICA proxy/callback routing.",
        },
        {
            "id": "daas_2",
            "domain": "VDA Health & Diagnostics",
            "source": "Citrix Scout / Supportability Docs",
            "question": "Which built-in toolkit is best suited for collecting VDA registration, health checks, and cleanup diagnostics during TAC escalation?",
            "options": [
                "Citrix Scout and the Supportability Pack",
                "nsconmsg -K only",
                "Browser DevTools Lighthouse",
                "MBR repair utility",
            ],
            "answer": "Citrix Scout and the Supportability Pack",
            "explanation": "Scout and the Supportability Pack standardize VDA/deployment diagnostics for faster TAC correlation.",
        },
        {
            "id": "daas_3",
            "domain": "Trace Capture",
            "source": "CTX111961 CDFControl",
            "question": "What is CDFControl primarily used for during Citrix/DaaS troubleshooting?",
            "options": [
                "Capturing and parsing component-level ETW/CDF traces during a reproduction window",
                "Flashing BIOS firmware on hypervisor hosts",
                "Calculating CIDR subnet masks",
                "Managing BGP communities",
            ],
            "answer": "Capturing and parsing component-level ETW/CDF traces during a reproduction window",
            "explanation": "Timed CDF traces around a known failure timestamp expose auth, broker, and HDX handoff errors.",
        },
    ],
}


def load_exam_bank(track: str) -> list[dict]:
    key = "citrix_daas" if track in ("citrix", "citrix_daas", "daas") else "netscaler"
    questions = list(DEFAULT_EXAM_BANK[key])
    if CUSTOM_BANK_PATH.exists():
        try:
            extra = json.loads(CUSTOM_BANK_PATH.read_text(encoding="utf-8"))
            if isinstance(extra, dict) and isinstance(extra.get(key), list):
                questions.extend(extra[key])
        except Exception:
            pass
    return questions
