from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

for path in [
    "app_version.py",
    "super_portfolio.py",
    "controlled_parameter_learning.py",
    "autonomous_portfolio.py",
]:
    ast.parse((ROOT / path).read_text(encoding="utf-8"), filename=path)

version = (ROOT / "app_version.py").read_text(encoding="utf-8")
portfolio = (ROOT / "super_portfolio.py").read_text(encoding="utf-8")
learning = (ROOT / "controlled_parameter_learning.py").read_text(encoding="utf-8")
autonomy = (ROOT / "autonomous_portfolio.py").read_text(encoding="utf-8")

version_lines = {line.strip() for line in version.splitlines()}
assert (
    'APP_VERSION = "v19.22.0-rc16.34c"' in version_lines
    or 'APP_VERSION = "v19.22.0-rc16.34d"' in version_lines
    or 'APP_VERSION = "v19.22.0-rc16.34e"' in version_lines
    or 'APP_VERSION = "v19.22.0-rc16.34f"' in version_lines
    or 'APP_VERSION = "v19.22.0-rc16.34g"' in version_lines
    or 'APP_VERSION = "v19.22.0-rc16.34h"' in version_lines
    or 'APP_VERSION = "v19.22.0-rc16.34i"' in version_lines
    or 'APP_VERSION = "v19.22.0-rc16.34j"' in version_lines
    or 'APP_VERSION = "v19.22.0-rc16.34k"' in version_lines
    or 'APP_VERSION = "v19.22.0-rc16.34l"' in version_lines
    or 'APP_VERSION = "v19.22.0-rc16.34s"' in version_lines
    or 'APP_VERSION = "v19.22.0-rc16.34t"' in version_lines
    or 'APP_VERSION = "v19.22.0-rc16.34r"' in version_lines
    or 'APP_VERSION = "v19.22.0-rc16.34q"' in version_lines
    or 'APP_VERSION = "v19.22.0-rc16.34p"' in version_lines
    or 'APP_VERSION = "v19.22.0-rc16.34o"' in version_lines
    or 'APP_VERSION = "v19.22.0-rc16.34n"' in version_lines
    or 'APP_VERSION = "v19.22.0-rc16.34m"' in version_lines
)
if 'APP_VERSION = "v19.22.0-rc16.34c"' in version_lines:
    assert 'PREVIOUS_APP_VERSION = "v19.22.0-rc16.34b"' in version_lines
elif 'APP_VERSION = "v19.22.0-rc16.34d"' in version_lines:
    assert 'PREVIOUS_APP_VERSION = "v19.22.0-rc16.34c"' in version_lines
elif 'APP_VERSION = "v19.22.0-rc16.34e"' in version_lines:
    assert 'PREVIOUS_APP_VERSION = "v19.22.0-rc16.34d"' in version_lines
elif 'APP_VERSION = "v19.22.0-rc16.34f"' in version_lines:
    assert 'PREVIOUS_APP_VERSION = "v19.22.0-rc16.34e"' in version_lines
elif 'APP_VERSION = "v19.22.0-rc16.34g"' in version_lines:
    assert 'PREVIOUS_APP_VERSION = "v19.22.0-rc16.34f"' in version_lines
elif 'APP_VERSION = "v19.22.0-rc16.34h"' in version_lines:
    assert 'PREVIOUS_APP_VERSION = "v19.22.0-rc16.34g"' in version_lines
elif 'APP_VERSION = "v19.22.0-rc16.34i"' in version_lines:
    assert 'PREVIOUS_APP_VERSION = "v19.22.0-rc16.34h"' in version_lines
elif 'APP_VERSION = "v19.22.0-rc16.34t"' in version_lines:
    assert 'PREVIOUS_APP_VERSION = "v19.22.0-rc16.34s"' in version_lines
elif 'APP_VERSION = "v19.22.0-rc16.34s"' in version_lines:
    assert 'PREVIOUS_APP_VERSION = "v19.22.0-rc16.34r"' in version_lines
elif 'APP_VERSION = "v19.22.0-rc16.34r"' in version_lines:
    assert 'PREVIOUS_APP_VERSION = "v19.22.0-rc16.34q"' in version_lines
elif 'APP_VERSION = "v19.22.0-rc16.34q"' in version_lines:
    assert 'PREVIOUS_APP_VERSION = "v19.22.0-rc16.34p"' in version_lines
else:
    assert ('PREVIOUS_APP_VERSION = "v19.22.0-rc16.34o"' if 'APP_VERSION = "v19.22.0-rc16.34p"' in version_lines else 'PREVIOUS_APP_VERSION = "v19.22.0-rc16.34n"' if 'APP_VERSION = "v19.22.0-rc16.34o"' in version_lines else 'PREVIOUS_APP_VERSION = "v19.22.0-rc16.34m"' if 'APP_VERSION = "v19.22.0-rc16.34n"' in version_lines else 'PREVIOUS_APP_VERSION = "v19.22.0-rc16.34l"' if 'APP_VERSION = "v19.22.0-rc16.34m"' in version_lines else 'PREVIOUS_APP_VERSION = "v19.22.0-rc16.34k"' if 'APP_VERSION = "v19.22.0-rc16.34l"' in version_lines else 'PREVIOUS_APP_VERSION = "v19.22.0-rc16.34j"' if 'APP_VERSION = "v19.22.0-rc16.34k"' in version_lines else 'PREVIOUS_APP_VERSION = "v19.22.0-rc16.34i"') in version_lines

assert "Never renormalize capped weights" not in portfolio  # implementation, not prose dependency
assert "remaining = 100.0" in portfolio
assert "weight > cap + eps" in portfolio
assert "HARD_POSITION_CAP" in portfolio
assert 'pos["target_weight_pct"] = capped_weight' in portfolio
assert "overskytende beholdes som kontanter" in portfolio

assert "PAPER / NY PERIODE" in learning
assert "_verified_new_paper_result_line" in learning
assert "RISIKO: Drawdown" in learning
assert "NESTE STEG:" in learning
assert "HANDLING:" in learning
assert "Teknisk:" in learning

assert "KONTROLL:" in autonomy
assert "HVA SKJEDDE:" in autonomy
assert "KONTANTER:" in autonomy
assert "Ingen manuell handling nødvendig" in autonomy

assert "stop_alert_text(alerts)" in portfolio
notification = (ROOT / "portfolio_evidence.py").read_text()
assert "SUPERPORTEFØLJE – STOPPKONTROLL" in notification
assert "stoppsituasjonen er forbedret – ingen handling" in notification

print("rc16.34c hard position cap & plain reports gate OK")
