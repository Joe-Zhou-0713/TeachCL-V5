"""Streamlit entry point for the TeachCL lesson-plan co-design assistant."""

import base64
import json
import os
import secrets
import uuid
from datetime import datetime, timezone
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import streamlit as st

from conversation_export import (
    build_analysis_record, build_conversation_record, build_session_record,
    build_session_xlsx, format_session_text, utc_now,
)
from feedback_generator import generate_feedback
from interaction_tracker import code_interaction
from llm_client import MODEL_NAME, conversation_input, stream_openai
from pattern_detector import detect_interaction_pattern
from postgres_store import (
    allocate_attempt,
    save_session_record,
)
from prompts import CHATBOT_PROMPT
from sosci_context import SoSciContextError, read_sosci_context
from visualization.percentage_chart import (
    build_percentage_chart_data,
    render_percentage_doughnut_chart,
)


def _conversation_record(status="in_progress"):
    record = build_conversation_record(
        st.session_state.conversation_history,
        st.session_state.participant_id,
        st.session_state.research_session_id,
        st.session_state.session_started_at,
        status=status,
    )
    if sosci_context:
        record["study_context"] = {
            **sosci_context.to_record(),
            "sosci_session_run_id": sosci_context.session_run_id,
            "session_run_id": st.session_state.research_session_id,
            "filename_prefix": st.session_state.attempt_prefix,
            "attempt_number": st.session_state.attempt_number,
        }
        record["filename_prefix"] = st.session_state.attempt_prefix
    return record


def _persist_record(record):
    """Save research records before continuing. Standalone sessions stay local."""
    if not sosci_context:
        return True
    try:
        save_session_record(record)
    except Exception as error:
        # Keep connection details and transcript contents out of the UI.
        st.session_state.database_saved = False
        st.session_state.database_error = type(error).__name__
        return False
    st.session_state.database_saved = True
    st.session_state.database_error = None
    st.session_state.database_saved_at = utc_now()
    return True


