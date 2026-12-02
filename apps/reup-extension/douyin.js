// Which Douyin video a page shows, from its address only. Mirrors
// apps/api/src/affilio/modules/studio/douyin.py (video_id_of); AFFILIO checks again.

export const VIDEO_HOSTS = new Set([
  "douyin.com",
  "www.douyin.com",
  "m.douyin.com",
  "iesdouyin.com",
  "www.iesdouyin.com",
  "m.iesdouyin.com",
]);
// Douyin pages that never show a single video.
const OTHER_HOSTS = new Set(["live.douyin.com"]);
const VIDEO_PATH = /^\/(?:share\/)?video\/(\d{15,21})\/?$/;
const VIDEO_ID = /^\d{15,21}$/;

/** "video", "not_video" (a Douyin page without a video) or "not_douyin", with the id. */
export function readPage(address) {
  let url;
  try {
    url = new URL(address);
  } catch {
    return { kind: "not_douyin" };
  }
  const host = url.hostname.toLowerCase().replace(/\.$/, "");
  if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) {
    return { kind: "not_douyin" };
  }
  if (OTHER_HOSTS.has(host)) return { kind: "not_video" };
  if (!VIDEO_HOSTS.has(host)) return { kind: "not_douyin" };
  const path = url.pathname.match(VIDEO_PATH);
  if (path) return { kind: "video", id: path[1] };
  // A video opened over another page: /user/…?modal_id=…, /discover?modal_id=…
  const modal = url.searchParams.get("modal_id");
  if (modal && VIDEO_ID.test(modal)) return { kind: "video", id: modal };
  return { kind: "not_video" };
}

export const canonicalUrl = (id) => `https://www.douyin.com/video/${id}`;

/** The AFFILIO page that takes over. Only the canonical video URL leaves the browser. */
export function affilioTarget(base, id) {
  const target = new URL("/reup", base);
  target.searchParams.set("douyin", canonicalUrl(id));
  return target.toString();
}

/** An AFFILIO address the operator typed: http(s), no credentials, nothing after the host. */
export function normalizeBase(value) {
  let url;
  try {
    url = new URL(value.trim());
  } catch {
    return null;
  }
  if (!["http:", "https:"].includes(url.protocol) || url.username || url.password) return null;
  return url.origin;
}
