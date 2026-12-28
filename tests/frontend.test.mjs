import assert from "node:assert/strict";
import { createRequire } from "node:module";
import test from "node:test";

const require = createRequire(import.meta.url);
const md = require("../static/markdown.js");
const sync = require("../static/sync.js");

test("inline code protects asterisks from italic parsing", () => {
  const { html } = md.renderMarkdownWithToc("Use `a * b * c` for multiply and *real* italic.");
  assert.match(html, /<code>a \* b \* c<\/code>/);
  assert.match(html, /<em>real<\/em>/);
});

test("bold and italic handle inner multiplication asterisks without crossing tags", () => {
  const { html } = md.renderMarkdownWithToc(
    "**F = m * a** and **v = u + a * t** with ***E = m * c^2***, **bold *note* text**, **a** and **b**, **`x` * y**."
  );
  assert.match(html, /<strong>F = m \* a<\/strong>/);
  assert.match(html, /<strong>v = u \+ a \* t<\/strong>/);
  assert.match(html, /<strong><em>E = m \* c\^2<\/em><\/strong>/);
  assert.match(html, /<strong>bold <em>note<\/em> text<\/strong>/);
  assert.match(html, /<strong>a<\/strong> and <strong>b<\/strong>/);
  assert.match(html, /<strong><code>x<\/code> \* y<\/strong>/);
  assert.doesNotMatch(html, /\*\*/);

  const plain = md.renderMarkdownWithToc("Compute 2 * 3 * 4 and leave **unclosed alone and *F = m * a*.");
  assert.match(plain.html, /Compute 2 \* 3 \* 4/);
  assert.match(plain.html, /\*\*unclosed alone/);
  assert.match(plain.html, /<em>F = m \* a<\/em>/);
});

test("markdown blocks raw html and javascript urls", () => {
  const { html } = md.renderMarkdownWithToc(
    '<script>alert(1)</script> [click](javascript:alert(1)) ![x](data:text/html;base64,abc) [ok](https://example.com)'
  );
  assert.doesNotMatch(html, /<script>/i);
  assert.doesNotMatch(html, /javascript:/i);
  assert.doesNotMatch(html, /<img /i);
  assert.match(html, /&lt;script&gt;/);
  assert.match(html, /<a href="https:\/\/example\.com" target="_blank" rel="noopener noreferrer">ok<\/a>/);
});

test("markdown renders aligned tables, task lists, nested lists, and code fences", () => {
  const sample = [
    "## Section",
    "| Key | Val |",
    "| :--- | ---: |",
    "| A | 10 |",
    "",
    "- [x] Done task",
    "- [ ] Pending task",
    "  - Nested item",
    "",
    "```python",
    "print('नमस्ते')",
    "```",
  ].join("\n");
  const { html, toc } = md.renderMarkdownWithToc(sample);
  assert.equal(toc.length, 1);
  assert.match(html, /text-align:right/);
  assert.match(html, /type="checkbox" disabled checked/);
  assert.match(html, /<ul>[\s\S]*<ul>[\s\S]*Nested item/);
  assert.match(html, /class="language-python"/);
  assert.match(html, /data-copy-code/);
  assert.match(html, /नमस्ते/);
});

test("blank-line-separated ordered list stays in a single ol", () => {
  const sample = [
    "1. CDN Basics",
    "",
    "2. CDN Architecture & Components",
    "",
    "3. Caching Strategies",
    "",
    "Following paragraph.",
  ].join("\n");
  const { html } = md.renderMarkdownWithToc(sample);
  const olOpens = html.match(/<ol>/g) || [];
  const olCloses = html.match(/<\/ol>/g) || [];
  assert.equal(olOpens.length, 1);
  assert.equal(olCloses.length, 1);
  assert.match(html, /<li>CDN Basics<\/li>/);
  assert.match(html, /<li>CDN Architecture &amp; Components<\/li>/);
  assert.match(html, /<\/ol>\n<p>Following paragraph\.<\/p>/);
});

test("highlightText escapes html before marking ranges", () => {
  const out = md.highlightText("<b>recall</b> ok", [[3, 9]]);
  assert.equal(out, "&lt;b&gt;<mark>recall</mark>&lt;/b&gt; ok");
});

test("sync backoff bounds and error classification", () => {
  assert.equal(sync.computeBackoffMs(1, 0), 2000);
  assert.equal(sync.computeBackoffMs(2, 1), 5000);
  assert.equal(sync.computeBackoffMs(10, 1), 60000);
  assert.equal(sync.classifyError(401), "auth_paused");
  assert.equal(sync.classifyError(409), "conflict");
  assert.equal(sync.classifyError(400), "dead_letter");
  assert.equal(sync.classifyError(429), "retry");
  assert.equal(sync.classifyError(503), "retry");
  assert.equal(sync.classifyError(0, true), "retry");
});

