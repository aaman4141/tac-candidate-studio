from __future__ import annotations

import hashlib
import random
import time
from typing import Any, Callable

import streamlit as st
import streamlit.components.v1 as components


def render_focus_guard(session_prefix: str = "portal", height: int = 48) -> None:
    """Tracks tab switches / visibility changes in the browser for the active session."""
    components.html(
        f"""
        <div id="focus-banner-{session_prefix}"
             style="font-family:system-ui,-apple-system,sans-serif;font-size:13px;color:#92400e;
                    display:none;padding:8px 12px;border:1px solid #f59e0b;border-radius:6px;
                    background:#fffbeb;margin-bottom:4px;">
          Tab switch detected (<span id="blur-count-{session_prefix}">0</span>).
          Stay in the portal during theory &amp; knowledge checks.
        </div>
        <script>
          (() => {{
            const key = "tac_focus_blurs_{session_prefix}";
            let blurs = Number(window.sessionStorage.getItem(key) || "0");
            const banner = document.getElementById("focus-banner-{session_prefix}");
            const countEl = document.getElementById("blur-count-{session_prefix}");
            const sync = () => {{
              if (blurs > 0 && banner && countEl) {{
                countEl.textContent = String(blurs);
                banner.style.display = "block";
              }}
            }};
            sync();
            if (!window.__tacFocusBound_{session_prefix}) {{
              window.__tacFocusBound_{session_prefix} = true;
              document.addEventListener("visibilitychange", () => {{
                if (document.hidden) {{
                  blurs += 1;
                  window.sessionStorage.setItem(key, String(blurs));
                  sync();
                }}
              }});
            }}
          }})();
        </script>
        """,
        height=height,
    )


def _shuffled_options(
    options: list[str],
    answer_letter: str,
    seed_key: str,
) -> tuple[list[str], str]:
    """Deterministically shuffles MCQ options per candidate/question while preserving the right answer."""
    if not options:
        return [], answer_letter.strip().upper()

    parsed: list[tuple[str, str]] = []
    for idx, opt in enumerate(options):
        text = str(opt).strip()
        letter = chr(65 + idx)
        if len(text) >= 3 and text[0] in "ABCD" and text[1] in ").:":
            letter = text[0]
            body = text[2:].strip()
        elif text.startswith(("(A)", "(B)", "(C)", "(D)")):
            letter = text[1]
            body = text[3:].strip()
        else:
            body = text
        parsed.append((letter, body))

    orig_correct = answer_letter.strip().upper()[:1]
    correct_body = next((body for l, body in parsed if l == orig_correct), parsed[0][1])

    digest = hashlib.sha256(seed_key.encode("utf-8")).hexdigest()
    rng = random.Random(int(digest[:16], 16))
    bodies = [body for _, body in parsed]
    rng.shuffle(bodies)

    relabelled = [f"({chr(65 + i)}) {body}" for i, body in enumerate(bodies)]
    new_answer = next(
        (chr(65 + i) for i, body in enumerate(bodies) if body == correct_body),
        orig_correct,
    )
    return relabelled, new_answer


def is_day_unlocked(
    day_item: dict[str, Any],
    all_days: list[dict[str, Any]],
    completed_days: set[int],
) -> tuple[bool, str]:
    """Enforces Networking completion before Core NetScaler days unlock."""
    day_num = int(day_item.get("day", 1))
    phase = str(day_item.get("phase", "")).lower()
    is_netscaler_phase = "netscaler" in phase or "citrix" in phase

    if is_netscaler_phase:
        networking_days = [
            int(d.get("day", 0))
            for d in all_days
            if "netscaler" not in str(d.get("phase", "")).lower()
            and "citrix" not in str(d.get("phase", "")).lower()
            and int(d.get("day", 0)) < day_num
        ]
        missing = [d for d in networking_days if d not in completed_days]
        if missing:
            return False, f"Complete Networking days first ({', '.join(f'Day {d}' for d in missing)}) before Core NetScaler."

    if day_num > 1 and (day_num - 1) not in completed_days:
        return False, f"Complete Day {day_num - 1} assessment & checks to unlock Day {day_num}."

    return True, ""


