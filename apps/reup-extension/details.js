// What a Douyin page says about the video on it (0.5): hashtags, posting date, creator id,
// collection, sound, counters, the creator's "AI-generated" statement. Two readings:
//   - the page's own data about the video it was opened with (exact; checked on a real page);
//   - what is written in the slide on screen (a feed: rounded counters, fewer fields).
// Read once when the operator sends or queues the video. Nothing here asks Douyin for anything.
// A classic script (the panel is one too): it puts its functions on `globalThis`.
(() => {
  const AI_STATEMENT = "内容由AI生成";
  const text = (value, max) =>
    typeof value === "string" && value.trim() ? value.trim().slice(0, max) : null;
  const whole = (value) => {
    const number = Number(value);
    return Number.isFinite(number) && number >= 0 ? Math.round(number) : null;
  };
  const tidy = (object) => {
    const out = {};
    for (const [key, value] of Object.entries(object)) {
      if (value === null || value === undefined) continue;
      if (Array.isArray(value) && !value.length) continue;
      out[key] = value;
    }
    return Object.keys(out).length ? out : null;
  };

  /** "13.9万" → 139000, "1.2亿" → 120000000, "613" → 613; anything else → null. */
  function parseCount(raw) {
    const match = String(raw ?? "")
      .replace(/[,\s]/g, "")
      .match(/^(\d+(?:\.\d+)?)(万|w|W|亿)?$/);
    if (!match) return null;
    const scale = match[2] === "亿" ? 1e8 : match[2] ? 1e4 : 1;
    return Math.round(Number(match[1]) * scale);
  }

  /** "5月3日" or "2025年5月3日" → that day (China time) as ISO; a day without a year is the
   *  latest such day that is not in the future. Relative forms ("3天前") are not guessed. */
  function parsePosted(raw, now = new Date()) {
    const match = String(raw ?? "").match(/(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日/);
    if (!match) return null;
    const [month, day] = [Number(match[2]), Number(match[3])];
    if (month < 1 || month > 12 || day < 1 || day > 31) return null;
    const at = (year) => new Date(Date.UTC(year, month - 1, day, -8)); // 00:00 in UTC+8
    let date = at(match[1] ? Number(match[1]) : now.getUTCFullYear());
    if (!match[1] && date > now) date = at(now.getUTCFullYear() - 1);
    return Number.isNaN(date.getTime()) ? null : date.toISOString();
  }

  function hashtagsOf(description) {
    const found = String(description ?? "").match(/[#＃][^\s#＃@]+/g) ?? [];
    return [...new Set(found.map((tag) => tag.slice(1).slice(0, 100)))].slice(0, 30);
  }

  /** The creator's stable id from a link to their page: /user/MS4w… */
  function creatorIdOf(href) {
    const match = String(href ?? "").match(/\/user\/(MS4w[\w-]{10,120})(?:[/?#]|$)/);
    return match ? match[1] : null;
  }

  /** From the page's data about one video (`RENDER_DATA`). */
  function fromPageData(node) {
    if (!node || typeof node !== "object") return { creatorId: null, details: null };
    const author = node.authorInfo ?? node.author ?? {};
    const stats = node.stats ?? node.statistics ?? {};
    const mix = node.mixInfo ?? node.mix_info ?? {};
    const music = node.music ?? {};
    const seconds = Number(node.createTime ?? node.create_time);
    const tags = (node.textExtra ?? node.text_extra ?? [])
      .map((entry) => text(entry?.hashtagName ?? entry?.hashtag_name, 100))
      .filter(Boolean);
    const description = text(node.desc, 4000);
    const secUid = text(author.secUid ?? author.sec_uid, 128);
    return {
      creatorId: secUid && /^[\w-]+$/.test(secUid) ? secUid : null,
      details: tidy({
        description,
        hashtags: [...new Set(tags.length ? tags : hashtagsOf(description))].slice(0, 30),
        posted_at:
          Number.isFinite(seconds) && seconds > 0 ? new Date(seconds * 1000).toISOString() : null,
        collection: text(mix.mixName ?? mix.mix_name, 200)
          ? tidy({
              name: text(mix.mixName ?? mix.mix_name, 200),
              episode: whole(mix.currentEpisode ?? mix.current_episode) || null,
              total: whole(mix.totalEpisode ?? mix.total_episode) || null,
            })
          : null,
        music_title: text(music.title, 300),
        music_author: text(music.author, 255),
        stats: tidy({
          likes: whole(stats.diggCount ?? stats.digg_count),
          comments: whole(stats.commentCount ?? stats.comment_count),
          favorites: whole(stats.collectCount ?? stats.collect_count),
          shares: whole(stats.shareCount ?? stats.share_count),
        }),
        read_from: "page_data",
      }),
    };
  }

  /**
   * From what is written in the slide on screen. `counts` holds the texts of the like, comment,
   * favourite and share buttons where the panel found them.
   */
  function fromScreen(
    { description, slideText, byline, counts = {}, authorHref } = {},
    now = new Date(),
  ) {
    const all = String(slideText ?? "");
    const collection = all.match(/合集\s*[·・:：]?\s*([^|｜\n]{1,200}?)\s*[|｜]/);
    const details = tidy({
      description: text(description, 4000),
      hashtags: hashtagsOf(description),
      posted_at: parsePosted(byline, now), // the line with the creator's name, nowhere else
      collection: collection ? { name: collection[1].trim() } : null,
      ai_generated: all.includes(AI_STATEMENT) ? true : null,
      stats: tidy({
        likes: parseCount(counts.likes),
        comments: parseCount(counts.comments),
        favorites: parseCount(counts.favorites),
        shares: parseCount(counts.shares),
      }),
    });
    return {
      creatorId: creatorIdOf(authorHref),
      details: details ? { ...details, read_from: "screen" } : null,
    };
  }

  globalThis.__affilioReupDetails = {
    AI_STATEMENT,
    creatorIdOf,
    fromPageData,
    fromScreen,
    hashtagsOf,
    parseCount,
    parsePosted,
  };
})();
