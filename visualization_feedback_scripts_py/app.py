"""Streamlit entry point for the TeachCL lesson-plan co-design assistant."""

import base64
import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timezone
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import streamlit as st

from conversation_export import (
    build_analysis_record, build_conversation_record, build_session_record,
    build_session_xlsx, utc_now,
)
from database import get_pool, load_or_create_session, save_analysis, save_message
from feedback_generator import generate_feedback
from interaction_tracker import code_interaction
from llm_client import MODEL_NAME, conversation_input, stream_openai
from pattern_detector import detect_interaction_pattern
from prompts import CHATBOT_PROMPT
from scaffold_selector import select_scaffold
from visualization.percentage_chart import render_percentage_doughnut_chart


STUDY_ID_RE = re.compile(
    r"^(?P<study_group>control|VF|RP)_P_(?P<participant_id>\d+)_(?P<study_phase>pretest|SESSION1|SESSION2|SESSION3|posttest)_(?P<run_label>RUN1)$"
)


def _conversation_record(status="in_progress"):
    return build_conversation_record(
        st.session_state.conversation_history,
        st.session_state.participant_id,
        st.session_state.research_session_id,
        st.session_state.session_started_at,
        status=status,
    )


def _persist_analysis(record, status):
    if database_pool:
        save_analysis(database_pool, study_id, record, status)


