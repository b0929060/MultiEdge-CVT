"""One-time minimal integration; no patch context or newline dependency."""
import ast
from pathlib import Path

path = Path(__file__).resolve().parents[1] / 'scripts/edge_server.py'
raw = path.read_bytes()
text = raw.decode('utf-8-sig')
marker = '# Multi-mode sharing integration'
if marker in text:
    print('[OK] Multi-mode route already installed')
    raise SystemExit(0)
root = ast.parse(text)
required = {'HandoffMessage', 'receive'}
found = {n.name for n in root.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
if not required <= found:
    raise SystemExit('Server structure changed; no edits made. Share edge_server.py for review.')
anchors = [n for n in root.body if isinstance(n, ast.If) and isinstance(n.test, ast.Compare) and isinstance(n.test.left, ast.Name) and n.test.left.id == '__name__' and len(n.test.comparators) == 1 and isinstance(n.test.comparators[0], ast.Constant) and n.test.comparators[0].value == '__main__']
if len(anchors) != 1:
    raise SystemExit('Could not locate server main block; no edits made.')
newline = '\r\n' if b'\r\n' in raw else '\n'
block = '''# Multi-mode sharing integration
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.multi_mode_sharing import install_multimode_route
install_multimode_route(app, receive, HandoffMessage, args.camera)

'''.replace('\n', newline)
lines = text.splitlines(keepends=True)
lines.insert(anchors[0].lineno - 1, block)
updated = ''.join(lines)
ast.parse(updated)
path.write_bytes((b'\xef\xbb\xbf' if raw.startswith(b'\xef\xbb\xbf') else b'') + updated.encode('utf-8'))
print('[OK] Added /handoff/multi to scripts/edge_server.py')
