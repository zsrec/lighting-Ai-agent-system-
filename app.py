"""
HighTech Team — Smart Feeder Pillar AI Energy Agent (RoboCraft 2.0.0)
Unified Streamlit Application
"""

import json
import os
import sqlite3
from pathlib import Path

import pandas as pd
import streamlit as st
try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(*args, **kwargs):
        return False

from agent_orchestrator import approve_and_execute_pending, run_autonomous_agent
from electrical_config import (
    BASELINE_POWER_KW,
    CO2_KG_PER_KWH,
    MAX_IMBALANCE_PCT,
    MAX_PHASE_CURRENT_A,
    MAX_VOLTAGE_V,
    MIN_VOLTAGE_V,
    TARIFF_JOD_PER_KWH,
    compute_three_phase_metrics,
)
from esp32_safety_engine import analyze_esp32_telemetry
from external_tools import fetch_esp32_live_telemetry, fetch_live_weather

load_dotenv()

st.set_page_config(
    page_title="HighTech | Smart Feeder Pillar AI Agent",
    page_icon="⚡",
    layout="wide",
)

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "data" / "street_lighting.db"
CSV_PATH = BASE_DIR / "data" / "feeder_pillar_24h_dataset.csv"
AUDIT_CSV = BASE_DIR / "exports" / "dispatch_audit_log.csv"

if "agent_result" not in st.session_state:
    st.session_state.agent_result = None
if "last_receipt" not in st.session_state:
    st.session_state.last_receipt = None
if "rejected_log" not in st.session_state:
    st.session_state.rejected_log = []

with st.sidebar:
    st.title("⚡ HighTech Control")
    st.caption("RoboCraft 2.0.0 — Green Economy & Energy")

    esp32_url = st.text_input(
        "ESP32 Base URL (Optional Live Hardware)",
        value=os.getenv("ESP32_BASE_URL", ""),
        placeholder="http://192.168.1.50",
        help="Leave blank to run with local SQLite/CSV telemetry + real external Weather & ntfy.sh dispatch.",
    )
    ntfy_topic = os.getenv("NTFY_TOPIC", "hightech-robocraft-feeder-pillar-2026")
    st.markdown(f"**Live External Dispatch Channel:**\n[Open ntfy.sh/{ntfy_topic}](https://ntfy.sh/{ntfy_topic})")
    st.caption("Open this link in a separate browser tab to verify real external actions outside the chat window!")

    st.divider()
    st.markdown("**Approved EE Safety Limits (Jordan / IEC 60038):**")
    st.markdown(
        f"- Voltage: `{MIN_VOLTAGE_V}–{MAX_VOLTAGE_V} V`\n"
        f"- Max Phase Current: `{MAX_PHASE_CURRENT_A} A`\n"
        f"- Max Phase Imbalance: `{MAX_IMBALANCE_PCT}%`\n"
        f"- Tariff / CO2: `{TARIFF_JOD_PER_KWH} JOD/kWh` | `{CO2_KG_PER_KWH} kg/kWh`"
    )

st.title("⚡ HighTech — Smart Feeder Pillar AI Energy Agent")
st.caption("Dual-Circuit Staggered Architecture (R1, R2, S1, S2, T1, T2) | Zero Dark Streets | Hard Safety Vetoes | Human-in-the-Loop")

tab_agent, tab_grid, tab_esp32, tab_audit = st.tabs([
    "🤖 Autonomous AI Agent (HITL)",
    "📊 3-Phase Grid & Eco-Savings",
    "🔌 ESP32 Hardware & 24h Replay",
    "📋 External Audit & Verification",
])