def _render_auto_download(record):
    """Package the JSON and Excel exports under the SoSci session ID."""
    session_run_id = str(record.get("session_run_id") or record["session_id"])
    folder_name = f"{session_run_id}_data"
    workbook_name = f"{session_run_id}.xlsx"
    json_name = f"{session_run_id}.json"
    zip_buffer = BytesIO()
    with ZipFile(zip_buffer, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr(f"{folder_name}/{workbook_name}", build_session_xlsx(record))
        archive.writestr(
            f"{folder_name}/{json_name}",
            json.dumps(record, ensure_ascii=False, indent=2) + "\n",
        )
    zip_bytes = zip_buffer.getvalue()
    zip_name = f"{folder_name}.zip"
    if not st.session_state.get("download_dispatched"):
        encoded_zip = base64.b64encode(zip_bytes).decode("ascii")
        st.components.v1.html(
            "<script>(function(){const raw=atob('" + encoded_zip + "');"
            "const bytes=Uint8Array.from(raw,c=>c.charCodeAt(0));"
            "const url=URL.createObjectURL(new Blob([bytes],{type:'application/zip'}));"
            "const page=window.parent.document;const a=page.createElement('a');"
            "a.href=url;a.download='" + zip_name + "';a.style.display='none';"
            "page.body.appendChild(a);a.click();a.remove();"
            "setTimeout(()=>URL.revokeObjectURL(url),1500);})();</script>",
            height=0,
        )
        st.session_state.download_dispatched = True


st.set_page_config(page_title="TeachCL Co-design Assistant", layout="centered")
st.title("TeachCL Co-design Assistant")
st.caption("Co-design a lesson plan with AI, then review feedback and a visual reflection aid.")
st.markdown(
    """
    <style>
    div[data-testid="stChatMessage"][aria-label="Chat message from user"] {
        flex-direction: row-reverse;
        justify-content: flex-start;
    }
    div[data-testid="stChatMessage"][aria-label="Chat message from user"] > div:last-child {
        flex: 0 1 auto;
        width: fit-content;
        max-width: min(78%, 48rem);
        padding: 0.65rem 0.9rem;
        border-radius: 1rem;
        background: #e8f1ff;
    }
    div[data-testid="stChatMessage"][aria-label="Chat message from assistant"] > div:last-child {
        flex: 0 1 auto;
        width: fit-content;
        max-width: min(88%, 54rem);
        padding: 0.65rem 0.9rem;
        border-radius: 1rem;
        background: #f3f4f6;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

study_id = str(st.query_params.get("session_run_id", "")).strip()
study_id_match = STUDY_ID_RE.fullmatch(study_id)
if not study_id_match:
    st.error(
        "This chatbot must be opened from the SoSci Survey link containing a valid "
        "session_run_id."
    )
    st.stop()

study_id_fields = study_id_match.groupdict()
database_url = os.environ.get("DATABASE_URL", "").strip()
database_required = os.environ.get("DATABASE_REQUIRED", "false").strip().lower() in {
    "1", "true", "yes",
}
sosci_link_secret = os.environ.get("SOSCI_LINK_SECRET", "")
link_signature = str(st.query_params.get("signature", ""))
if sosci_link_secret:
    expected_signature = hmac.new(
        sosci_link_secret.encode("utf-8"),
        study_id.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(link_signature, expected_signature):
        st.error("The SoSci link signature is missing or invalid.")
        st.stop()
elif database_required:
    st.error("SOSCI_LINK_SECRET must be configured for database-backed participant sessions.")
    st.stop()

try:
    database_pool = get_pool(database_url)
    if database_pool:
        stored_session = load_or_create_session(
            database_pool,
            study_id,
            study_id_fields["participant_id"],
            study_id_fields["study_group"],
            study_id_fields["study_phase"],
            study_id_fields["run_label"],
            datetime.now(timezone.utc).isoformat(),
        )
    else:
        stored_session = {
            "created": True,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "status": "in_progress",
            "analysis": None,
            "messages": [],
        }
except Exception as error:
    st.error(f"Could not connect to the research database: {type(error).__name__}.")
    st.stop()

if database_pool is None:
    if database_required:
        st.error("Server storage is required but PostgreSQL is not configured.")
        st.stop()
    st.warning(
        "PostgreSQL is not configured in this environment. This session will not be "
        "persisted on the server."
    )

if st.session_state.get("active_study_id") != study_id:
    saved_analysis = stored_session.get("analysis") or None
    saved_stages = {}
    if saved_analysis:
        if saved_analysis.get("code_status") == "complete":
            saved_stages["coding"] = saved_analysis.get("interaction_codes")
        if saved_analysis.get("pattern_status") == "complete":
            saved_stages["pattern"] = {
                "pattern": (saved_analysis.get("pattern") or {}).get("name"),
                "pattern_label": (saved_analysis.get("pattern") or {}).get("label"),
                "confidence": (saved_analysis.get("pattern") or {}).get("confidence"),
                "evidence": saved_analysis.get("evidence"),
            }
        if saved_analysis.get("feedback_generated"):
            saved_stages["feedback"] = {
                "feedback": saved_analysis.get("feedback_text") or "",
                "validation": (saved_analysis.get("feedback_features") or {}).get(
                    "validation", {"is_valid": True, "errors": []}
                ),
            }

    st.session_state.active_study_id = study_id
    st.session_state.participant_id = study_id_fields["participant_id"]
    st.session_state.research_session_id = study_id
    st.session_state.conversation_history = stored_session["messages"]
    st.session_state.session_started_at = stored_session["started_at"]
    st.session_state.analysis_record = saved_analysis
    st.session_state.analysis_stage = saved_stages
    st.session_state.analysis = (
        {"feedback": saved_stages["feedback"]} if "feedback" in saved_stages else None
    )
    st.session_state.chart_bytes = None
    visualization_data = (saved_analysis or {}).get("visualization") or {}
    if visualization_data.get("total", 0) > 0:
        st.session_state.chart_bytes = render_percentage_doughnut_chart(visualization_data)
    st.session_state.collaboration_completed = stored_session["status"] == "completed"
    st.session_state.completed_session_record = None
    st.session_state.storage_error = False
    if st.session_state.collaboration_completed and saved_analysis:
        st.session_state.completed_session_record = build_session_record(
            _conversation_record(status="completed"), saved_analysis
        )
    st.session_state.download_dispatched = st.session_state.collaboration_completed
    if "api_key" not in st.session_state:
        st.session_state.api_key = ""

with st.sidebar:
    st.header("Connection")
    st.caption(f"Model: `{MODEL_NAME}`")
    api_key = st.text_input(
        "OpenAI API key", type="password", key="api_key", placeholder="sk-...",
        help="Used for this browser session and not written to project files.",
    )

for message in st.session_state.conversation_history:
    if message.get("role") in {"user", "assistant"}:
        with st.chat_message(message["role"]):
            st.markdown(message.get("content", ""))

if not api_key:
    st.info("Enter your OpenAI API key in the sidebar to start.")

user_input = st.chat_input(
    "Share your instructional design ideas…",
    disabled=(
        not api_key
        or st.session_state.collaboration_completed
        or st.session_state.get("storage_error", False)
    ),
)
if user_input:
    timestamp = datetime.now(timezone.utc).isoformat()
    user_message = {"role": "user", "content": user_input, "timestamp": timestamp}
    if database_pool:
        try:
            save_message(
                database_pool,
                study_id,
                len(st.session_state.conversation_history) + 1,
                user_message["role"],
                user_message["content"],
                user_message["timestamp"],
            )
        except Exception as error:
            st.error(f"Could not save your message to the research database: {type(error).__name__}.")
            st.stop()
    st.session_state.conversation_history.append(user_message)
    with st.chat_message("user"):
        st.markdown(user_input)
    streamed_chunks = []

    def _response_chunks():
        for chunk in stream_openai(
            system_prompt=CHATBOT_PROMPT,
            user_input=conversation_input(st.session_state.conversation_history),
            api_key=api_key,
        ):
            streamed_chunks.append(chunk)
            yield chunk

    try:
        with st.chat_message("assistant"):
            reply = st.write_stream(_response_chunks, cursor="▌")
    except Exception as error:
        if streamed_chunks:
            partial_reply = "".join(streamed_chunks)
            partial_message = {
                "role": "assistant", "content": partial_reply,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "partial": True,
            }
            st.session_state.conversation_history.append(partial_message)
            if database_pool:
                try:
                    save_message(
                        database_pool,
                        study_id,
                        len(st.session_state.conversation_history),
                        partial_message["role"],
                        partial_message["content"],
                        partial_message["timestamp"],
                        partial=True,
                    )
                except Exception as storage_error:
                    st.session_state.storage_error = True
                    st.error(f"The partial response could not be saved: {type(storage_error).__name__}.")
        st.error(f"Could not generate a response: {error}")
    else:
        assistant_message = {
            "role": "assistant", "content": reply,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        st.session_state.conversation_history.append(assistant_message)
        if database_pool:
            try:
                save_message(
                    database_pool,
                    study_id,
                    len(st.session_state.conversation_history),
                    assistant_message["role"],
                    assistant_message["content"],
                    assistant_message["timestamp"],
                )
            except Exception as error:
                st.session_state.storage_error = True
                st.error(
                    "The AI response was generated, but could not be saved to the "
                    f"research database: {type(error).__name__}. Please stop here and contact the research team."
                )

st.divider()
st.subheader("Review this collaboration")
st.write("Generate a reflection and visual summary after you finish co-designing the lesson plan.")
has_teacher_turn = any(m.get("role") == "user" for m in st.session_state.conversation_history)
if st.button(
    "Finish collaboration and generate reflection",
    disabled=(
        not api_key
        or not has_teacher_turn
        or st.session_state.collaboration_completed
        or st.session_state.get("storage_error", False)
    ),
):
    history = st.session_state.conversation_history
    if st.session_state.analysis_record is None:
        st.session_state.analysis_record = build_analysis_record(
            st.session_state.participant_id,
            st.session_state.research_session_id,
            st.session_state.session_started_at,
        )
        st.session_state.analysis_record["analysis_timestamp"] = utc_now()
        st.session_state.analysis_stage = {}
    record = st.session_state.analysis_record
    stages = st.session_state.analysis_stage
    if database_pool and not stages:
        _persist_analysis(record, "in_progress")
    current_stage = "initialization"
    try:
        with st.spinner("Analyzing the collaboration and preparing feedback…"):
            current_stage = "interaction coding"
            if "coding" not in stages:
                coding = code_interaction(history, api_key=api_key)
                stages["coding"] = coding
                record["code_status"] = "complete"
                record["interaction_codes"] = coding
                _persist_analysis(record, "in_progress")
            coding = stages["coding"]

            current_stage = "interaction pattern detection"
            if "pattern" not in stages:
                pattern = detect_interaction_pattern(history, coding_result=coding, api_key=api_key)
                stages["pattern"] = pattern
                record["pattern_status"] = "complete"
                record["pattern"] = {
                    "name": pattern.get("pattern"),
                    "label": pattern.get("pattern_label"),
                    "confidence": pattern.get("confidence"),
                }
                record["evidence"] = pattern.get("evidence")
                _persist_analysis(record, "in_progress")
            pattern = stages["pattern"]

            current_stage = "visualization"
            scaffold = select_scaffold(coding)
            chart_data = scaffold["data"]
            if st.session_state.chart_bytes is None:
                st.session_state.chart_bytes = render_percentage_doughnut_chart(chart_data)
            record["visualization"] = {
                "type": scaffold["visualization_type"],
                **chart_data,
            }
            _persist_analysis(record, "in_progress")

            current_stage = "feedback generation"
            if "feedback" not in stages:
                feedback = generate_feedback(
                    conversation_history=history,
                    pattern_result=pattern,
                    interaction_codes=coding,
                    api_key=api_key,
                )
                stages["feedback"] = feedback
                record["feedback_status"] = "complete"
                record["feedback_generated"] = True
                record["feedback_text"] = feedback.get("feedback")
                record["feedback_features"] = {
                    "validation": feedback.get("validation"),
                }
                record["analysis_status"] = "complete"
                _persist_analysis(record, "in_progress")

            st.session_state.analysis = {
                "feedback": stages["feedback"],
            }
            current_stage = "record preparation"
            completed_record = build_session_record(
                _conversation_record(status="completed"), record
            )
            record["completed_at"] = completed_record["completed_at"]
            st.session_state.completed_session_record = completed_record
            st.session_state.collaboration_completed = True
            _persist_analysis(record, "completed")
    except Exception as error:
        record["analysis_status"] = "partial"
        record["last_error_stage"] = current_stage
        record["last_error_type"] = type(error).__name__
        try:
            _persist_analysis(record, "analysis_partial")
        except Exception:
            pass
        error_detail = str(error).replace(api_key, "[redacted]") if api_key else str(error)
        error_detail = error_detail[:500] or "No additional error details were returned."
        st.error(
            f"Analysis failed during {current_stage} ({type(error).__name__}): {error_detail}. "
            "Your conversation is still available; please retry."
        )

analysis = st.session_state.analysis
if analysis or st.session_state.chart_bytes:
    st.divider()
    st.subheader("Visual reflection")
    if st.session_state.chart_bytes:
        st.image(st.session_state.chart_bytes, use_container_width=True)
    else:
        st.info("No coded collaboration behaviours were available for the chart.")
    st.caption("The chart summarizes observable interaction frequencies and is not a rating of teaching ability.")
    if analysis:
        st.subheader("Feedback on our collaboration")
        feedback = analysis["feedback"]
        st.markdown(feedback["feedback"])
        if not feedback["validation"]["is_valid"]:
            st.caption("Formatting note: " + " ".join(feedback["validation"]["errors"]))
    elif st.session_state.chart_bytes:
        st.info("The visualization is ready. Feedback generation did not finish; retry the collaboration analysis to complete it.")
    if st.session_state.get("completed_session_record"):
        _render_auto_download(st.session_state.completed_session_record)
