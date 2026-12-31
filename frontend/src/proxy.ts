import { NextResponse } from 'next/server';
import type { NextRequest } from 'next/server';
import { jwtVerify } from 'jose';

const JWT_SECRET = process.env.JWT_SECRET;

export async function proxy(request: NextRequest) {
  // Public routes and API/upload proxies bypass Next.js page redirect guard
  if (
    request.nextUrl.pathname === '/' ||
    request.nextUrl.pathname.startsWith('/register') ||
    request.nextUrl.pathname.startsWith('/profile/') ||
    request.nextUrl.pathname.startsWith('/api/') ||
    request.nextUrl.pathname.startsWith('/uploads/') ||
    request.nextUrl.pathname.startsWith('/posters/')
  ) {
    return NextResponse.next();
  }

  const accessToken = request.cookies.get('access_token')?.value;
  const refreshToken = request.cookies.get('refresh_token')?.value;

  // 2. Truly unauthenticated: no tokens at all → redirect to login
  if (!accessToken && !refreshToken) {
    return NextResponse.redirect(new URL('/', request.url));
  }

  // 3. If an access token exists, cryptographically verify it
  if (accessToken) {
    try {
      if (!JWT_SECRET) {
        console.error('FATAL: JWT_SECRET is not defined in the environment variables.');
        return NextResponse.redirect(new URL('/', request.url));
      }
      const secret = new TextEncoder().encode(JWT_SECRET);
      await jwtVerify(accessToken, secret);

      // Token is valid and signed. Proceed normally.
      return NextResponse.next();

    } catch (error) {
      console.error('JWT Verification failed:', error);

      // If validation fails (expired or tampered) BUT a refresh token exists,
      // strip the bad access token and let the client-side AuthContext handle the refresh.
      if (refreshToken) {
        const response = NextResponse.next();
        response.cookies.delete('access_token');
        return response;
      }

      // Validation failed and no refresh token — kick them out cleanly.
      const response = NextResponse.redirect(new URL('/', request.url));
      response.cookies.delete('access_token');
      return response;
    }
  }

  // 4. No access token but refresh token exists → let the client trigger POST /refresh
  return NextResponse.next();
}

export default proxy;

export const config = {
  matcher: [
    '/((?!_next/static|_next/image|favicon\\.ico|.*\\.(?:svg|png|jpg|jpeg|gif|webp|ico|css|js|map|txt|xml|json|woff|woff2|ttf|eot)$).*)',
  ],
};
