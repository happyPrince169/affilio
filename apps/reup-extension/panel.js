// AFFILIO Reup panel on Douyin pages. Reads only what the operator is looking at: the address,
// the video element in view and the page title. Nothing happens without a click.
(() => {
  if (window.__affilioReup) return;
  window.__affilioReup = true;

  // Opened like this, Douyin's page data describes the video and names whole MP4 files for it
  // (seen on real pages, also for a video that its /video/ page and the feed only streamed).
  const OWN_PAGE = "https://www.douyin.com/jingxuan?modal_id=";
  const CHALLENGE = [
    "#captcha_container",
    "#captcha-verify-image",
    ".captcha_verify_container",
    "iframe[src*='verifycenter']",
    "iframe[src*='captcha']",
  ];
  const LOGIN = ["#login-panel-new", "[id^='login-pannel']", "[data-e2e='login-modal']"];
  const CREATOR = ["[data-e2e='video-author-title']", "[data-e2e='feed-video-nickname']"];

  /** The video in view: the largest visible one, preferring one that plays. */
  const MEDIA_HOST =
    /(^|\.)(douyinvod\.com|zjcdn\.com|douyincdn\.com|bytecdn\.cn|bytevcloudcdn\.com)$/;
  const isMedia = (url) => url.protocol === "https:" && MEDIA_HOST.test(url.hostname);

  // Douyin loads hundreds of resources: the page's own list stops at 250, so every media request
  // is noted here as it happens (only addresses on Douyin's video hosts, at most 300).
  const noted = [];
  try {
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        try {
          const url = new URL(entry.name);
          if (isMedia(url)) noted.push(url.toString());
        } catch {
          // not an address
        }
      }
      if (noted.length > 300) noted.splice(0, noted.length - 300);
    }).observe({ type: "resource", buffered: true });
  } catch {
    // no observer: the page's own list is used
  }
  // In a feed (search results, recommendations, a creator's videos opened one over another)
  // Douyin keeps the previous and next videos loaded beside the one playing, and marks the one
  // on screen with its id. That mark says which video the operator is looking at; the address
  // is used when there is no mark.
  const VIDEO_ID = /^\d{15,21}$/;
  const addressVideoId = () =>
    location.pathname.match(/\/video\/(\d{15,21})/)?.[1] ??
    new URLSearchParams(location.search).get("modal_id");
  function activeSlide() {
    // After a video is closed Douyin may keep its slide in the page, out of sight. When the
    // address names no video, a slide counts only if it is what lies in the middle of the screen.
    const named = Boolean(addressVideoId());
    const middle = named ? [] : document.elementsFromPoint(innerWidth / 2, innerHeight / 2);
    return (
      [...document.querySelectorAll("[data-e2e='feed-active-video'][data-e2e-vid]")].find(
        (element) => {
          const box = element.getBoundingClientRect();
          return (
            VIDEO_ID.test(element.getAttribute("data-e2e-vid")) &&
            box.width > 120 &&
            box.height > 120 &&
            box.bottom > 0 &&
            box.top < innerHeight &&
            (named || middle.some((top) => element.contains(top)))
          );
        },
      ) ?? null
    );
  }
  const pageVideoId = () => activeSlide()?.getAttribute("data-e2e-vid") ?? addressVideoId();

  /**
   * A streamed player loads one MP4 file in ranges; the page's own network records name it. Only an
   * address that carries this video's id is used, never a guess among preloaded videos.
   */
  function streamedFile(id) {
    const names = [...performance.getEntriesByType("resource").map((e) => e.name), ...noted];
    const media = [...new Set(names)]
      .map((name) => {
        try {
          return new URL(name);
        } catch {
          return null;
        }
      })
      .filter((url) => url && isMedia(url));
    // For the operator to copy from the console when nothing matches: hosts, paths and parameter
    // names only, never values (they hold access tokens).
    if (!media.some((url) => id && url.searchParams.get("__vid") === id)) {
      console.info(
        "[AFFILIO Reup] media requests:",
        JSON.stringify(
          media
            .slice(-12)
            .map(
              (url) =>
                `${url.hostname}${url.pathname.slice(0, 48)} ?${[...url.searchParams.keys()].join(",")}`,
            ),
        ),
      );
    }
    const audio = (url) => /audio/.test(url.searchParams.get("mime_type") ?? "");
    const mine = media.filter((url) => id && url.searchParams.get("__vid") === id && !audio(url));
    const separateAudio = media.some(
      (url) => id && url.searchParams.get("__vid") === id && audio(url),
    );
    return {
      urls: [...new Set(mine.reverse().map((url) => url.toString()))],
      separateAudio,
      seen: `${media.length} media request(s), ${mine.length} for this video${separateAudio ? ", separate audio" : ""}`,
    };
  }

  /**
   * The page's own description of the video it was opened with (`<script id="RENDER_DATA">`,
   * URL-encoded JSON): exact id, progressive MP4 addresses, size, description and creator.
   * After Douyin switches video without reloading, it still describes the first one: then the id
   * does not match and it is not used.
   */
  function pageNode(id) {
    const element = document.getElementById("RENDER_DATA");
    if (!id || !element?.textContent) return null;
    let data;
    try {
      data = JSON.parse(decodeURIComponent(element.textContent));
    } catch {
      return null;
    }
    let found = null;
    const walk = (node, depth) => {
      if (found || !node || typeof node !== "object" || depth > 14) return;
      if (String(node.awemeId ?? node.aweme_id) === id && node.video?.playAddr) {
        found = node;
        return;
      }
      for (const value of Object.values(node)) walk(value, depth + 1);
    };
    walk(data, 0);
    return found;
  }

  function renderData(id) {
    const found = pageNode(id);
    if (!found) return null;
    const urls = (found.video.playAddr ?? [])
      .map((entry) => (typeof entry === "string" ? entry : entry?.src))
      .filter((src) => typeof src === "string")
      .map((src) => (src.startsWith("//") ? `https:${src}` : src))
      .filter((src) => src.startsWith("https://"));
    return {
      urls,
      size: Number(found.video.dataSize) || 0,
      title: typeof found.desc === "string" ? found.desc : null,
      creator: found.authorInfo?.nickname ?? found.author?.nickname ?? null,
    };
  }

  // What the page says about the video (0.5, `details.js`): from the page's own data when it
  // describes this video, otherwise from what is written in the slide on screen.
  const COUNTERS = {
    likes: "[data-e2e='video-player-digg']",
    comments: "[data-e2e='feed-comment-icon']",
    favorites: "[data-e2e='video-player-collect']",
    shares: "[data-e2e='video-player-share']",
  };
  function readFacts(id, slide, description) {
    const reader = globalThis.__affilioReupDetails;
    if (!reader) return { creatorId: null, details: null };
    try {
      const slideText = slide?.innerText?.slice(0, 6000) ?? "";
      const node = pageNode(id);
      if (node) {
        const facts = reader.fromPageData(node);
        if (facts.details && slideText.includes(reader.AI_STATEMENT))
          facts.details.ai_generated = true;
        return facts;
      }
      // Without the slide on screen there is no telling whose date, link or counters the page
      // shows (comments and suggestions carry them too): then nothing is read.
      if (!slide) return { creatorId: null, details: null };
      const counts = {};
      for (const [name, selector] of Object.entries(COUNTERS))
        counts[name] = slide.querySelector(selector)?.textContent?.trim() ?? null;
      // The creator's link and the posting date are taken next to the creator's name only.
      const name = CREATOR.map((s) => slide.querySelector(s)).find(Boolean);
      // The line around the name ("@name · 5月3日"): a few steps up, never past a short line.
      let byline = "";
      for (let node = name, up = 0; node?.parentElement && up < 3; up += 1) {
        node = node.parentElement;
        const line = node === slide ? "" : (node.innerText ?? "");
        if (!line || line.length > 120) break;
        byline = line;
      }
      return reader.fromScreen({
        description,
        slideText,
        byline,
        counts,
        authorHref: name?.closest("a[href*='/user/']")?.getAttribute("href"),
      });
    } catch {
      return { creatorId: null, details: null }; // never in the way of the video itself
    }
  }

  /** The creator's name as written, without the label of a badge beside it ("认证徽章"). */
  function nameOf(element) {
    if (!element) return null;
    const copy = element.cloneNode(true);
    for (const extra of copy.querySelectorAll("svg, img, [aria-hidden='true']")) extra.remove();
    const name = (copy.textContent ?? "").replace(/\s*认证徽章\s*/gu, " ").trim();
    return name || null;
  }

  const sourcesOf = (video) => [
    ...new Set(
      [video.currentSrc, video.src, ...[...video.querySelectorAll("source")].map((s) => s.src)]
        .filter(Boolean)
        .map((u) => (u.startsWith("//") ? `https:${u}` : u)),
    ),
  ];

  /**
   * The video the operator is looking at, as xdouyin found it (a `video` with `source` children,
   * usually inside `xg-video-container`), but chosen by what is on top in the middle of the
   * screen: on a `modal_id` page the feed behind the opened video has players of the same size.
   */
  function findMedia() {
    const onTop = document
      .elementsFromPoint(innerWidth / 2, innerHeight / 2)
      .map((element) =>
        element instanceof HTMLVideoElement
          ? element
          : element.closest("xg-video-container, .xgplayer")?.querySelector("video"),
      )
      .filter(Boolean);
    const visible = [...document.querySelectorAll("video")]
      .map((video) => ({ video, box: video.getBoundingClientRect() }))
      .filter(
        ({ box }) => box.width > 120 && box.height > 120 && box.bottom > 0 && box.top < innerHeight,
      )
      .sort(
        (a, b) =>
          Number(!b.video.paused) - Number(!a.video.paused) ||
          b.box.width * b.box.height - a.box.width * a.box.height,
      )
      .map(({ video }) => video);
    // Title, creator and player are read inside the slide on screen: the page also holds those
    // of the neighbouring videos.
    const slide = activeSlide();
    const inSlide = slide ? [...slide.querySelectorAll("video")] : [];
    const candidates = [...new Set([...inSlide, ...onTop, ...visible])];
    // The first candidate that has an address at all: one without is a placeholder.
    const video = candidates.find((v) => sourcesOf(v).length) ?? null;
    const unique = video ? sourcesOf(video) : [];
    const within = slide ?? document;
    const creator = CREATOR.map((s) => nameOf(within.querySelector(s))).find(Boolean);
    const onScreen = slide?.querySelector("[data-e2e='video-desc']")?.textContent?.trim();
    const pageTitle = (onScreen || document.title).slice(0, 300);
    const all = [...document.querySelectorAll("video")];
    let urls = unique.filter((u) => u.startsWith("https://"));
    // Douyin often keeps the playing video's MP4 addresses in a hidden <video> (as xdouyin read
    // them), each tagged with the video id (`__vid`). Those are exact: preloaded feed videos have
    // other ids. CDN files first, Douyin's own play address last.
    const id = pageVideoId();
    const tagged = id
      ? [...new Set(all.flatMap(sourcesOf))].filter((u) => {
          try {
            const url = new URL(u);
            return url.protocol === "https:" && url.searchParams.get("__vid") === id;
          } catch {
            return false;
          }
        })
      : [];
    if (tagged.length) {
      urls = tagged.sort(
        (a, b) => Number(a.includes("/aweme/v1/play")) - Number(b.includes("/aweme/v1/play")),
      );
    }
    const described = renderData(id);
    const facts = readFacts(id, slide, onScreen);
    if (described?.urls.length) {
      return {
        ...facts,
        urls: described.urls,
        size: described.size,
        streamed: false,
        title: described.title || pageTitle,
        creator: (described.creator || creator || "").replace(/^@/, "").slice(0, 255) || null,
        seen: "page data",
      };
    }
    const streamed = !urls.length && unique.some((u) => u.startsWith("blob:"));
    const network = streamed ? streamedFile(pageVideoId()) : null;
    // Audio in its own file means video-only pieces: not one file, so not taken.
    if (network && !network.separateAudio) urls = network.urls;
    return {
      ...facts,
      urls,
      streamed: streamed && !urls.length,
      title: pageTitle,
      creator: creator ? creator.replace(/^@/, "").slice(0, 255) : null,
      // For the message when nothing is found: what the page offered.
      seen:
        `${all.length} video(s), ${all.filter((v) => sourcesOf(v).some((u) => u.startsWith("https://"))).length} with a file address, ${all.filter((v) => sourcesOf(v).some((u) => u.startsWith("blob:"))).length} streamed` +
        (network ? `; ${network.seen}` : ""),
    };
  }

  // Douyin keeps some of these in the page, hidden, until it needs them: only a visible one
  // means the operator is being asked something.
  const shown = (selector) =>
    [...document.querySelectorAll(selector)].some((element) => {
      const box = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      return (
        box.width > 40 &&
        box.height > 40 &&
        style.display !== "none" &&
        style.visibility !== "hidden" &&
        Number(style.opacity) > 0.1 &&
        box.bottom > 0 &&
        box.top < innerHeight
      );
    });
  const needsPerson = () => (CHALLENGE.some(shown) ? "verify" : LOGIN.some(shown) ? "login" : null);

  // ------------------------------------------------------------------------- the panel
  const host = document.createElement("div");
  host.style.cssText = "position:fixed;right:16px;bottom:88px;z-index:2147483647;";
  const root = host.attachShadow({ mode: "open" });
  root.innerHTML = `
    <style>
      :host { all: initial; }
      .box { font: 13px/1.4 system-ui, sans-serif; color: #f5f5f4; background: #1c1917ee;
        border: 1px solid #44403c; border-radius: 12px; padding: 10px 12px; width: 248px;
        box-shadow: 0 8px 24px #0006; }
      .head { display: flex; align-items: center; gap: 6px; font-weight: 600; }
      .head span { flex: 1; }
      .mark { width: 20px; height: 20px; flex: none; }
      .badge { font-size: 11px; font-weight: 600; padding: 1px 6px; border-radius: 999px;
        background: #44403c; }
      .badge.new { background: #f97316; color: #1c1917; }
      .badge.ok { background: #16a34a; }
      .badge.warn { background: #b42318; }
      .msg { margin: 6px 0 0; color: #d6d3d1; font-size: 12px; }
      .row { display: flex; gap: 6px; margin-top: 8px; }
      button { font: inherit; font-size: 12px; border: 0; border-radius: 8px; padding: 6px 8px;
        cursor: pointer; background: #44403c; color: inherit; }
      button.main { background: #f97316; color: #1c1917; font-weight: 600; flex: 1; }
      button:disabled { opacity: .5; cursor: default; }
      .own { display: block; margin-top: 8px; font-size: 12px; color: #fdba74; }
      .own[hidden], .pick[hidden] { display: none; }
      .pick { display: flex; align-items: center; gap: 6px; margin-top: 8px; font-size: 11px;
        color: #a8a29e; }
      select { flex: 1; min-width: 0; font: inherit; font-size: 12px; color: #f5f5f4;
        background: #292524; border: 1px solid #44403c; border-radius: 8px; padding: 4px 6px; }
      .bar { height: 4px; background: #44403c; border-radius: 4px; margin-top: 8px; overflow: hidden; }
      .bar div { height: 100%; width: 0; background: #f97316; transition: width .2s; }
      .x { background: none; padding: 0 4px; color: #a8a29e; }
      .mini { cursor: pointer; }
    </style>
    <div class="box" part="box">
      <div class="head"><svg class="mark" viewBox="0 0 64 64" aria-hidden="true"><path fill="#e11d2e" d="M60 32C52 16 31 12 19 25L5 14c2.6 6.4 3.6 12 3.6 18S7.6 43.6 5 50l14-11c12 13 33 9 41-7Z"/><path fill="#e11d2e" d="M27 19c3-7.5 11-9.500 17-6.500l-4 6.500Z"/><path fill="#fff" d="M26.500 23.500v17a1.600 1.600 0 0 0 2.400 1.400l14.200-8.500a1.600 1.600 0 0 0 0-2.800l-14.200-8.500a1.600 1.600 0 0 0-2.400 1.400Z"/><circle cx="50.500" cy="28" r="3.200" fill="#fff"/><circle cx="51.200" cy="28" r="1.400" fill="#7f0d18"/></svg><span>AFFILIO Reup</span><em class="badge" id="badge">…</em>
        <button class="x" id="hide" title="Hide">–</button></div>
      <p class="msg" id="msg">Checking…</p>
      <div class="bar" id="bar" hidden><div id="fill"></div></div>
      <div class="row">
        <button class="main" id="send">Send to AFFILIO</button>
        <button id="download" title="Save the video file on this computer">Download</button>
        <button id="retry" hidden>Retry</button>
        <button id="cancel" hidden>Cancel</button>
      </div>
      <a class="own" id="own" target="_blank" rel="noreferrer" hidden>Open this video on its own page ↗</a>
      <div class="row">
        <button id="queue" title="Keep this video and send it later with the others">Add to queue</button>
      </div>
      <label class="pick" id="pick" hidden>Category
        <select id="category" title="Filed under this category in AFFILIO when sent or queued"></select>
      </label>
      <label class="pick" id="pick-page" hidden>Post on
        <select id="page" title="The Page this video will be posted on, once"></select>
      </label>
    </div>
    <div class="box mini" id="mini" hidden><svg class="mark" style="vertical-align:-4px;margin-right:6px" viewBox="0 0 64 64" aria-hidden="true"><path fill="#e11d2e" d="M60 32C52 16 31 12 19 25L5 14c2.6 6.4 3.6 12 3.6 18S7.6 43.6 5 50l14-11c12 13 33 9 41-7Z"/><path fill="#e11d2e" d="M27 19c3-7.5 11-9.500 17-6.500l-4 6.500Z"/><path fill="#fff" d="M26.500 23.500v17a1.600 1.600 0 0 0 2.400 1.400l14.200-8.500a1.600 1.600 0 0 0 0-2.800l-14.200-8.500a1.600 1.600 0 0 0-2.400 1.400Z"/><circle cx="50.500" cy="28" r="3.200" fill="#fff"/><circle cx="51.200" cy="28" r="1.400" fill="#7f0d18"/></svg>AFFILIO Reup</div>`;
  const $ = (id) => root.getElementById(id);
  const box = root.querySelector(".box");
  document.documentElement.appendChild(host);

  let port = null;
  let busy = false;
  let lastAction = "status";

  function connect() {
    if (port) return port;
    port = chrome.runtime.connect({ name: "reup" });
    port.onMessage.addListener(onMessage);
    port.onDisconnect.addListener(() => {
      port = null;
      if (busy) show("warn", "Failed", "The extension restarted. Press Retry.", { retry: true });
      busy = false;
    });
    return port;
  }

  // `send`: Send to AFFILIO makes sense; `save`: the page has a video to save on this computer.
  function show(
    tone,
    badge,
    message,
    { retry = false, send = true, save = send, bar = null, own = false, cancel = false } = {},
  ) {
    $("cancel").hidden = !cancel;
    // `own`: offer the video's own page, where Douyin usually gives a whole file.
    const id = own ? pageVideoId() : null;
    const there = location.pathname === "/jingxuan" && addressVideoId() === id;
    const open = id && !there ? OWN_PAGE + id : null;
    $("own").hidden = !open;
    if (open) $("own").href = open;
    $("badge").className = `badge ${tone}`;
    $("badge").textContent = badge;
    $("msg").textContent = message;
    $("retry").hidden = !retry;
    $("send").disabled = busy || !send;
    $("download").disabled = busy || !save;
    $("queue").disabled = busy || !send;
    $("bar").hidden = bar === null;
    if (bar !== null) $("fill").style.width = `${bar}%`;
    // The toolbar popup shows the same state.
    state = {
      tone,
      badge,
      message,
      retry,
      cancel,
      send: !busy && send,
      save: !busy && save,
      bar,
      open,
    };
    chrome.runtime.sendMessage({ type: "reup:state", state }).catch(() => undefined);
  }

  let state = null;
  // The toolbar popup asks for the state and presses the same buttons.
  chrome.runtime.onMessage.addListener((message, sender, respond) => {
    if (sender.id !== chrome.runtime.id) return;
    if (message.type === "reup:get") respond({ state });
    else if (
      message.type === "reup:run" &&
      ["send", "download", "retry", "queue", "cancel"].includes(message.action)
    ) {
      if (message.action === "cancel") stopIt();
      else if (message.action === "retry") run(lastAction === "status" ? "status" : lastAction);
      else run(message.action);
      respond({ state });
    }
  });

  // Adding to the queue does not hold the panel: the operator moves on while the file is
  // fetched. An answer is shown only while its video is still the one on screen.
  function onQueue(m) {
    if (Number.isInteger(m.count)) $("queue").textContent = `Add to queue (${m.count})`;
    if (m.id !== pageVideoId()) return;
    if (m.event === "progress") {
      const pct = m.total ? Math.round((m.done / m.total) * 100) : 5;
      return show("", "Adding", `Getting the video… ${(m.done / 1048576).toFixed(1)} MB`, {
        bar: pct,
        cancel: true,
      });
    }
    if (m.event === "failed") {
      if (m.error === "cancelled") return show("", "Cancelled", m.message);
      const person = needsPerson();
      if (m.error === "douyin_verify" || person)
        return show(
          "warn",
          "Verify",
          person === "login"
            ? "Douyin asks you to log in. Do it on this page, then press Retry."
            : m.message,
          { retry: true },
        );
      return show("warn", "Not added", m.message, {
        retry: true,
        own: m.error === "blocked_media",
      });
    }
    if (m.state === "in_library")
      return show("ok", "Already imported", "It is in the Source Library.", {
        send: false,
        save: true,
      });
    return show(
      "ok",
      "Queued",
      m.state === "already_queued"
        ? "Already in the queue."
        : "In the queue. Keep browsing; send them all from the extension button.",
      { send: false, save: true },
    );
  }

  // The category new videos are filed under: one choice, kept, shared with the popup.
  let chosenCategory = "";
  function showCategories(m) {
    const select = $("category");
    const options = [
      ["", "None"],
      ...(m.ai_available ? [["ai", "AI chooses"]] : []),
      ...(m.categories ?? []).map((c) => [c.id, c.name]),
    ];
    select.replaceChildren(
      ...options.map(([value, label]) => {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = label;
        return option;
      }),
    );
    $("pick").hidden = options.length < 2;
    select.value = options.some(([value]) => value === chosenCategory) ? chosenCategory : "";
    showPages(m);
  }

  // R1E: the Page new videos are for. One choice, kept, shared with the popup.
  let chosenPage = "";
  function showPages(m) {
    const select = $("page");
    const options = [
      ["", "AFFILIO chooses"],
      ...(m.ai_available && (m.pages ?? []).length ? [["ai", "AI chooses"]] : []),
      ...(m.pages ?? []).map((p) => [p.id, p.name]),
    ];
    select.replaceChildren(
      ...options.map(([value, label]) => {
        const option = document.createElement("option");
        option.value = value;
        option.textContent = label;
        return option;
      }),
    );
    $("pick-page").hidden = options.length < 2;
    select.value = options.some(([value]) => value === chosenPage) ? chosenPage : "";
  }
  chrome.storage.sync.get("page").then(({ page }) => {
    chosenPage = page ?? "";
    $("page").value = chosenPage;
  });
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== "sync" || !changes.page) return;
    chosenPage = changes.page.newValue ?? "";
    $("page").value = chosenPage;
  });
  $("page").addEventListener("change", () => {
    chosenPage = $("page").value;
    void chrome.storage.sync.set({ page: chosenPage });
  });
  chrome.storage.sync.get("category").then(({ category }) => {
    chosenCategory = category ?? "";
    $("category").value = chosenCategory;
  });
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== "sync" || !changes.category) return;
    chosenCategory = changes.category.newValue ?? "";
    $("category").value = chosenCategory;
  });
  $("category").addEventListener("change", () => {
    chosenCategory = $("category").value;
    void chrome.storage.sync.set({ category: chosenCategory });
  });

  function onMessage(m) {
    if (m.type === "categories") return showCategories(m);
    if (m.type === "queue") return onQueue(m);
    if (m.type === "progress") {
      const pct = m.total ? Math.round((m.done / m.total) * 100) : null;
      const mb = (m.done / 1048576).toFixed(1);
      if (m.phase === "download")
        show("", "Downloading", `Getting the video… ${mb} MB`, { bar: pct ?? 5, cancel: true });
      else if (m.phase === "upload")
        show("", "Uploading", `Sending to AFFILIO… ${pct ?? 0}%`, { bar: pct ?? 0, cancel: true });
      else show("", "Processing", "AFFILIO is checking the file…", { bar: 100 });
      return;
    }
    busy = false;
    if (m.type === "failed") {
      if (m.error === "cancelled")
        return show("", "Cancelled", "Stopped. Press Retry to continue.", { retry: true });
      const person = needsPerson();
      if (m.error === "affilio_login") return show("warn", "Sign in", m.message, { retry: true });
      if (m.error === "douyin_verify" || person)
        return show(
          "warn",
          "Verify",
          person === "login"
            ? "Douyin asks you to log in. Do it on this page, then press Retry."
            : m.message,
          { retry: true },
        );
      if (m.error === "duplicate")
        return show("ok", "Already imported", m.message, { send: false, save: true });
      if (m.error === "unsupported") return show("", "Unsupported", m.message, { send: false });
      return show("warn", "Failed", m.message, { retry: true, own: m.error === "blocked_media" });
    }
    if (m.type === "status") {
      // An answer about a video the operator has already left says nothing about this one.
      if (m.id && m.id !== pageVideoId()) return;
      if (m.state === "unsupported")
        return show("", "Unsupported", "Open a single video to import it.", { send: false });
      if (m.state === "in_library")
        return show("ok", "Already imported", `In ${m.workspace}.`, { send: false, save: true });
      if (m.state === "queued")
        return show("ok", "Queued", "In the queue.", { send: false, save: true });
      if (m.state === "new") return show("new", "New", `Not in ${m.workspace} yet.`);
      return show("", m.state, m.message ?? "", { send: false });
    }
    if (m.type === "done") {
      if (m.state === "downloading")
        return show("ok", "Saved", "Chrome is saving the file to Downloads/AFFILIO Reup.", {
          send: true,
        });
      if (m.state === "in_library" || m.state === "imported")
        return show(
          "ok",
          m.state === "imported" ? "Imported" : "Already imported",
          "It is in the Source Library.",
          { send: false, save: true },
        );
      return show("", "Processing", "AFFILIO is still processing it.", { send: false });
    }
  }

  function stopIt() {
    $("cancel").disabled = true;
    connect().postMessage({ type: "cancel", id: pageVideoId() });
    setTimeout(() => ($("cancel").disabled = false), 1500);
  }

  function run(type) {
    lastAction = type;
    if (type === "queue") {
      show("", "Adding", "Getting the video for the queue…", { bar: 0, cancel: true });
      connect().postMessage({ type, id: pageVideoId(), media: findMedia() });
      return;
    }
    // No guessing beforehand: the download itself says whether Douyin refuses.
    if (type !== "status") {
      busy = true;
      show("", "Starting", "…", { bar: 0 });
    }
    connect().postMessage({
      type,
      id: pageVideoId(),
      media: type === "status" ? undefined : findMedia(),
    });
  }

  $("send").addEventListener("click", () => run("send"));
  $("download").addEventListener("click", () => run("download"));
  $("queue").addEventListener("click", () => run("queue"));
  $("cancel").addEventListener("click", stopIt);
  $("retry").addEventListener("click", () => run(lastAction === "status" ? "status" : lastAction));
  $("hide").addEventListener("click", () => {
    box.hidden = true;
    $("mini").hidden = false;
  });
  $("mini").addEventListener("click", () => {
    box.hidden = false;
    $("mini").hidden = true;
  });

  // Douyin changes videos without reloading: follow the address and the video on screen.
  let seen = "";
  let asked = 0;
  setInterval(() => {
    // The category list, now and again (AFFILIO may be reached, or changed, later).
    if (Date.now() - asked > 60000) {
      asked = Date.now();
      connect().postMessage({ type: "categories" });
    }
    const now = `${location.href} ${pageVideoId() ?? ""}`;
    if (now === seen || busy) return;
    seen = now;
    run("status");
  }, 800);
})();