def _render_auto_download(record):
    """Package the three requested files in a named folder and download as ZIP."""
    participant_id = str(record["participant_id"])
    file_stem = str(record.get("filename_prefix") or participant_id)
    folder_name = f"{file_stem}_data"
    workbook_name = f"{file_stem}.xlsx"
    json_name = f"{file_stem}.json"
    text_name = f"{file_stem}.txt"
    zip_buffer = BytesIO()
    with ZipFile(zip_buffer, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr(f"{folder_name}/{workbook_name}", build_session_xlsx(record))
        archive.writestr(
            f"{folder_name}/{json_name}",
            json.dumps(record, ensure_ascii=False, indent=2) + "\n",
        )
        archive.writestr(f"{folder_name}/{text_name}", format_session_text(record))
    zip_bytes = zip_buffer.getvalue()
    zip_name = f"{folder_name}.zip"
    if not st.session_state.get("download_dispatched"):
        encoded_zip = base64.b64encode(zip_bytes).decode("ascii")
        st.iframe(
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

api_key = os.environ.get("OPENAI_API_KEY", "").strip()
if not api_key:
    st.error("The study OpenAI key is not configured. Please contact the study team.")
    st.stop()

require_sosci = os.environ.get("TEACHCL_REQUIRE_SOSCI", "true").lower() == "true"
try:
    query = {key: st.query_params.get_all(key) for key in st.query_params}
    sosci_context = read_sosci_context(
        query, secret=os.environ.get("TEACHCL_SOSCI_HMAC_SECRET", "")
    )
except SoSciContextError as error:
    st.error(f"This SoSci chatbot link is incomplete or inconsistent: {error}")
    st.stop()
if require_sosci and not sosci_context:
    st.error("Please open this chatbot from the study questionnaire.")
    st.stop()

context_key = sosci_context if sosci_context else None
previous_context_key = st.session_state.get("_participant_context_key", "__unset__")
if previous_context_key != "__unset__" and previous_context_key != context_key:
    # Do not let a conversation from one SoSci task carry into another phase.
    for key in (
        "conversation_history", "analysis", "chart_bytes", "collaboration_completed",
        "analysis_record", "analysis_stage", "completed_session_record",
        "download_dispatched", "session_started_at", "participant_id",
        "research_session_id", "database_saved", "database_error",
        "database_saved_at", "attempt_number", "attempt_prefix",
        "pending_reply", "pending_save",
    ):
        st.session_state.pop(key, None)
st.session_state["_participant_context_key"] = context_key

st.title("TeachCL Co-design Assistant")
st.caption("Co-design a lesson plan with AI, then review feedback and a visual reflection aid.")

if "research_session_id" not in st.session_state:
    if sosci_context:
        try:
            run_id, number, prefix = allocate_attempt(sosci_context)
        except Exception:
            st.error("The study database is unavailable. Please contact the study team and try again later.")
            st.stop()
        st.session_state.research_session_id = run_id
        st.session_state.attempt_number = number
        st.session_state.attempt_prefix = prefix
    else:
        st.session_state.research_session_id = uuid.uuid4().hex

defaults = {
    "conversation_history": [],
    "session_started_at": datetime.now(timezone.utc).isoformat(),
    "participant_id": (
        sosci_context.participant_code
        if sosci_context
        else str(secrets.randbelow(900_000_000) + 100_000_000)
    ),
    "analysis": None,
    "chart_bytes": None,
    "collaboration_completed": False,
    "analysis_record": None,
    "analysis_stage": {},
    "completed_session_record": None,
    "download_dispatched": False,
    "database_saved": None,
    "database_error": None,
    "database_saved_at": None,
    "pending_reply": False,
    "pending_save": False,
}
for key, default in defaults.items():
    if key not in st.session_state:
        st.session_state[key] = default

with st.sidebar:
    st.header("Connection")
    st.caption(f"Model: `{MODEL_NAME}`")
    if not sosci_context and st.button("Start a new conversation"):
        st.session_state.conversation_history = []
        st.session_state.participant_id = (
            sosci_context.participant_code
            if sosci_context
            else str(secrets.randbelow(900_000_000) + 100_000_000)
        )
        st.session_state.research_session_id = uuid.uuid4().hex
        st.session_state.session_started_at = datetime.now(timezone.utc).isoformat()
        st.session_state.analysis = None
        st.session_state.chart_bytes = None
        st.session_state.collaboration_completed = False
        st.session_state.analysis_record = None
        st.session_state.analysis_stage = {}
        st.session_state.completed_session_record = None
        st.session_state.download_dispatched = False
        st.session_state.database_saved = None
        st.session_state.database_error = None
        st.session_state.database_saved_at = None
        st.session_state.pending_reply = False
        st.session_state.pending_save = False
        st.rerun()

for message in st.session_state.conversation_history:
    if message.get("role") in {"user", "assistant"}:
        with st.chat_message(message["role"]):
            st.markdown(message.get("content", ""))

generate_pending = False
if st.session_state.pending_save:
    st.error("The study database could not save the latest messages. Please retry.")
    if st.button("Retry saving messages"):
        if _persist_record(_conversation_record(status="in_progress")):
            st.session_state.pending_save = False
            generate_pending = st.session_state.pending_reply
    if st.session_state.pending_save:
        st.stop()

try:
    max_turns = max(1, int(os.environ.get("TEACHCL_MAX_TURNS", "50")))
except ValueError:
    st.error("The study turn limit is not configured correctly.")
    st.stop()
turn_count = sum(m.get("role") == "user" for m in st.session_state.conversation_history)
if turn_count >= max_turns:
    st.info("The conversation has reached its turn limit. You can generate your reflection.")
user_input = st.chat_input(
    "Share your instructional design ideas…",
    max_chars=8000,
    disabled=st.session_state.collaboration_completed or turn_count >= max_turns or st.session_state.pending_reply,
)
if user_input:
    timestamp = datetime.now(timezone.utc).isoformat()
    st.session_state.conversation_history.append({"role": "user", "content": user_input, "timestamp": timestamp})
    with st.chat_message("user"):
        st.markdown(user_input)
    st.session_state.pending_reply = True
    if not _persist_record(_conversation_record(status="in_progress")):
        st.session_state.pending_save = True
        st.rerun()
    generate_pending = True

if generate_pending:
    streamed_chunks = []

    def _response_chunks():
        for chunk in stream_openai(
            system_prompt=CHATBOT_PROMPT,
            user_input=conversation_input(st.session_state.conversation_history),
        ):
            streamed_chunks.append(chunk)
            yield chunk

    try:
        with st.chat_message("assistant"):
            reply = st.write_stream(_response_chunks, cursor="▌")
        st.session_state.conversation_history.append({
            "role": "assistant", "content": reply,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        st.session_state.pending_reply = False
        if not _persist_record(_conversation_record(status="in_progress")):
            st.session_state.pending_save = True
            st.rerun()
    except Exception as error:
        st.session_state.pending_reply = False
        if streamed_chunks:
            partial_reply = "".join(streamed_chunks)
            st.session_state.conversation_history.append({
                "role": "assistant", "content": partial_reply,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "partial": True,
            })
            if not _persist_record(_conversation_record(status="partial")):
                st.session_state.pending_save = True
        st.error("Could not generate a response. Please contact the study team or continue the conversation.")

st.divider()
st.subheader("Review this collaboration")
st.write("Generate a reflection and visual summary after you finish co-designing the lesson plan.")
has_teacher_turn = any(m.get("role") == "user" for m in st.session_state.conversation_history)
if st.button(
    "Finish collaboration and generate reflection",
    disabled=not has_teacher_turn or st.session_state.collaboration_completed or st.session_state.pending_save,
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
    current_stage = "initialization"
    try:
        with st.spinner("Analyzing the collaboration and preparing feedback…"):
            current_stage = "interaction coding"
            if "coding" not in stages:
                coding = code_interaction(history)
                stages["coding"] = coding
                record["code_status"] = "complete"
                record["interaction_codes"] = coding
            coding = stages["coding"]

            current_stage = "interaction pattern detection"
            if "pattern" not in stages:
                pattern = detect_interaction_pattern(history, coding_result=coding)
                stages["pattern"] = pattern
                record["pattern_status"] = "complete"
                record["pattern"] = {
                    "name": pattern.get("pattern"),
                    "label": pattern.get("pattern_label"),
                    "confidence": pattern.get("confidence"),
                }
                record["evidence"] = pattern.get("evidence")
            pattern = stages["pattern"]

            current_stage = "visualization"
            chart_data = build_percentage_chart_data(coding)
            if st.session_state.chart_bytes is None:
                st.session_state.chart_bytes = render_percentage_doughnut_chart(chart_data)
            record["visualization"] = {
                "type": "percentage_doughnut",
                **chart_data,
            }

            current_stage = "feedback generation"
            if "feedback" not in stages:
                feedback = generate_feedback(
                    conversation_history=history,
                    pattern_result=pattern,
                    interaction_codes=coding,
                )
                stages["feedback"] = feedback
                record["feedback_status"] = "complete"
                record["feedback_generated"] = True
                record["feedback_text"] = feedback.get("feedback")
                record["feedback_features"] = {
                    "validation": feedback.get("validation"),
                }
                record["analysis_status"] = "complete"

            st.session_state.analysis = {
                "feedback": stages["feedback"],
            }
            current_stage = "record preparation"
            completed_record = build_session_record(
                _conversation_record(status="completed"), record
            )
            if sosci_context:
                conversation = _conversation_record(status="completed")
                completed_record["study_context"] = conversation["study_context"]
                completed_record["filename_prefix"] = conversation["filename_prefix"]
            st.session_state.completed_session_record = completed_record
            _persist_record(completed_record)
            st.session_state.collaboration_completed = True
    except Exception as error:
        record["analysis_status"] = "partial"
        record["last_error_stage"] = current_stage
        record["last_error_type"] = type(error).__name__
        st.error(
            f"Analysis failed during {current_stage} ({type(error).__name__}). "
            "Your conversation is still available; please retry."
        )

analysis = st.session_state.analysis
if analysis or st.session_state.chart_bytes:
    st.divider()
    st.subheader("Visual reflection")
    if st.session_state.chart_bytes:
        st.image(st.session_state.chart_bytes, width="stretch")
        st.caption("Percentages show the distribution of recognized interaction codes across teacher turns; they are not a rating of teaching ability.")
    else:
        st.info("No recognized interaction codes were found, so a percentage chart could not be generated.")
    if analysis:
        st.subheader("Feedback on our collaboration")
        feedback = analysis["feedback"]
        st.markdown(feedback["feedback"])
        if not feedback["validation"]["is_valid"]:
            st.caption("Formatting note: " + " ".join(feedback["validation"]["errors"]))
    elif st.session_state.chart_bytes:
        st.info("The visualization is ready. Feedback generation did not finish; retry the collaboration analysis to complete it.")
    if st.session_state.get("completed_session_record"):
        if not sosci_context:
            st.info("This standalone session is available in the downloaded ZIP.")
        elif st.session_state.database_saved:
            st.success("This session is saved to the PostgreSQL database.")
        elif st.session_state.database_error == "not_configured":
            st.warning(
                "PostgreSQL is not configured, so this session is only in the downloaded ZIP. "
                "Keep the ZIP as the saved copy."
            )
        else:
            st.warning(
                "The database save did not succeed. The ZIP download is still available; "
                "check the PostgreSQL connection before relying on cloud storage."
            )
            if st.button("Retry database save", key="retry_database_save"):
                _persist_record(st.session_state.completed_session_record)
                st.rerun()
        _render_auto_download(st.session_state.completed_session_record)
