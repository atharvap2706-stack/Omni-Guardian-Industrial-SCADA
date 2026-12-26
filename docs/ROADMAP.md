# Scalability & Engineering Roadmap

## Phase 1 — Bench Validation Node *(Completed Prototype)*
- Low-voltage DC motor testbed controlled by ESP32 DevKit V1 (MicroPython)
- 4-parameter local sensing (MPU6050 vibration + internal die temp, INA219 voltage/current/power, IR optical tachometer)
- 3-strike confirmation fault state machine + `180 s` MicroSD black-box CSV dump
- Dual offline HMIs (`scada/scada_v3.py` + `192.168.4.1` Wi-Fi AP)

## Phase 2 — Industrial AC Motor Retrofit *(Planned Hardware Upgrade)*
- Keep core edge firmware and 3-strike protection logic while upgrading the front-end hardware for real industrial machines:
  - Opto-isolated relay / contactor cutoff stage rated for target load
  - Non-invasive split-core current transformer (CT) clamp
  - External contact/surface temperature probe mounted on the motor housing
  - Protective DIN-rail or industrial enclosure

## Phase 3 — Multi-Node Plant Floor & Predictive Analytics *(Future Vision)*
- Add unique node IDs to the lightweight `1 Hz` JSON telemetry schema feeding a shared plant gateway/wallboard (Wi-Fi, RS-485, or Ethernet)
- **Safety invariant:** every node preserves independent local fault cutoff even if the plant network goes down
- Optional MQTT / OPC-UA bridge to plant historians and FFT frequency-domain bearing diagnostics built on accumulated black-box CSV logs
