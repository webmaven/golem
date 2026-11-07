import re
from pathlib import Path

api_dir = Path('dist/api/golem')
if not api_dir.exists():
    print('No dist/api/golem directory - docs not built yet')
    exit(0)

# Check each HTML page for type-popover links AND type tokens
for html_file in sorted(api_dir.glob('*.html')):
    content = html_file.read_text(encoding='utf-8')
    
    # Check for any type-popover links (clickable)
    popover_links = re.findall(r'<a[^>]*class="[^"]*type-popover[^"]*"[^>]*>', content)
    external_links = [(h, t) for h, t in re.findall(r'<a[^>]*href="([^"]+)"[^>]*>([^<]+)</a>', content) if h.startswith('http')]
    
    # Check for plain type-popover spans (not linked)
    plain_spans = re.findall(r'<span[^>]*class="[^"]*type-popover[^"]*"[^>]*>([^<]+)</span>', content)
    
    if popover_links or plain_spans:
        print(f'{html_file.name}:')
        print(f'  Popover links: {len(popover_links)}')
        for link in popover_links[:5]:
            print(f'    {link[:100]}')
        print(f'  External links: {len(external_links)}')
        for h, t in external_links[:3]:
            print(f'    {t} -> {h[:80]}')
        print(f'  Plain type-popover spans: {len(plain_spans)}')
        for s in plain_spans[:5]:
            print(f'    {s[:80]}')
        print()