def render_topic_with_checks(
    *,
    candidate_email: str,
    day_num: int,
    topic_idx: int,
    topic: dict[str, Any],
    min_read_sec: int = 20,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> bool:
    """Renders theory, diagram/audio hooks, dwell timer, and gated inline checkpoints."""
    email_tag = (candidate_email or "anon").strip().lower()
    topic_title = topic.get("topic", f"Topic {topic_idx + 1}")
    dwell_key = f"opened_at_{email_tag}_{day_num}_{topic_idx}"
    passed_key = f"topic_passed_{email_tag}_{day_num}_{topic_idx}"

    st.session_state.setdefault(dwell_key, time.time())
    st.session_state.setdefault(passed_key, False)
    st.session_state.setdefault("attention_telemetry", [])

    st.subheader(f"Topic {topic_idx + 1}: {topic_title}")

    if topic.get("theory"):
        st.markdown(topic["theory"])

    key_points = topic.get("key_points") or []
    if key_points:
        with st.expander("Key Takeaways", expanded=False):
            for kp in key_points:
                st.markdown(f"- {kp}")

    elapsed = time.time() - float(st.session_state[dwell_key])
    remaining = max(0, int(min_read_sec - elapsed))
    ready_to_check = remaining == 0

    if not ready_to_check:
        st.caption(f"Active reading timer: review the theory & diagram for {remaining}s before checking answers.")

    checkpoints = topic.get("checkpoints") or []
    if not checkpoints:
        st.session_state[passed_key] = True
        return True

    all_passed = True
    for qi, cp in enumerate(checkpoints):
        q_base = f"{email_tag}_d{day_num}_t{topic_idx}_q{qi}"
        ok_key = f"cp_ok_{q_base}"
        att_key = f"cp_att_{q_base}"
        first_try_key = f"cp_first_ok_{q_base}"

        st.session_state.setdefault(ok_key, False)
        st.session_state.setdefault(att_key, 0)
        st.session_state.setdefault(first_try_key, None)

        options, correct_letter = _shuffled_options(
            list(cp.get("options") or []),
            str(cp.get("answer", "A")),
            seed_key=q_base,
        )
        explanation = str(cp.get("explanation", "")).strip()

        st.markdown(f"**Knowledge Check {qi + 1}:** {cp.get('question', '')}")
        choice = st.radio(
            "Choose one option:",
            options,
            index=None,
            key=f"radio_{q_base}",
            disabled=bool(st.session_state[ok_key]),
        )

        if not st.session_state[ok_key]:
            if st.button("Check Answer", key=f"btn_{q_base}", disabled=not ready_to_check):
                st.session_state[att_key] += 1
                attempts = int(st.session_state[att_key])

                if choice is None:
                    st.warning("Select an option first.")
                else:
                    picked = choice.strip().lstrip("(")[:1].upper()
                    is_correct = picked == correct_letter
                    if st.session_state[first_try_key] is None:
                        st.session_state[first_try_key] = is_correct

                    event = {
                        "candidate_email": email_tag,
                        "day": day_num,
                        "topic_idx": topic_idx,
                        "topic": topic_title,
                        "question_idx": qi,
                        "attempts": attempts,
                        "dwell_sec": round(elapsed, 1),
                        "correct": is_correct,
                        "first_try_correct": bool(st.session_state[first_try_key]),
                        "ts": time.time(),
                    }
                    st.session_state["attention_telemetry"].append(event)
                    if on_event is not None:
                        on_event(event)

                    if is_correct:
                        st.session_state[ok_key] = True
                        st.success(f"Correct ({attempts} attempt(s)). {explanation}")
                        st.rerun()
                    else:
                        st.error(
                            f"Not quite ({attempts} attempt(s)). Re-read the theory above and try again."
                        )
        else:
            st.success(f"Verified in {st.session_state[att_key]} attempt(s). {explanation}")

        if not st.session_state[ok_key]:
            all_passed = False

    st.session_state[passed_key] = all_passed
    return all_passed
