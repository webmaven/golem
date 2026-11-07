import re
from pathlib import Path

api_dir = Path('dist/api/golem')
for html_file in sorted(api_dir.glob('*.html')):
    content = html_file.read_text(encoding='utf-8')
    # Find click.Group or pluggy.HookImplMarker in context
    for pattern in [r'click\.(Group|Command)', r'pluggy\.(HookImplMarker|HookspecMarker|Hookimpl)']:
        for m in re.finditer(pattern, content):
            start = max(0, m.start() - 100)
            end = min(len(content), m.end() + 100)
            context = content[start:end]
            # Check if it's inside an ast-token span (type annotation context)
            is_ast_token = 'ast-token' in content[max(0, m.start()-200):m.start()]
            print(f'{html_file.name}: {m.group()}')
            print(f'  Context: ...{context[:200]}...')
            print(f'  In ast-token context: {is_ast_token}')
            print()