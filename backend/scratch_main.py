import re

filepath = r'd:\PythonProjects\anime-tracker-pro\backend\main.py'
with open(filepath, 'r', encoding='utf-8') as f:
    content = f.read()

# Make target functions async
targets = [
    'discover_anime',
    'get_schedule',
    'get_recommendations',
    'get_seasonal',
    'get_top_anime',
    'get_smart_relations',
    'get_anime_details',
    'execute_anilist_sync'
]
for t in targets:
    content = re.sub(rf'^def {t}\(', f'async def {t}(', content, flags=re.MULTILINE)

# discover_anime: data, page_info = await al.fetch_anilist(...)
content = re.sub(r'data,\s*page_info\s*=\s*al\.fetch_anilist\(', r'data, page_info = await al.fetch_anilist(', content)
content = re.sub(r'candidates,\s*_\s*=\s*al\.fetch_anilist\(', r'candidates, _ = await al.fetch_anilist(', content)
content = re.sub(r'stream_candidates,\s*stream_page_info\s*=\s*al\.fetch_anilist\(', r'stream_candidates, stream_page_info = await al.fetch_anilist(', content)

# get_schedule
content = re.sub(r'schedules\s*=\s*al\.fetch_airing_schedule\(', r'schedules = await al.fetch_airing_schedule(', content)

# get_recommendations
content = content.replace('genre_weights = cache.get(cache_key)', 'genre_weights = await cache.get(cache_key)')
content = content.replace('cache.set(cache_key, genre_weights, ttl=86400)', 'await cache.set(cache_key, genre_weights, ttl=86400)')

# get_seasonal
content = re.sub(r'data,\s*page_info\s*=\s*al\.fetch_seasonal_intel\(', r'data, page_info = await al.fetch_seasonal_intel(', content)

# get_top_anime
content = re.sub(r'data,\s*page_info\s*=\s*al\.fetch_anilist_top\(', r'data, page_info = await al.fetch_anilist_top(', content)

# get_smart_relations
content = re.sub(r'al\.fetch_anilist_relations\(idMal\)', r'await al.fetch_anilist_relations(idMal)', content)

# get_anime_details
content = re.sub(r'data\s*=\s*engine\.resolve_anime_details\(media_id\)', r'data = await engine.resolve_anime_details(media_id)', content)

# execute_anilist_sync
content = re.sub(r'data_list\s*=\s*al\.fetch_anilist_user_list\(username\)', r'data_list = await al.fetch_anilist_user_list(username)', content)

with open(filepath, 'w', encoding='utf-8') as f:
    f.write(content)
