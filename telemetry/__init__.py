"""Sim Racing AI Team - odbiornik telemetrii.

Moduly:
- `model`  - wspolny model danych + zapis CSV/JSONL
- `f1_24`  - adapter F1 24 (UDP, format 2024)
- `acc`    - adapter ACC (UDP Broadcasting API)
- `receiver` - program uruchamiajacy odbiornik
"""

from .model import Recorder, TelemetryFrame

__all__ = ["Recorder", "TelemetryFrame"]
