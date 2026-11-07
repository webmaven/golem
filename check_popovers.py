import re
from pathlib import Path

api_dir = Path('dist/api/golem')
if not api_dir.exists():
    print("dist/api/golem does not exist")
    exit(0)

for html_file in sorted(api_dir.glob('*.html')):
    content = html_file.read_text(encoding='utf-8')
    popovers = re.findall(r'class="type-popover[^"]*"', content)
    links = re.findall(r'href="([^"]+)"', content)
    external_links = [l for l in links if l.startswith('http')]
    
    print(f'{html_file.name}: {len(popovers)} type-popover elements, {len(external_links)} external links')
    
    # Show unique link targets
    unique_targets = set(l for l in links if l.startswith('http'))
    if unique_targets:
        for t in sorted(unique_targets)[:5]:
            print(f'    EXTERNAL: {t}')