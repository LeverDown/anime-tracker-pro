import { useEffect, useState } from 'react';
import api from '@/lib/axios';

/**
 * Cover art for the sign-in background.
 * Add image URLs here (remote, or "/posters/name.jpg" from public/posters).
 * While this is empty, covers come from the public GET /anime/top endpoint.
 */
export const POSTER_URLS: string[] = [];

interface TopResponse {
  data?: { images?: { jpg?: { large_image_url?: string } } }[];
}

export function usePosterUrls(): string[] {
  const [urls, setUrls] = useState<string[]>(POSTER_URLS);

  useEffect(() => {
    if (POSTER_URLS.length > 0) return;
    let active = true;
    api
      .get<TopResponse>('/anime/top', { params: { per_page: 40 } })
      .then(({ data }) => {
        const found = (data.data ?? [])
          .map((anime) => anime.images?.jpg?.large_image_url)
          .filter((url): url is string => Boolean(url));
        if (active) setUrls(found);
      })
      // The artwork is decorative: on failure the plain backdrop stays.
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  return urls;
}
