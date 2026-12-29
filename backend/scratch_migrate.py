import re
import os

filepath = r'd:\PythonProjects\anime-tracker-pro\backend\anilist.py'
with open(filepath, 'r', encoding='utf-8') as f:
    content = f.read()

# 1. Imports
if 'import httpx' not in content:
    content = content.replace('import requests', 'import requests\nimport httpx\nimport asyncio')

# 2. Make fetch functions async
for func in ['fetch_anilist', 'fetch_from_anilist', 'fetch_anilist_media', 'fetch_anilist_relations', 'fetch_seasonal_intel', 'fetch_anilist_top', 'fetch_anilist_user_list', 'fetch_airing_schedule']:
    content = re.sub(rf'^def {func}\(', f'async def {func}(', content, flags=re.MULTILINE)

# 3. Async cache and limiter calls
content = re.sub(r'cache\.get\(', 'await cache.get(', content)
content = re.sub(r'cache\.set\(', 'await cache.set(', content)
content = re.sub(r'anilist_limiter\.acquire\(\)', 'await anilist_limiter.acquire()', content)

# 4. HTTPX Replacements
def httpx_replacer(match):
    indent = match.group(1)
    varname = match.group(2)
    args = match.group(3)
    # Fix the missing parenthesis from regex match bug if we have trailing `))` in args.
    # Actually, we shouldn't use greedy or non-greedy blindly.
    # The regex `(.*?)` up to `\)` will break on nested parens: `json={'variables': {'id': int(id)}})`.
    # Let's fix this by not using regex for the requests.post replacement!
    pass

# We'll replace it line by line to avoid nested paren issues.
lines = content.split('\n')
for i, line in enumerate(lines):
    if ' = requests.post(' in line:
        # e.g., `        response = requests.post(url, json={...}, timeout=15)`
        indent = line[:len(line) - len(line.lstrip())]
        varname = line.split('=')[0].strip()
        args = line.split('requests.post(')[1]
        
        # We need to find the matching closing paren, but usually it's at the end of the line.
        # Let's just do a string replace on the line:
        new_line = line.replace('requests.post(', 'await client.post(')
        lines[i] = f"{indent}async with httpx.AsyncClient() as client:\n{indent}    {new_line.strip()}\n{indent}    await anilist_limiter.update_limits({varname}.headers)"

content = '\n'.join(lines)

# 5. Fix Exception Type
content = content.replace('requests.exceptions.HTTPError', 'httpx.HTTPStatusError')

# 6. Optimization #2: Trim bloated query in fetch_anilist
bloat_query = """          relations {
            edges {
              relationType
              node { id idMal }
            }
          }
          trailer { site id }
          characters(sort: ROLE, perPage: 6) {
            edges {
              node { name { full } image { large } }
              voiceActors(language: JAPANESE) { name { full } image { large } }
            }
          }"""
lean_query = """          trailer { site id }"""
content = content.replace(bloat_query, lean_query)

content = content.replace("'characters': item.get('characters', {}).get('edges', []),", "'characters': [],")
content = content.replace("'relations': item.get('relations', {}).get('edges', [])", "'relations': []")

# 7. Add fetch_anilist_bulk at the end
bulk_code = '''
from itertools import islice

def _chunked(iterable, n):
    it = iter(iterable)
    while True:
        chunk = list(islice(it, n))
        if not chunk: return
        yield chunk

async def fetch_anilist_bulk(ids: list[int]) -> list[dict]:
    if not ids: return []
    
    url = 'https://graphql.anilist.co'
    query = """
    query ($ids: [Int], $page: Int, $perPage: Int) {
      Page (page: $page, perPage: $perPage) {
        media (id_in: $ids, type: ANIME) {
          id
          idMal
          title { english romaji }
          coverImage { extraLarge }
          averageScore
          episodes
          genres
          description
          status
          format
        }
      }
    }
    """
    
    results_map = {}
    for chunk in _chunked(ids, 50):
        variables = {'ids': chunk, 'page': 1, 'perPage': 50}
        try:
            await anilist_limiter.acquire()
            async with httpx.AsyncClient() as client:
                r = await client.post(url, json={'query': query, 'variables': variables}, headers=COMMON_HEADERS, timeout=15)
                await anilist_limiter.update_limits(r.headers)
            r.raise_for_status()
            data = r.json()
            media_list = data.get('data', {}).get('Page', {}).get('media', [])
            
            normalized = normalize_to_uif("anilist", media_list)
            for item in normalized:
                results_map[item['idAniList']] = item
        except Exception as e:
            print(f"AniList Bulk Fetch Error for chunk: {e}")
            
    final_results = []
    for aid in ids:
        final_results.append(results_map.get(aid))
    return final_results
'''

if 'fetch_anilist_bulk' not in content:
    content += bulk_code

with open(filepath, 'w', encoding='utf-8') as f:
    f.write(content)
