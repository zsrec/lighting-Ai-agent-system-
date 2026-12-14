"""
HighTech Smart Feeder Pillar — ESP32 Local Safety Analyzer (v2.1)
Fixes exact/substring veto event detection across firmware & CSV,
enforces IEC 60038 voltage bounds (207-253 V), NEMA imbalance (15%), and phasor I_N.
"""

import math
from electrical_config import (
    MAX_IMBALANCE_PCT,
    MAX_PHASE_CURRENT_A,
    MAX_VOLTAGE_V,
    MIN_VOLTAGE_V,
    compute_three_phase_metrics,
)


def analyze_esp32_telemetry(telemetry: dict) -> dict:
    findings = []

    required_fields = [
        "v_phase", "i_r", "i_s", "i_t", "imbalance_pct",
        "is_night", "manual_override", "alarm", "relays",
    ]
    for field in required_fields:
        if field not in telemetry:
            return invalid_result(f"Missing required field: {field}")

    numeric_fields = ["v_phase", "i_r", "i_s", "i_t", "imbalance_pct"]
    values = {}
    for field in numeric_fields:
        try:
            value = float(telemetry[field])
        except (ValueError, TypeError):
            return invalid_result(f"Invalid numeric field: {field}")
        if not math.isfinite(value) or value < 0:
            return invalid_result(f"Invalid value in field: {field}")
        values[field] = value

    if values["v_phase"] <= 0:
        return invalid_result("Phase voltage must be positive.")

    for field in ["is_night", "manual_override", "alarm"]:
        if not isinstance(telemetry[field], bool):
            return invalid_result(f"Invalid boolean field: {field}")

    relays = telemetry["relays"]
    if not isinstance(relays, dict):
        return invalid_result("Invalid relay structure.")

    relay_states = {}
    for name in ["critical_hospital", "all_night_circuit", "half_night_circuit"]:
        if name not in relays:
            return invalid_result(f"Missing relay state: {name}")
        state = int(relays[name]) if isinstance(relays[name], bool) else relays[name]
        if state not in (0, 1):
            return invalid_result(f"Invalid relay state: {name}")
        relay_states[name] = state

    is_night = telemetry["is_night"]
    manual_override = telemetry["manual_override"]
    alarm = telemetry["alarm"]

    physics = compute_three_phase_metrics(
        values["v_phase"], values["i_r"], values["i_s"], values["i_t"]
    )

    last_event = str(telemetry.get("last_event", "")).strip().upper()
    if "HOSPITAL_VETO_403" in last_event or ("VETO" in last_event and "HOSPITAL" in last_event):
        findings.append({
            "code": "HOSPITAL_SHUTDOWN_REJECTED",
            "severity": "WARNING",
            "message": "Hard Safety Veto (HTTP 403): Attempt to turn OFF Hospital Road circuit was blocked by ESP32.",
        })
    elif "ZERO_BLACKOUT_403" in last_event or (
        "VETO" in last_event and ("BLACKOUT" in last_event or "ALL-NIGHT" in last_event or "ALL_NIGHT" in last_event)
    ):
        findings.append({
            "code": "ZERO_BLACKOUT_COMMAND_REJECTED",
            "severity": "WARNING",
            "message": "Zero-Blackout Veto (HTTP 403): Attempt to black out entire street was blocked by ESP32.",
        })

    hospital = relay_states["critical_hospital"]
    all_night = relay_states["all_night_circuit"]
    half_night = relay_states["half_night_circuit"]

    if not (MIN_VOLTAGE_V <= values["v_phase"] <= MAX_VOLTAGE_V):
        findings.append({
            "code": "VOLTAGE_OUT_OF_SPEC",
            "severity": "CRITICAL",
            "message": f"Phase voltage {values['v_phase']:.1f} V outside IEC 60038 limits ({MIN_VOLTAGE_V}-{MAX_VOLTAGE_V} V).",
        })

    if is_night and hospital == 0:
        findings.append({
            "code": "CRITICAL_HOSPITAL_OFF",
            "severity": "CRITICAL",
            "message": "Hospital lighting circuit is OFF during nighttime.",
        })

    if is_night and all_night == 0 and half_night == 0:
        findings.append({
            "code": "ZERO_BLACKOUT_RISK",
            "severity": "CRITICAL",
            "message": "Both All-Night and Half-Night street circuits are OFF during nighttime.",
        })

    phase_currents = {"R": values["i_r"], "S": values["i_s"], "T": values["i_t"]}
    overloaded_phases = [p for p, c in phase_currents.items() if c > MAX_PHASE_CURRENT_A]
    if overloaded_phases:
        findings.append({
            "code": "OVERCURRENT_DETECTED",
            "severity": "CRITICAL",
            "message": f"Current exceeded {MAX_PHASE_CURRENT_A} A on phase(s): {', '.join(overloaded_phases)}.",
        })

    effective_imbalance = max(values["imbalance_pct"], physics["imbalance_pct"])
    if effective_imbalance > MAX_IMBALANCE_PCT:
        findings.append({
            "code": "PHASE_IMBALANCE",
            "severity": "WARNING",
            "message": (
                f"Phase imbalance is {effective_imbalance:.2f}% (> {MAX_IMBALANCE_PCT}%). "
                f"Estimated neutral current |I_N| = {physics['i_neutral_a']:.2f} A — inspect for blown fuse or illegal tap."
            ),
        })

    if manual_override:
        findings.append({
            "code": "MANUAL_OVERRIDE_ACTIVE",
            "severity": "WARNING",
            "message": "Physical Manual Override switch engaged (100% ON). Automated AI shedding paused.",
        })

    if alarm:
        findings.append({
            "code": "EXISTING_ALARM_ACTIVE",
            "severity": "WARNING",
            "message": "ESP32 reports an active hardware alarm flag.",
        })

    critical_findings = [f for f in findings if f["severity"] == "CRITICAL"]
    codes = {f["code"] for f in findings}

    if critical_findings:
        status, priority = "CRITICAL_SAFETY_ALERT", 1
    elif "HOSPITAL_SHUTDOWN_REJECTED" in codes:
        status, priority = "HOSPITAL_VETO_EVENT", 1
    elif "ZERO_BLACKOUT_COMMAND_REJECTED" in codes:
        status, priority = "ZERO_BLACKOUT_VETO_EVENT", 1
    elif "PHASE_IMBALANCE" in codes:
        status, priority = "PHASE_IMBALANCE_ALERT", 2
    elif "MANUAL_OVERRIDE_ACTIVE" in codes:
        status, priority = "MANUAL_OVERRIDE_ACTIVE", 2
    elif findings:
        status, priority = "ALARM_REVIEW_REQUIRED", 2
    elif is_night and hospital == 1 and all_night == 1 and half_night == 0:
        status, priority = "STAGGERED_OPERATION", 3
    else:
        status, priority = "NORMAL", 4

    if critical_findings:
        recommendation = "Maintain safe lighting state, block any shedding, and dispatch qualified engineer."
    elif "MANUAL_OVERRIDE_ACTIVE" in codes:
        recommendation = "Respect physical emergency override. Keep automated AI control paused until cleared."
    elif findings:
        recommendation = "Review safety warning and verify field status before authorizing any switching."
    elif status == "STAGGERED_OPERATION":
        recommendation = "Dual-Circuit Staggered mode active (R1,S1,T1 ON; 50% off-peak saving, 0% dark streets). Continue monitoring."
    else:
        recommendation = "Normal balanced operation. No safety violation detected."

    return {
        "engine": "ESP32_LOCAL_SAFETY_ANALYZER_V2",
        "status": status,
        "priority": priority,
        "physics": physics,
        "findings": findings,
        "recommendation": recommendation,
        "requires_engineer_review": bool(findings),
        "control_permitted": not bool(critical_findings) and not manual_override,
        "commands_sent": False,
    }


def invalid_result(reason: str) -> dict:
    return {
        "engine": "ESP32_LOCAL_SAFETY_ANALYZER_V2",
        "status": "INVALID_TELEMETRY",
        "priority": 1,
        "physics": {},
        "findings": [{"code": "INVALID_DATA", "severity": "CRITICAL", "message": reason}],
        "recommendation": "Reject invalid telemetry and request fresh sensor readings.",
        "requires_engineer_review": True,
        "control_permitted": False,
        "commands_sent": False,
    }