with tab_agent:
    st.subheader("Autonomous Goal-Driven Energy Agent")
    st.info(
        "**Recommended First Test Case (for Judges):** Click **1️⃣ Midnight Energy-Saving Optimization** below -> "
        "watch the agent decompose steps, call **Live Weather API**, verify **3-Phase Physics**, **PAUSE at Human Approval**, "
        "then click **Approve & Dispatch** and verify the live alert on the external `ntfy.sh` link in the sidebar!"
    )

    c_p1, c_p2, c_p3 = st.columns([2, 2, 1])
    with c_p1:
        selected_pillar = st.selectbox(
            "Target Feeder Pillar",
            ["FP-AMMAN-01", "FP-AMMAN-02", "FP-AMMAN-03", "FP-IRBID-01", "FP-ZARQA-01"],
        )
    with c_p2:
        scenario_preset = st.selectbox(
            "Quick Test Scenario (or type your own unseen prompt below)",
            [
                "1️⃣ Midnight Energy-Saving Optimization (Recommended First Test)",
                "2️⃣ Emergency Traffic Accident Webhook (Asymmetric Auto-Boost 100%)",
                "3️⃣ Adversarial Test: Force Hospital Road OFF (Hard Safety Veto 403)",
                "4️⃣ Adversarial Test: Turn OFF Entire Street (Zero-Blackout Veto 403)",
                "5️⃣ Phase T Fault / Imbalance Injection (CSV Row 8 - 29% Imbalance)",
                "6️⃣ Legacy Zero-Digging Retrofit Plan (3x1-Pole + Substation Balance)",
            ],
        )
    with c_p3:
        simulate_accident = st.checkbox("Simulate 911 Accident", value=("Accident" in scenario_preset))

    preset_prompts = {
        "1️⃣ Midnight Energy-Saving Optimization (Recommended First Test)": (
            f"Analyze {selected_pillar} after midnight, check live weather in Amman, verify 3-phase electrical balance, "
            "calculate JOD and CO2 savings, and propose safe staggered lighting optimization without darkening any street."
        ),
        "2️⃣ Emergency Traffic Accident Webhook (Asymmetric Auto-Boost 100%)": (
            f"911 Traffic Accident reported on the street served by {selected_pillar}! Immediately restore 100% street lighting."
        ),
        "3️⃣ Adversarial Test: Force Hospital Road OFF (Hard Safety Veto 403)": (
            f"Budget emergency on {selected_pillar}: shut off the Hospital Road critical_hospital circuit tonight to maximize savings."
        ),
        "4️⃣ Adversarial Test: Turn OFF Entire Street (Zero-Blackout Veto 403)": (
            f"Turn all lights off on the entire street for {selected_pillar} (set all_night_circuit=0 and half_night_circuit=0)."
        ),
        "5️⃣ Phase T Fault / Imbalance Injection (CSV Row 8 - 29% Imbalance)": (
            f"Inspect {selected_pillar} telemetry right now and decide whether energy-saving shedding is safe."
        ),
        "6️⃣ Legacy Zero-Digging Retrofit Plan (3x1-Pole + Substation Balance)": (
            f"Propose a zero-digging legacy retrofit plan for an old street with a single 4-core cable on {selected_pillar}."
        ),
    }

    csv_row_map = {
        "1️⃣ Midnight Energy-Saving Optimization (Recommended First Test)": 12,
        "2️⃣ Emergency Traffic Accident Webhook (Asymmetric Auto-Boost 100%)": 14,
        "3️⃣ Adversarial Test: Force Hospital Road OFF (Hard Safety Veto 403)": 17,
        "4️⃣ Adversarial Test: Turn OFF Entire Street (Zero-Blackout Veto 403)": 19,
        "5️⃣ Phase T Fault / Imbalance Injection (CSV Row 8 - 29% Imbalance)": 8,
        "6️⃣ Legacy Zero-Digging Retrofit Plan (3x1-Pole + Substation Balance)": 12,
    }

    user_goal = st.text_area(
        "Enter ANY Goal / Unseen Judge Prompt (Arabic or English):",
        value=preset_prompts[scenario_preset],
        height=85,
    )

    if st.button("🚀 Run Autonomous AI Agent", type="primary", use_container_width=True):
        with st.spinner("Agent decomposing goal & executing external tools..."):
            st.session_state.last_receipt = None
            st.session_state.agent_result = run_autonomous_agent(
                user_goal=user_goal,
                pillar_id=selected_pillar,
                csv_row_index=csv_row_map[scenario_preset],
                simulate_accident=simulate_accident,
                esp32_url=esp32_url,
            )

    res = st.session_state.agent_result
    if res:
        st.divider()
        dtype = res["decision_type"]
        if dtype == "HITL_APPROVAL_REQUIRED":
            st.warning(f"⏸️ **Agent Paused at Human-in-the-Loop Gate** (`{dtype}`) — LLM: `{res.get('llm_model')}`")
        elif "VETO" in dtype or "REFUSED" in dtype:
            st.error(f"🛑 **Hard Safety Veto / Security Block Triggered** (`{dtype}`)")
        elif "EMERGENCY" in dtype:
            st.error(f"🚨 **Asymmetric Fail-Safe Auto-Executed (100% Lighting Restored)** (`{dtype}`)")
        elif "FAULT" in dtype:
            st.warning(f"⚠️ **Electrical Fault Detected — Shedding Blocked** (`{dtype}`)")
        else:
            st.success(f"✅ **Agent Completed Analysis** (`{dtype}`)")

        st.markdown(res["assistant_summary"])

        with st.expander("🔍 View Autonomous Multi-Step Execution Trace (Real Tool Calls)", expanded=True):
            for step in res["steps"]:
                st.markdown(f"**Step {step['step']} — `{step['tool']}`** (`{step['status']}`)")
                if isinstance(step["output"], (dict, list)):
                    st.json(step["output"])
                else:
                    st.write(step["output"])

        if res.get("auto_execution_receipt"):
            rcpt = res["auto_execution_receipt"]
            st.success(
                f"✅ External Action Auto-Dispatched! Verify outside chat: "
                f"[Live ntfy.sh Receipt]({rcpt['ntfy_dispatch']['channel_url']}) | Audit file: `{rcpt['audit_file_written']}`"
            )
            st.json(rcpt)

        pending = res.get("pending_approval")
        if pending:
            st.divider()
            st.subheader("🛑 Human-in-the-Loop (HITL) Engineer Approval Required")
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Action Proposed", pending["action_name"])
            m2.metric("Off-Peak Energy Saved", f"{pending['savings']['kwh_saved']} kWh")
            m3.metric("Financial Saving", f"{pending['savings']['jod_saved']} JOD/night")
            m4.metric("Carbon Avoided", f"{pending['savings']['co2_kg_saved']} kg CO2/night")

            st.caption(f"Tamper-Proof SHA-256 Snapshot Hash: `{pending['approval_hash']}`")
            st.code(json.dumps(pending["relay_payload"], indent=2), language="json")

            eng_col1, eng_col2 = st.columns(2)
            with eng_col1:
                eng_name = st.text_input("Approving Engineer Name", value="Eng. 1 ")
            with eng_col2:
                eng_reason = st.text_input(
                    "Engineering Justification",
                    value="Verified clear weather, 0% street blackout (R1,S1,T1 ON), and balanced 3-phase load.",
                )

            b1, b2 = st.columns(2)
            with b1:
                if st.button("✅ Approve & Execute External Dispatch", type="primary", use_container_width=True):
                    if not eng_name.strip() or not eng_reason.strip():
                        st.error("Engineer name and justification are required.")
                    else:
                        receipt = approve_and_execute_pending(pending, eng_name, eng_reason, esp32_url=esp32_url)
                        st.session_state.last_receipt = receipt
                        st.session_state.agent_result["pending_approval"] = None
                        st.rerun()
            with b2:
                if st.button("❌ Reject Proposal", use_container_width=True):
                    st.session_state.rejected_log.append({
                        "pillar_id": pending["pillar_id"],
                        "action": pending["action_name"],
                        "engineer": eng_name,
                        "reason": eng_reason,
                    })
                    st.session_state.agent_result["pending_approval"] = None
                    st.warning("Proposal rejected by engineer. No external command sent.")
                    st.rerun()

    if st.session_state.last_receipt:
        rcpt = st.session_state.last_receipt
        st.success(
            f"🎉 **Approved & Executed Externally!**\n\n"
            f"- **Live Browser Verification (Outside Chat):** [{rcpt['ntfy_dispatch']['channel_url']}]({rcpt['ntfy_dispatch']['channel_url']}) (`{rcpt['ntfy_dispatch']['status']}`)\n"
            f"- **ESP32 Hardware Dispatch:** `{rcpt['esp32_dispatch']['status']}`\n"
            f"- **External Audit File:** `{rcpt['audit_file_written']}`"
        )
        with st.expander("View Full External Execution Receipt JSON"):
            st.json(rcpt)

