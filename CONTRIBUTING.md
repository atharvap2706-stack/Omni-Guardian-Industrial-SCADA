# Contributing to Omni-Guardian

Whether this is your first hardware project or your fiftieth, improvements, bug fixes, and documentation suggestions are always welcome!

## Quick Workflow
1. Fork the repository and create a branch (`git checkout -b improve/my-change`).
2. Keep pin changes synchronized across `firmware/main.py`, `firmware/config_defaults.py`, and `docs/WIRING.md`.
3. Never commit personal passwords, tokens, private phone numbers, or completed visitor forms.
4. Check Python syntax before opening a pull request:
   ```bash
   python -m py_compile firmware/boot.py firmware/main.py firmware/config_defaults.py scada/scada_v3.py
   ```
5. Open a Pull Request explaining what you changed, why, and how you tested it.