test("sync queue handles conflict, auth pause, dead letter, and idempotent flush", async () => {
  const store = new Map();
  const db = {
    listOutbox: async () => Array.from(store.values()),
    putOutbox: async (item) => store.set(item.id, item),
    deleteOutbox: async (id) => store.delete(id),
  };

  let authPaused = false;
  let syncedCount = 0;
  const seenKeys = [];
  const queue = sync.createSyncQueue({
    db,
    sendRequest: async (path, payload, opts) => {
      seenKeys.push(opts.idempotencyKey);
      if (path === "/conflict") {
        const err = new Error("Conflict");
        err.status = 409;
        throw err;
      }
      if (path === "/bad") {
        const err = new Error("Bad");
        err.status = 400;
        throw err;
      }
      if (path === "/unauth") {
        const err = new Error("Unauth");
        err.status = 401;
        throw err;
      }
      return { ok: true, payload };
    },
    onAuthRequired: () => { authPaused = true; },
    onSynced: () => { syncedCount += 1; },
  });

  await queue.enqueue({ label: "ok", path: "/ok", payload: { a: 1 }, idempotencyKey: "k-1", autoFlush: false });
  await queue.enqueue({ label: "c", path: "/conflict", payload: {}, autoFlush: false });
  await queue.enqueue({ label: "b", path: "/bad", payload: {}, autoFlush: false });
  await queue.enqueue({ label: "u", path: "/unauth", payload: {}, autoFlush: false });
  await queue.flush(true);
  queue.dispose();

  const sum = queue.summary();
  assert.equal(seenKeys[0], "k-1");
  assert.equal(syncedCount >= 1, true);
  assert.equal(sum.conflicts, 1);
  assert.equal(sum.failed, 1);
  assert.equal(sum.pending, 1);
  assert.equal(authPaused, true);
});

test("offline search includes unified collections", async () => {
  const dbMod = require("../static/db.js");
  const book = {
    collections: [
      { id: "research-methodology", title: "Research Methodology", description: "Qualitative methods", chapterCount: 4 },
      { id: "angular", title: "Angular", description: "Frontend signals", chapterCount: 2 },
    ],
    notes: [],
    quizzes: [],
    proposals: [],
  };
  const res = await dbMod.searchOffline("research", book, 6);
  assert.equal(res.collections.length, 1);
  assert.equal(res.collections[0].title, "Research Methodology");
});

test("markdown preserves inline and display LaTeX math while leaving currency alone", () => {
  const sample = [
    "Price is $5 and tax is $10 today.",
    "Inline math: $x_1 + x_2 = \\mu$ and \\(a_1 * b_2\\).",
    "$$",
    "\\sigma^2 = \\frac{\\sum (x_i - \\mu)^2}{N}",
    "$$",
  ].join("\n");
  const { html } = md.renderMarkdownWithToc(sample);
  // Currency must NOT become math spans.
  assert.match(html, /Price is \$5 and tax is \$10 today\./);
  // Inline math must NOT be mangled into <em> tags.
  assert.match(html, /<span class="math-inline">\$x_1 \+ x_2 = \\mu\$<\/span>/);
  assert.match(html, /<span class="math-inline">\\\(a_1 \* b_2\\\)<\/span>/);
  assert.doesNotMatch(html, /<em>/);
  // Display math block preserved verbatim.
  assert.match(html, /<div class="math-block"><code>\$\$[\s\S]*\\sigma\^2/);
});

test("translate helper exposes all 23 languages and enforces model routing", () => {
  const tr = require("../static/translate.js");
  const nonAlias = tr.getLanguages().filter((l) => !l.is_alias);
  assert.equal(nonAlias.length, 23);
  assert.equal(tr.findLang("ur-IN").rtl, true);
  assert.equal(tr.findLang("od-IN").bcp47, "od-IN");

  // Urdu locks to sarvam-translate:v1 formal.
  const ur = tr.resolveEffectiveStyle("en-IN", "ur-IN", "code-mixed");
  assert.equal(ur.model, "sarvam-translate:v1");
  assert.equal(ur.style, "formal");
  assert.equal(ur.lockedFormal, true);

  // Hinglish routes to mayura:v1 code-mixed.
  const hi = tr.resolveEffectiveStyle("en-IN", "hinglish", "formal");
  assert.equal(hi.model, "mayura:v1");
  assert.equal(hi.style, "code-mixed");
  assert.equal(hi.lockedFormal, false);
});
