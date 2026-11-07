from pathlib import Path
import re

html = Path('dist/api/golem/cli.html').read_text(encoding='utf-8')

# Find click.Group in context
for m in re.finditer(r'click\.Group', html):
    start = max(0, m.start() - 100)
    end = min(len(html), m.end() + 100)
    context = html[start:end]
    print(f"Found click.Group at position {m.start()}:")
    print(f"  ...{context}...")
    print()