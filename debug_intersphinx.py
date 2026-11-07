from golem.config import load_config, find_default_config_path
from golem.plugins.apidoc.core.api import AsciiDocApi
from golem.plugins.apidoc.core.intersphinx import fetch_objects_inv
from golem.plugins.apidoc.core.api import ApiGenOptions

cfg = load_config(find_default_config_path())
print("intersphinx_mapping:", cfg.intersphinx_mapping)

# Try loading each inventory
for name, (url, local_path) in cfg.intersphinx_mapping.items():
    inventory, error = fetch_objects_inv(url)
    if inventory:
        print(f"  {name}: {len(inventory)} symbols loaded OK")
        # Check for click.Group specifically
        if 'click' in name.lower():
            for key in inventory:
                if 'Group' in key or 'Command' in key:
                    print(f"    Found: {key} -> {inventory[key]['uri'][:60]}")
    else:
        print(f"  {name}: FAILED - {error}")

# Now test the full pipeline
api = AsciiDocApi(search_paths=['src'], options=ApiGenOptions())
for name, (url, local_path) in cfg.intersphinx_mapping.items():
    inventory, error = fetch_objects_inv(url)
    if inventory:
        api.intersphinx_inventory.update(inventory)

print(f"\nTotal intersphinx entries loaded: {len(api.intersphinx_inventory)}")

# Check if click.Group is in the inventory
for key in api.intersphinx_inventory:
    if 'click.Group' == key or 'Group' == key:
        print(f"Found click.Group entry: {key} -> {api.intersphinx_inventory[key]['uri'][:60]}")

# Now build a link map for golem.config module
api2 = AsciiDocApi(search_paths=['src'], options=ApiGenOptions())
for name, (url, local_path) in cfg.intersphinx_mapping.items():
    inventory, error = fetch_objects_inv(url)
    if inventory:
        api2.intersphinx_inventory.update(inventory)

# Load the golem.config module
mod = api2.load_package("golem.config")
link_map = api2._build_link_map(mod)

# Check if click.Group is in the link map
print(f"\nLink map has {len(link_map)} entries")
for key in sorted(link_map.keys()):
    if 'Group' in key or 'Click' in key or 'click' in key.lower():
        print(f"  {key} -> {link_map[key]['target'][:60]}")