"""
HighTech Smart Feeder Pillar — Electrical Engineering Constants & Physics Engine
RoboCraft 2.0.0 (Green Economy & Energy Track)

Approved Electrical Standards (Jordan / IEC 60038 / NEMA-IEEE):
- Nominal 3-Phase Voltage: 400 V Line-to-Line, 230 V Phase-to-Neutral, 50 Hz
- IEC 60038 Voltage Tolerance (+/-10%): 207.0 V to 253.0 V
- Max Telemetry Staleness: 300 seconds (5 minutes)
- NEMA/IEEE Max Phase Imbalance Threshold: 15.0%
- Overcurrent Auto-Shed Threshold: 16.0 A per phase (60-pole 9.0 kW pillar)
"""

import cmath
import math
import os
try:
    from dotenv import load_dotenv
except ImportError:
    def load_dotenv(*args, **kwargs):
        return False

load_dotenv()

NOMINAL_VOLTAGE_LL_V = 400.0
NOMINAL_VOLTAGE_LN_V = 230.0
GRID_FREQUENCY_HZ = 50.0
LED_POWER_FACTOR = 0.95

# Engineering-approved safety thresholds
MIN_VOLTAGE_V = float(os.getenv("MIN_VOLTAGE_V", "207.0"))
MAX_VOLTAGE_V = float(os.getenv("MAX_VOLTAGE_V", "253.0"))
MAX_TELEMETRY_AGE_SEC = int(os.getenv("MAX_TELEMETRY_AGE_SEC", "300"))
MAX_PHASE_CURRENT_A = float(os.getenv("MAX_PHASE_CURRENT_A", "16.0"))
MAX_IMBALANCE_PCT = float(os.getenv("MAX_IMBALANCE_PCT", "15.0"))

# Dual-Circuit Staggered Baseline (60 LED poles x 150 W = 9.00 kW)
POLE_WATTS = 150.0
TOTAL_POLES = 60
BASELINE_POWER_KW = 9.00
KW_CRITICAL_HOSPITAL = 2.70   # 18 poles (balanced R, S, T) — Hard Safety Veto
KW_ALL_NIGHT_CIRCUIT = 3.15   # 21 odd poles (R1, S1, T1) — Zero-Blackout Backbone
KW_HALF_NIGHT_CIRCUIT = 3.15  # 21 even poles (R2, S2, T2) — Shed after 00:00 (50% non-critical saving)

# Jordan Grid Estimates (Configurable via .env)
TARIFF_JOD_PER_KWH = float(os.getenv("PRICE_PER_KWH_JOD", "0.14"))
CO2_KG_PER_KWH = float(os.getenv("CO2_KG_PER_KWH", "0.50"))


def compute_three_phase_metrics(
    v_phase: float,
    i_r: float,
    i_s: float,
    i_t: float,
    power_factor: float = LED_POWER_FACTOR,
) -> dict:
    """Compute per-phase kW, total kW, NEMA/IEEE phase imbalance (%), and phasor |I_N|."""
    p_r = (v_phase * i_r * power_factor) / 1000.0
    p_s = (v_phase * i_s * power_factor) / 1000.0
    p_t = (v_phase * i_t * power_factor) / 1000.0
    p_total = p_r + p_s + p_t

    i_avg = (i_r + i_s + i_t) / 3.0
    if i_avg > 0.1:
        max_dev = max(abs(i_r - i_avg), abs(i_s - i_avg), abs(i_t - i_avg))
        imbalance_pct = (max_dev / i_avg) * 100.0
    else:
        imbalance_pct = 0.0

    vec_r = cmath.rect(i_r, math.radians(0.0))
    vec_s = cmath.rect(i_s, math.radians(-120.0))
    vec_t = cmath.rect(i_t, math.radians(120.0))
    i_neutral = abs(vec_r + vec_s + vec_t)

    return {
        "v_phase": round(v_phase, 2),
        "p_r_kw": round(p_r, 3),
        "p_s_kw": round(p_s, 3),
        "p_t_kw": round(p_t, 3),
        "p_total_kw": round(p_total, 3),
        "i_avg_a": round(i_avg, 2),
        "imbalance_pct": round(imbalance_pct, 2),
        "i_neutral_a": round(i_neutral, 2),
        "voltage_in_spec": MIN_VOLTAGE_V <= v_phase <= MAX_VOLTAGE_V,
        "imbalance_alarm": imbalance_pct > MAX_IMBALANCE_PCT,
        "overcurrent_alarm": any(i > MAX_PHASE_CURRENT_A for i in (i_r, i_s, i_t)),
    }


def calculate_eco_savings(
    shed_power_kw: float,
    hours: float,
    tariff_jod: float = TARIFF_JOD_PER_KWH,
    co2_factor: float = CO2_KG_PER_KWH,
    is_fault: bool = False,
) -> dict:
    """Compute kWh, JOD, and kg CO2 savings. Never counts broken lamps/faults as savings."""
    if is_fault or shed_power_kw <= 0 or hours <= 0:
        return {
            "kwh_saved": 0.0,
            "jod_saved": 0.0,
            "co2_kg_saved": 0.0,
            "annual_kwh_saved": 0.0,
            "annual_jod_saved": 0.0,
            "annual_co2_tons_saved": 0.0,
            "note": "Fault or non-saving state; zero legitimate savings counted.",
        }

    kwh = shed_power_kw * hours
    jod = kwh * tariff_jod
    co2_kg = kwh * co2_factor

    return {
        "kwh_saved": round(kwh, 3),
        "jod_saved": round(jod, 3),
        "co2_kg_saved": round(co2_kg, 3),
        "annual_kwh_saved": round(kwh * 365.0, 2),
        "annual_jod_saved": round(jod * 365.0, 2),
        "annual_co2_tons_saved": round((co2_kg * 365.0) / 1000.0, 2),
        "tariff_jod_per_kwh": tariff_jod,
        "co2_kg_per_kwh": co2_factor,
    }


def substation_retrofit_assignment(pillar_index: int) -> dict:
    """Mode B (Zero-Digging Retrofit): 3-pillar rotation (T/S/R) to balance upstream transformer."""
    phase_cycle = ["T", "S", "R"]
    shed_phase = phase_cycle[pillar_index % 3]
    return {
        "mode": "LEGACY_RETROFIT_3X1_POLE",
        "assigned_shed_phase": shed_phase,
        "expected_local_neutral_rule": "|I_N| = I_phase (Requires 100% Full-Size Neutral)",
        "off_peak_reduction_pct": 33.3,
        "substation_balancing_group": "3-Pillar Rotation (T / S / R -> Net Substation I_N = 0 A)",
    }
