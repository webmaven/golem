import re
from pathlib import Path

content = Path('dist/api/golem/config.html').read_text(encoding='utf-8')
signatures = re.findall(r'<span class="ast-token[^"]*">([^<]+)</span>', content)
print('Found tokens:', signatures[:20])
popovers = re.findall(r'type-popover', content)
print(f'type-popover count: {len(popovers)}')