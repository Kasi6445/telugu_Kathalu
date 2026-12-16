// Restrict served paths even if an existing Pages project still deploys the root.
const ROOT_PATHS = new Set([
  '/', '/index.html', '/story.html', '/favorites', '/favorites.html', '/404', '/404.html',
  '/robots.txt', '/sitemap.xml', '/manifest.json', '/sw.js', '/favicon.ico',
  '/categories.json', '/stories/index.json', '/apple-app-site-association',
  '/.well-known/apple-app-site-association', '/googlef3e553b29f5ceebc.html'
]);
const CATEGORIES = /^(?:neethi-kathalu|podupu-kathalu|tenali-rama|panchatantram|ramayanam|samethalu|janapadam|bhagavatam)$/;

export function isPublicPath(path) {
  if (ROOT_PATHS.has(path)) return true;
  if (path.includes('\\') || path.includes('//') || path.split('/').some(part => part === '..' || part.startsWith('.'))) return false;
  if (/^\/story\/[a-z0-9-]{1,180}(?:\/(?:index\.html)?)?$/i.test(path)) return true;
  if (/^\/stories\/\d{8}_\d{6}\/story\.json$/.test(path)) return true;
  if (/^\/stories\/\d{8}_\d{6}\/(?:images\/scene\d+\.(?:jpg|png)|audio\/scene\d+\.mp3)$/.test(path)) return true;
  if (/^\/(?:static|assets|assests)\/[a-z0-9_./-]+\.(?:css|js|png|jpg|jpeg|webp|ico|woff2?|ttf)$/i.test(path)) return true;
  const parts = path.split('/').filter(Boolean);
  return parts.length >= 1 && parts.length <= 2 && CATEGORIES.test(parts[0]) && (parts.length === 1 || parts[1] === 'index.html');
}

export async function onRequest(context) {
  let path;
  try { path = decodeURIComponent(new URL(context.request.url).pathname); }
  catch (_) { return new Response('Not found', { status: 404 }); }
  if (!isPublicPath(path)) return new Response('Not found', { status: 404, headers: { 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff' } });
  const response = await context.next();
  const headers = new Headers(response.headers);
  headers.set('X-Content-Type-Options', 'nosniff');
  headers.set('X-Frame-Options', 'DENY');
  headers.set('Referrer-Policy', 'strict-origin-when-cross-origin');
  headers.set('Permissions-Policy', 'camera=(), microphone=(), geolocation=()');
  headers.set('Strict-Transport-Security', 'max-age=31536000');
  headers.set('Content-Security-Policy', "default-src 'self'; script-src 'self' 'unsafe-inline' https://www.googletagmanager.com https://static.cloudflareinsights.com; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data: https://pub-558b12062e854257a35815cd84959ad0.r2.dev https://*.google-analytics.com https://*.googletagmanager.com https://www.google.com https://www.google.co.in https://stats.g.doubleclick.net; media-src 'self' https://pub-558b12062e854257a35815cd84959ad0.r2.dev; connect-src 'self' https://*.google-analytics.com https://*.analytics.google.com https://analytics.google.com https://www.google.com https://stats.g.doubleclick.net https://*.googletagmanager.com https://cloudflareinsights.com https://pub-558b12062e854257a35815cd84959ad0.r2.dev; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'");
  return new Response(response.body, { status: response.status, statusText: response.statusText, headers });
}