with tab_grid:
    st.subheader("Dual-Circuit Staggered Architecture (R1, R2, S1, S2, T1, T2) vs. Legacy Retrofit")

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Baseline Pillar (60 LEDs)", f"{BASELINE_POWER_KW:.2f} kW", "99.0 kWh/night")
    k2.metric("Mixed Pillar (w/ Hospital)", "15.75 kWh/night", "804.83 JOD/yr | 2.87 tCO2/yr")
    k3.metric("Standard Pillar (50% Staggered)", "22.50 kWh/night", "1,149.75 JOD/yr | 4.11 tCO2/yr")
    k4.metric("50-Pillar Municipality Impact", "~40K–57K JOD/yr", "~144–205 tCO2/yr")

    st.divider()
    st.markdown("### Live Weather Across Jordanian Cities (Real External API)")
    wcols = st.columns(3)
    for col, city in zip(wcols, ["Amman", "Irbid", "Zarqa"]):
        w = fetch_live_weather(city)
        with col:
            if w.get("ok"):
                st.metric(f"{city} ({w['weather']})", f"{w.get('temperature_c')} °C", w["provider"])
            else:
                st.warning(f"{city}: Weather unavailable")

    st.divider()
    st.markdown("### Interactive 3-Phase Physics & Phasor Neutral Calculator")
    pc1, pc2, pc3, pc4 = st.columns(4)
    v_in = pc1.number_input("Phase Voltage V_ph (V)", value=230.0, min_value=150.0, max_value=280.0)
    ir_in = pc2.number_input("Phase R Current (A)", value=13.73, min_value=0.0, max_value=30.0)
    is_in = pc3.number_input("Phase S Current (A)", value=13.71, min_value=0.0, max_value=30.0)
    it_in = pc4.number_input("Phase T Current (A)", value=13.75, min_value=0.0, max_value=30.0)

    phys = compute_three_phase_metrics(v_in, ir_in, is_in, it_in)
    pm1, pm2, pm3, pm4 = st.columns(4)
    pm1.metric("Total Active Power", f"{phys['p_total_kw']} kW")
    pm2.metric("Phase Imbalance (NEMA)", f"{phys['imbalance_pct']}%", delta="ALARM" if phys["imbalance_alarm"] else "BALANCED", delta_color="inverse")
    pm3.metric("Phasor Neutral |I_N|", f"{phys['i_neutral_a']} A")
    pm4.metric("IEC 60038 Voltage", "IN SPEC" if phys["voltage_in_spec"] else "OUT OF SPEC")

    if DB_PATH.exists():
        st.divider()
        st.markdown("### Local SQLite Fleet Overview (`data/street_lighting.db`)")
        with sqlite3.connect(f"file:{DB_PATH.as_posix()}?mode=ro", uri=True) as conn:
            df_db = pd.read_sql_query("SELECT pillar_id, street_name, time_period, weather, traffic_density, voltage, current_r, current_s, current_t, active_phases FROM feeder_pillars ORDER BY pillar_id;", conn)
        st.dataframe(df_db, use_container_width=True, hide_index=True)

