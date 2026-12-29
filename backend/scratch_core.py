import re

# Fix series_grouper.py
sg_path = r'd:\PythonProjects\anime-tracker-pro\backend\core\series_grouper.py'
with open(sg_path, 'r', encoding='utf-8') as f:
    sg = f.read()

sg = re.sub(r'^def _walk_chain\(', 'async def _walk_chain(', sg, flags=re.MULTILINE)
sg = re.sub(r'^def derive_series_name\(', 'async def derive_series_name(', sg, flags=re.MULTILINE)

sg = sg.replace('edges = fetch_anilist_relations(seed_mal_id)', 'edges = await fetch_anilist_relations(seed_mal_id)')
sg = sg.replace('cached = cache.get(redis_key)', 'cached = await cache.get(redis_key)')
sg = sg.replace('cache.set(redis_key, "__STANDALONE__", ttl=86400)', 'await cache.set(redis_key, "__STANDALONE__", ttl=86400)')
sg = sg.replace('cache.set(redis_key, canonical, ttl=86400)', 'await cache.set(redis_key, canonical, ttl=86400)')
sg = sg.replace('members.extend(_walk_chain(node_mal_id, visited, depth + 1))', 'members.extend(await _walk_chain(node_mal_id, visited, depth + 1))')
sg = sg.replace('chain.extend(_walk_chain(mal_id, visited))', 'chain.extend(await _walk_chain(mal_id, visited))')

with open(sg_path, 'w', encoding='utf-8') as f:
    f.write(sg)

# Fix worker.py
w_path = r'd:\PythonProjects\anime-tracker-pro\backend\core\worker.py'
with open(w_path, 'r', encoding='utf-8') as f:
    w = f.read()

w = w.replace('await asyncio.to_thread(anilist_limiter.acquire)', 'await anilist_limiter.acquire()')
w = re.sub(r'best_match = await asyncio\.to_thread\(\n?\s*fetch_anilist_media,\n?\s*mal_id if mal_id else anilist_id,\n?\s*is_mal=bool\(mal_id\)\n?\s*\)', 'best_match = await fetch_anilist_media(mal_id if mal_id else anilist_id, is_mal=bool(mal_id))', w, flags=re.MULTILINE)

w = w.replace('s_name = await asyncio.to_thread(derive_series_name, mal_id)', 's_name = await derive_series_name(mal_id)')
w = w.replace('chain_nodes = await asyncio.to_thread(_walk_chain, mal_id, visited)', 'chain_nodes = await _walk_chain(mal_id, visited)')
w = w.replace('schedule = fetch_airing_schedule(day_name, user_tz)', 'schedule = await fetch_airing_schedule(day_name, user_tz)')
w = w.replace('res = fetch_seasonal_intel(year, season, 1)', 'res = await fetch_seasonal_intel(year, season, 1)')
w = w.replace('cache.set(f"user:{username}:genre_weights", weights, ttl=86400)', 'await cache.set(f"user:{username}:genre_weights", weights, ttl=86400)')

with open(w_path, 'w', encoding='utf-8') as f:
    f.write(w)
