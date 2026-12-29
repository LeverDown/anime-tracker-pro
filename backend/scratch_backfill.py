import re

filepath = r'd:\PythonProjects\anime-tracker-pro\backend\scripts\backfill_series_names.py'
with open(filepath, 'r', encoding='utf-8') as f:
    content = f.read()

# 1. Import asyncio
if 'import asyncio' not in content:
    content = content.replace('import argparse', 'import argparse\nimport asyncio')

# 2. Make run_backfill async
content = content.replace('def run_backfill(', 'async def run_backfill(')

# 3. Await derive_series_name and _walk_chain
content = content.replace('series_name = derive_series_name(mal_id, title)', 'series_name = await derive_series_name(mal_id, title)')
content = content.replace('chain_nodes = _walk_chain(mal_id, visited)', 'chain_nodes = await _walk_chain(mal_id, visited)')

# 4. asyncio.run in main
content = content.replace('run_backfill(dry_run=args.dry_run, batch_size=args.batch_size)', 'asyncio.run(run_backfill(dry_run=args.dry_run, batch_size=args.batch_size))')

with open(filepath, 'w', encoding='utf-8') as f:
    f.write(content)
