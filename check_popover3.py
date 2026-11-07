import re
from pathlib import Path

content = Path('dist/api/golem/config.html').read_text(encoding='utf-8')
# Find all type-popover elements
popovers = re.findall(r'<(a|span)[^>]*class="[^"]*type-popover[^"]*"[^>]*>(.*?)</\1>', content, re.DOTALL)
print(f'Found {len(popovers)} type-popover elements:')
for tag, content_inner in popovers:
    print(f'  <{tag}>{content_inner[:80]}</{tag}>')
# Also check for any links
links = re.findall(r'<a[^>]*href="([^"]+)"[^>]*>([^<]+)</a>', content)
print(f'\nAll links in page: {len(links)}')
for h, t in links[:10]:
    print(f'  {t} -> {h[:80]}')