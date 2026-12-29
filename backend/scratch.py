from itertools import islice
import os

code = '''
from itertools import islice

def _chunked(iterable, n):
    it = iter(iterable)
    while True:
        chunk = list(islice(it, n))
        if not chunk: return
        yield chunk

def fetch_anilist_bulk(ids: list[int]) -> list[dict]:
    """
    Fetch multiple anime by AniList ID in batches of 50.
    Results are returned in the exact positional order as the input `ids` array.
    """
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
    
    # Process in chunks of 50 (AniList perPage maximum limit)
    for chunk in _chunked(ids, 50):
        variables = {'ids': chunk, 'page': 1, 'perPage': 50}
        try:
            anilist_limiter.acquire()
            r = requests.post(url, json={'query': query, 'variables': variables}, headers=COMMON_HEADERS, timeout=15)
            r.raise_for_status()
            data = r.json()
            media_list = data.get('data', {}).get('Page', {}).get('media', [])
            
            normalized = normalize_to_uif("anilist", media_list)
            for item in normalized:
                # normalize_to_uif returns 'idAniList' mapped
                results_map[item['idAniList']] = item
        except Exception as e:
            print(f"AniList Bulk Fetch Error for chunk: {e}")
    
    # Reconstitute in requested order
    final_results = []
    for aid in ids:
        final_results.append(results_map.get(aid))
    return final_results
'''

with open(r'd:\PythonProjects\anime-tracker-pro\backend\anilist.py', 'a', encoding='utf-8') as f:
    f.write('\n' + code)
