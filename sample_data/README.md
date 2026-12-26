# Sample Telemetry CSVs

These files are **illustrative synthetic examples** showing the exact column schema written by `firmware/main.py` to the MicroSD card (`/sd/failure_<uptime>.csv`).

### Two CSV Formats Used by Omni-Guardian
1. **MicroSD Black-Box Dump (`/sd/failure_<uptime>.csv`, 10 columns):**
   `t_s,rpm,temp_c,vib_g,volt_v,curr_ma,pwr_w,pwm_pct,state,reason`
2. **Desktop SCADA Historian (`omni_guardian_telemetry.csv`, 14 columns):**
   `pc_timestamp,t_s,state,reason,strikes,rpm,temp_c,vib_g,volt_v,curr_ma,pwr_w,pwm_pct,sd_ok,sd_file`

### Swapping in Your Real Captured Logs
`.gitignore` includes `!sample_data/*.csv`, so you can drop real captured CSVs from your MicroSD card or laptop straight into `sample_data/` and commit them cleanly!
