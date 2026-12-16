import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";
import { NextRequest, NextResponse } from "next/server.js";

function compile(relative, overrides) {
  const file = new URL(relative, import.meta.url);
  const { outputText } = ts.transpileModule(readFileSync(file, "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, esModuleInterop: true },
  });
  const builtins = createRequire(import.meta.url);
  const exports = {};
  vm.runInNewContext(outputText, {
    exports, process, Response, Headers, Buffer, crypto, URL,
    require: name => Object.hasOwn(overrides, name) ? overrides[name] : builtins(name),
  });
  return exports;
}

function entryFor(snapshot) {
  return compile("../src/app/guild/multimodal/enter/route.ts", {
    "@/lib/server/api": { learnerPageRequest: async path => {
      assert.equal(path, "/api/v1/me/guild");
      return snapshot;
    } },
    "next/navigation": { redirect: url => { throw new Error(url); } },
  }).GET;
}

test("the Next.js nonce policy does not override the embedded document's hashes", () => {
  const { proxy } = compile("../src/proxy.ts", {
    "next/server": { NextResponse },
    "@/lib/auth/cookies": { STAFF_SESSION_COOKIE: "test_staff" },
  });
  const policy = path => proxy(new NextRequest("http://localhost" + path)).headers.get("content-security-policy");
  assert.equal(policy("/guild/multimodal/enter"), null);
  assert.match(policy("/guild/multimodal/enter-other"), /strict-dynamic/);
  assert.match(policy("/app?view=guild"), /strict-dynamic/);
});

const requestFor = destination => new Request("http://localhost/guild/multimodal/enter", {
  headers: { "Sec-Fetch-Dest": destination },
});

test("only current multimodal members can load the embedded handoff", async () => {
  for (const [joinedGuild, joined] of [[null, false], ["multilingual", true], ["multimodal", false]]) {
    const get = entryFor({ joinedGuild, halls: [{ id: "multimodal", joined }] });
    await assert.rejects(get(requestFor("iframe")), /\/app\?view=guild/);
  }
});

test("a direct visit to the old full-screen URL returns to the Journey hall", async () => {
  const get = entryFor({ joinedGuild: "multimodal", halls: [{ id: "multimodal", joined: true }] });
  await assert.rejects(get(requestFor("document")), /\/app\?view=guild/);
});

test("the project header has no preview badge and the intro audio control contains only a bell", async () => {
  const get = entryFor({ joinedGuild: "multimodal", halls: [{ id: "multimodal", joined: true }] });
  const html = await (await get(requestFor("iframe"))).text();
  assert.ok(!html.includes("设计预览") && !html.includes('class="preview"'), "remove the preview label and border");
  const button = html.match(/<button id="guild-audio"[^>]*>[\s\S]*?<\/button>/)?.[0] ?? "";
  assert.match(button, /aria-label="开启声音"/);
  assert.match(button, /<svg [^>]*aria-hidden="true"/);
  assert.equal(button.replace(/<[^>]*>/g, "").trim(), "");
});

test("the intro bell shows mute only during silent playback and names the next action", () => {
  const html = readFileSync(new URL("../src/app/guild/multimodal/enter/index.html", import.meta.url), "utf8");
  const sync = html.match(/function syncIntroAudio\(\) \{[\s\S]*?\n\}/)?.[0];
  assert.ok(sync);
  const intro = { error: null };
  const introAudio = {
    classList: { toggle: (name, value) => { introAudio[name] = value; } },
    setAttribute: (name, value) => { introAudio[name] = value; },
  };
  const update = vm.runInNewContext(sync + "\nsyncIntroAudio", { intro, introAudio });
  for (const [hidden, muted, label, slashed] of [
    [false, true, "开启声音", true],
    [false, false, "静音", false],
    [true, true, "有声重播", false],
    [true, false, "有声重播", false],
  ]) {
    Object.assign(intro, { hidden, muted });
    update();
    assert.equal(introAudio["aria-label"], label);
    assert.equal(introAudio["is-muted"], slashed);
    assert.equal(introAudio.textContent, undefined, "updating the label must not replace the SVG");
  }
  intro.error = new Error("media unavailable");
  update();
  assert.equal(introAudio.hidden, true);
});

test("the same-origin frame serves the local page with its exact inline script and style allowed", async () => {
  const get = entryFor({ joinedGuild: "multimodal", halls: [{ id: "multimodal", joined: true }] });
  const response = await get(requestFor("iframe"));
  assert.equal(response.status, 200);
  assert.match(response.headers.get("content-type"), /text\/html/);
  assert.match(response.headers.get("cache-control"), /no-store/);
  const html = await response.text();
  assert.equal(html, readFileSync(new URL("../src/app/guild/multimodal/enter/index.html", import.meta.url), "utf8"));
  const policy = response.headers.get("content-security-policy");
  assert.match(policy, /(?:^|;\s*)frame-ancestors 'self'(?:;|$)/);
  assert.doesNotMatch(policy, /unsafe-inline|unsafe-eval/);
  for (const [, tag, body] of html.matchAll(/<(script|style)>([\s\S]+?)<\/\1>/g)) {
    const digest = createHash("sha256").update(body.replace(/\r\n?/g, "\n")).digest("base64");
    const rule = policy.split(";").find(item => item.trim().startsWith(tag + "-src "));
    assert.ok(rule.includes("'sha256-" + digest + "'"));
  }
});
