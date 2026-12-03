import assert from "node:assert/strict";
import { test } from "node:test";

await import("../details.js"); // a classic script: it puts its functions on globalThis
const details = globalThis.__affilioReupDetails;
const NOW = new Date("2026-12-03T06:00:00Z");

test("counters as Douyin writes them", () => {
  assert.equal(details.parseCount("613"), 613);
  assert.equal(details.parseCount("13.9万"), 139000);
  assert.equal(details.parseCount("1.2w"), 12000);
  assert.equal(details.parseCount("1.2亿"), 120000000);
  assert.equal(details.parseCount("1,234"), 1234);
  for (const words of ["抢首评", "分享", "", null, undefined, "12abc"]) {
    assert.equal(details.parseCount(words), null, String(words));
  }
});

test("posting dates: a day without a year is the latest one that has happened", () => {
  assert.equal(details.parsePosted("@someone · 5月3日", NOW), "2026-05-02T16:00:00.000Z");
  assert.equal(details.parsePosted("12月25日", NOW), "2025-12-24T16:00:00.000Z"); // not next week
  assert.equal(details.parsePosted("2024年1月9日", NOW), "2024-01-08T16:00:00.000Z");
  for (const vague of ["3天前", "昨天", "刚刚", "13月1日", ""]) {
    assert.equal(details.parsePosted(vague, NOW), null, vague);
  }
});

test("hashtags and the creator's id", () => {
  assert.deepEqual(details.hashtagsOf("第5集：闪身步 #健身 #瘦身 ＃跟练 #健身 @someone"), [
    "健身",
    "瘦身",
    "跟练",
  ]);
  assert.deepEqual(details.hashtagsOf("no tags"), []);
  assert.equal(
    details.creatorIdOf("//www.douyin.com/user/MS4wLjABAAAAAdkJOtOOpwsCEcJ_mlYprjl9?from=x"),
    "MS4wLjABAAAAAdkJOtOOpwsCEcJ_mlYprjl9",
  );
  for (const other of ["/user/self", "https://www.douyin.com/video/123", "", null]) {
    assert.equal(details.creatorIdOf(other), null, String(other));
  }
});

test("the page's own data about a video (field names as seen on a real page)", () => {
  const facts = details.fromPageData({
    awemeId: "7697813258194953587",
    desc: "你有多久没有关注你身边的毛孩子 #丢丢 #动画制作",
    createTime: 1792286816,
    authorInfo: {
      uid: "2609569633152361",
      secUid: "MS4wLjABAAAAAdkJOtOOpwsCEcJ",
      nickname: "丢丢",
    },
    stats: {
      commentCount: 379,
      diggCount: 12154,
      shareCount: 842,
      collectCount: 3898,
      playCount: 0,
    },
    textExtra: [{ hashtagName: "丢丢" }, { hashtagName: "动画制作" }, { hashtagName: "" }],
    mixInfo: { mixName: "星星和丢丢的奇妙冒险", currentEpisode: 5, totalEpisode: 12 },
    music: { title: "@丢丢创作的原声", author: "丢丢", playUrl: { uri: "secret" } },
  });
  assert.equal(facts.creatorId, "MS4wLjABAAAAAdkJOtOOpwsCEcJ");
  assert.deepEqual(facts.details, {
    description: "你有多久没有关注你身边的毛孩子 #丢丢 #动画制作",
    hashtags: ["丢丢", "动画制作"],
    posted_at: new Date(1792286816 * 1000).toISOString(),
    collection: { name: "星星和丢丢的奇妙冒险", episode: 5, total: 12 },
    music_title: "@丢丢创作的原声",
    music_author: "丢丢",
    stats: { likes: 12154, comments: 379, favorites: 3898, shares: 842 },
    read_from: "page_data",
  });
  assert.deepEqual(details.fromPageData(null), { creatorId: null, details: null });
  // Nothing known is nothing sent, not a row of empty fields.
  assert.deepEqual(details.fromPageData({ desc: "" }).details, { read_from: "page_data" });
});

test("what is written on screen in a feed", () => {
  const facts = details.fromScreen(
    {
      description: "第91集：那些帮助你身体素质变强的动作 #运动表现 #田径",
      slideText:
        "@练就有用 · 5月3日\n合集 · 训练 | 更新至第92集\n作者声明：内容由AI生成\n评论 1月1日",
      byline: "@练就有用 · 5月3日",
      counts: { likes: "13.9万", comments: "613", favorites: null, shares: "分享" },
      authorHref: "//www.douyin.com/user/MS4wLjABAAAAxyz_0123456789",
    },
    NOW,
  );
  assert.equal(facts.creatorId, "MS4wLjABAAAAxyz_0123456789");
  assert.deepEqual(facts.details, {
    description: "第91集：那些帮助你身体素质变强的动作 #运动表现 #田径",
    hashtags: ["运动表现", "田径"],
    posted_at: "2026-05-02T16:00:00.000Z",
    collection: { name: "训练" },
    ai_generated: true,
    stats: { likes: 139000, comments: 613 },
    read_from: "screen",
  });
  assert.deepEqual(details.fromScreen({}, NOW), { creatorId: null, details: null });
});

test("a date somewhere else in the slide (a comment, the description) is not the posting date", () => {
  const facts = details.fromScreen(
    {
      description: "12月1日发售 #新品",
      slideText: "12月1日发售 #新品\n评论 11月30日",
      byline: "@x",
    },
    NOW,
  );
  assert.equal(facts.details.posted_at, undefined);
  assert.deepEqual(facts.details.hashtags, ["新品"]);
});