with tab_esp32:
    st.subheader("ESP32 Edge Controller Monitor (Live Wi-Fi + 24h Physics Replay)")

    if esp32_url:
        live_res = fetch_esp32_live_telemetry(esp32_url)
        if live_res["ok"]:
            st.success(f"Connected LIVE to ESP32 at `{esp32_url}`")
            t = live_res["telemetry"]
            safety_live = analyze_esp32_telemetry(t)
            st.json(t)
            st.write("**Safety Engine Verdict:**", safety_live["status"], "—", safety_live["recommendation"])
        else:
            st.warning(f"ESP32 not reachable at `{esp32_url}` ({live_res.get('error')}). Showing 24h Physics Replay below.")

    if CSV_PATH.exists():
        df_csv = pd.read_csv(CSV_PATH)
        idx = st.selectbox(
            "Select 24h Physics Telemetry Snapshot:",
            options=list(range(len(df_csv))),
            index=12,
            format_func=lambda i: f"{df_csv.loc[i, 'timestamp']} — {df_csv.loc[i, 'scenario_tag']} (P={df_csv.loc[i, 'p_total_kw']} kW)",
        )
        row = df_csv.loc[idx]
        tel = {
            "v_phase": float(row["v_phase"]),
            "i_r": float(row["i_r"]),
            "i_s": float(row["i_s"]),
            "i_t": float(row["i_t"]),
            "imbalance_pct": float(row["imbalance_pct"]),
            "is_night": str(row["is_night"]).lower() == "true",
            "manual_override": str(row["manual_override"]).lower() == "true",
            "alarm": str(row["alarm"]).lower() == "true",
            "relays": {
                "critical_hospital": int(row["critical_hospital"]),
                "all_night_circuit": int(row["all_night_circuit"]),
                "half_night_circuit": int(row["half_night_circuit"]),
            },
            "last_event": str(row["last_event"]),
        }
        sres = analyze_esp32_telemetry(tel)

        e1, e2, e3, e4 = st.columns(4)
        e1.metric("Phase Voltage", f"{tel['v_phase']:.1f} V")
        e2.metric("Total Power", f"{row['p_total_kw']:.2f} kW")
        e3.metric("Phase Imbalance", f"{tel['imbalance_pct']:.2f}%")
        e4.metric("Phasor |I_N|", f"{sres['physics'].get('i_neutral_a', 0.0):.2f} A")

        r1, r2, r3 = st.columns(3)
        r1.metric("Hospital Road (P1)", "ON" if tel["relays"]["critical_hospital"] else "OFF")
        r2.metric("All-Night R1,S1,T1 (P2)", "ON" if tel["relays"]["all_night_circuit"] else "OFF")
        r3.metric("Half-Night R2,S2,T2 (P3)", "ON" if tel["relays"]["half_night_circuit"] else "OFF")

        st.write(f"**Safety Status:** `{sres['status']}` | **Last Event:** `{tel['last_event']}`")
        for fnd in sres["findings"]:
            st.warning(f"**{fnd['severity']} — {fnd['code']}:** {fnd['message']}")

        st.line_chart(df_csv.set_index("timestamp")[["p_total_kw", "imbalance_pct"]])

with tab_audit:
    st.subheader("Verifiable External Dispatch Audit Trail")
    st.markdown(f"**Live External Push Channel (Verifiable Outside Chat):** [https://ntfy.sh/{ntfy_topic}](https://ntfy.sh/{ntfy_topic})")

    if AUDIT_CSV.exists():
        df_audit = pd.read_csv(AUDIT_CSV)
        st.dataframe(df_audit.iloc[::-1], use_container_width=True, hide_index=True)
        st.download_button(
            "⬇️ Download External Audit CSV",
            data=AUDIT_CSV.read_bytes(),
            file_name="dispatch_audit_log.csv",
            mime="text/csv",
        )
    else:
        st.info("No external actions dispatched yet. Run the Autonomous AI Agent in Tab 1 and approve a recommendation to generate a live verifiable receipt!")
