import re
from pathlib import Path

api_dir = Path('dist/api/golem')
for html_file in sorted(api_dir.glob('*.html')):
    content = html_file.read_text(encoding='utf-8')
    # Look for pathlib.Path or just Path as a standalone type annotation
    # Also check for click.Group, pluggy.HookImplMarker, etc.
    patterns = [
        r'pathlib\.Path',
        r'\bPath\b',
        r'click\.(Group|Command|Option|Argument)',
        r'pluggy\.(HookImplMarker|HookspecMarker|Hookimpl)',
        r'pygments\.(lexer|formatter)\.(Lexer|Formatter)',
        r'griffe\.(Module|Class|Function|Attribute)',
    ]
    for pattern in patterns:
        matches = re.findall(pattern, content)
        if matches:
            print(f'{html_file.name}: {pattern} -> {len(matches)} matches')
            for m in matches[:3]:
                print(f'    {m}')