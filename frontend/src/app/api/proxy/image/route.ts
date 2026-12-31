import { NextRequest, NextResponse } from 'next/server';

const ALLOWED_DOMAINS = new Set([
  's4.anilist.co',
  'cdn.myanimelist.net',
  'media.kitsu.io',
]);

const ALLOWED_IMAGE_MIME_TYPES = new Set([
  'image/jpeg',
  'image/jpg',
  'image/png',
  'image/webp',
  'image/gif',
  'image/avif',
]);

const MAX_IMAGE_BYTES = 10 * 1024 * 1024; // 10 MB
const FETCH_TIMEOUT_MS = 8000;
const MAX_REDIRECT_HOPS = 2;

function errorResponse(message: string, status: number): NextResponse {
  return new NextResponse(message, {
    status,
    headers: {
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
    },
  });
}

function validateImageUrl(rawUrl: string): URL | null {
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol !== 'https:') {
      return null;
    }
    if (parsed.username || parsed.password) {
      return null;
    }
    if (parsed.port && parsed.port !== '443') {
      return null;
    }
    const hostname = parsed.hostname.toLowerCase();
    if (!ALLOWED_DOMAINS.has(hostname)) {
      return null;
    }
    return parsed;
  } catch {
    return null;
  }
}

async function readBoundedBody(
  body: ReadableStream<Uint8Array> | null,
  maxBytes: number
): Promise<Uint8Array | null> {
  if (!body) {
    return null;
  }

  const reader = body.getReader();
  const chunks: Uint8Array[] = [];
  let totalBytes = 0;

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        break;
      }
      if (!value || value.byteLength === 0) {
        continue;
      }
      totalBytes += value.byteLength;
      if (totalBytes > maxBytes) {
        await reader.cancel();
        return null;
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }

  if (totalBytes === 0) {
    return new Uint8Array(0);
  }

  const combined = new Uint8Array(totalBytes);
  let offset = 0;
  for (const chunk of chunks) {
    combined.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return combined;
}

export async function GET(request: NextRequest) {
  const { searchParams } = new URL(request.url);
  const rawImageUrl = searchParams.get('url')?.trim();

  if (!rawImageUrl) {
    return errorResponse('Missing URL parameter', 400);
  }

  let currentUrl = validateImageUrl(rawImageUrl);
  if (!currentUrl) {
    return errorResponse('HTTPS URL on an authorized image host is required', 403);
  }

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);

  try {
    let response: Response | null = null;

    for (let hop = 0; hop <= MAX_REDIRECT_HOPS; hop += 1) {
      response = await fetch(currentUrl.toString(), {
        method: 'GET',
        redirect: 'manual',
        signal: controller.signal,
        headers: {
          // Omit browser Referer while sending standard browser headers for CDN compatibility.
          'User-Agent':
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
          Accept: 'image/avif,image/webp,image/png,image/jpeg,image/gif;q=0.9,*/*;q=0.1',
        },
      });

      if (response.status >= 300 && response.status < 400) {
        await response.body?.cancel();
        const location = response.headers.get('location');
        if (!location || hop === MAX_REDIRECT_HOPS) {
          return errorResponse('Too many or invalid upstream redirects', 502);
        }
        let nextUrl: URL | null = null;
        try {
          nextUrl = validateImageUrl(new URL(location, currentUrl).toString());
        } catch {
          nextUrl = null;
        }
        if (!nextUrl) {
          return errorResponse('Upstream redirect target is not authorized', 403);
        }
        currentUrl = nextUrl;
        continue;
      }

      break;
    }

    if (!response || response.status !== 200) {
      await response?.body?.cancel();
      const status = response && response.status >= 400 && response.status < 500 ? response.status : 502;
      return errorResponse(`Failed to fetch image: upstream returned ${response?.status ?? 'no response'}`, status);
    }

    const rawContentType = response.headers.get('content-type') || '';
    const mimeType = rawContentType.split(';')[0].trim().toLowerCase();
    if (!ALLOWED_IMAGE_MIME_TYPES.has(mimeType)) {
      await response.body?.cancel();
      return errorResponse('Upstream resource is not an allowed raster image', 415);
    }

    const contentLengthHeader = response.headers.get('content-length');
    if (contentLengthHeader) {
      const declaredLength = Number(contentLengthHeader);
      if (Number.isFinite(declaredLength) && declaredLength > MAX_IMAGE_BYTES) {
        await response.body?.cancel();
        return errorResponse('Image exceeds maximum allowed size', 413);
      }
    }

    if (!response.body) {
      return errorResponse('Upstream returned an empty image', 502);
    }

    const imageBytes = await readBoundedBody(response.body, MAX_IMAGE_BYTES);
    if (imageBytes === null) {
      return errorResponse('Image exceeds maximum allowed size', 413);
    }
    if (imageBytes.byteLength === 0) {
      return errorResponse('Upstream returned an empty image', 502);
    }

    return new NextResponse(Buffer.from(imageBytes), {
      status: 200,
      headers: {
        'Content-Type': mimeType,
        'Content-Length': String(imageBytes.byteLength),
        'X-Content-Type-Options': 'nosniff',
        'Content-Security-Policy': "default-src 'none'",
        'Cache-Control': 'public, s-maxage=31536000, stale-while-revalidate=59, immutable',
      },
    });
  } catch (error) {
    if (error instanceof Error && error.name === 'AbortError') {
      return errorResponse('Upstream image request timed out', 504);
    }
    console.error('Image proxy error:', error);
    return errorResponse('Internal Server Error', 500);
  } finally {
    clearTimeout(timeoutId);
  }
}
