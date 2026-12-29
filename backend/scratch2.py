import re

def migrate_anilist():
    filepath = r'd:\PythonProjects\anime-tracker-pro\backend\anilist.py'
    with open(filepath, 'r', encoding='utf-8') as f:
        content = f.read()

    # 1. Import httpx
    if 'import httpx' not in content:
        content = content.replace('import requests', 'import requests\nimport httpx\nimport asyncio')

    # 2. Async definitions
    funcs = [
        'fetch_anilist',
        'fetch_anilist_media',
        'fetch_anilist_relations',
        'fetch_seasonal_intel',
        'fetch_anilist_top',
        'fetch_anilist_user_list',
        'fetch_anilist_bulk'
    ]
    for func in funcs:
        content = re.sub(rf'^def {func}\(', f'async def {func}(', content, flags=re.MULTILINE)

    # 3. Cache operations
    content = re.sub(r'cache\.get\(', 'await cache.get(', content)
    content = re.sub(r'cache\.set\(', 'await cache.set(', content)

    # 4. Rate limiter
    content = re.sub(r'anilist_limiter\.acquire\(\)', 'await anilist_limiter.acquire()', content)

    # 5. Requests -> HTTPX
    # Find patterns like:
    # response = requests.post(url, json={'query': graph_query, 'variables': variables}, headers=COMMON_HEADERS, timeout=15)
    # We will replace `requests.post` with `async with httpx.AsyncClient() as client:\n            response = await client.post`
    
    def replacer(match):
        indent = match.group(1)
        var_name = match.group(2)
        args = match.group(3)
        return f"async with httpx.AsyncClient() as client:\n{indent}    {var_name} = await client.post({args})\n{indent}    await anilist_limiter.update_limits({var_name}.headers)"
    
    content = re.sub(r'^(\s*)([a-zA-Z0-9_]+)\s*=\s*requests\.post\((.*?)\)', replacer, content, flags=re.MULTILINE)

    # 6. Exceptions
    content = content.replace('requests.exceptions.HTTPError', 'httpx.HTTPStatusError')

    # Fix any json decoding: `response.json()` -> `response.json()` is same in httpx
    # `r.raise_for_status()` -> same in httpx
    # `res.status_code` -> same in httpx
    
    # 7. Any remaining requests.post if any?
    # (Should be handled by the regex)

    with open(filepath, 'w', encoding='utf-8') as f:
        f.write(content)

if __name__ == "__main__":
    migrate_anilist()
