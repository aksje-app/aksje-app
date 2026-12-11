import ast
from pathlib import Path
from app_version import APP_VERSION, PREVIOUS_APP_VERSION

root = Path(__file__).resolve().parents[1]
assert APP_VERSION in ('v19.22.0-rc16.34f', 'v19.22.0-rc16.34g', 'v19.22.0-rc16.34h', 'v19.22.0-rc16.34i', 'v19.22.0-rc16.34j', 'v19.22.0-rc16.34k', 'v19.22.0-rc16.34l', 'v19.22.0-rc16.34m', 'v19.22.0-rc16.34n', 'v19.22.0-rc16.34o', 'v19.22.0-rc16.34p', 'v19.22.0-rc16.34q', 'v19.22.0-rc16.34r', 'v19.22.0-rc16.34s')
assert PREVIOUS_APP_VERSION == ('v19.22.0-rc16.34r' if APP_VERSION.endswith('34s') else 'v19.22.0-rc16.34q' if APP_VERSION.endswith('34r') else 'v19.22.0-rc16.34p' if APP_VERSION.endswith('34q') else 'v19.22.0-rc16.34o' if APP_VERSION.endswith('34p') else 'v19.22.0-rc16.34n' if APP_VERSION.endswith('34o') else 'v19.22.0-rc16.34m' if APP_VERSION.endswith('34n') else 'v19.22.0-rc16.34l' if APP_VERSION.endswith('34m') else 'v19.22.0-rc16.34e' if APP_VERSION.endswith('34f') else 'v19.22.0-rc16.34f' if APP_VERSION.endswith('34g') else 'v19.22.0-rc16.34g' if APP_VERSION.endswith('34h') else 'v19.22.0-rc16.34h' if APP_VERSION.endswith('34i') else 'v19.22.0-rc16.34i' if APP_VERSION.endswith('34j') else 'v19.22.0-rc16.34j' if APP_VERSION.endswith('34k') else 'v19.22.0-rc16.34k')
for name in ('repositories/application.py', 'services/storage_service.py', 'services/autonomy_activation_service.py'):
    ast.parse((root / name).read_text())
source = (root / 'services/autonomy_activation_service.py').read_text()
assert 'self.analyses.list(limit=1)' in source
assert 'self.analyses.list(limit=limit, offset=offset)' in source
print('rc16.34f Activation history memory gate OK')
