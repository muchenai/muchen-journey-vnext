import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import vm from "node:vm";
import test from "node:test";
import ts from "typescript";

const require = createRequire(import.meta.url);
class ApiRequestError extends Error {}
function actions(apiRequest) {
  const source = readFileSync(new URL("../src/app/actions.ts", import.meta.url), "utf8");
  const compiled = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const compiledModule = { exports: {} };
  vm.runInNewContext(compiled, {
    module: compiledModule, exports: compiledModule.exports,
    require: name => name === "@/lib/server/api" ? { apiRequest, ApiRequestError }
      : name.startsWith("node:") ? require(name) : {},
    console, FormData, URL,
  });
  return compiledModule.exports;
}
const assignment = "00000000-0000-4000-8000-000000000001";
test("a stale self-check action cannot start an evaluation", () => {
  assert.equal(actions(() => assert.fail("unexpected API request")).runAiSelfCheck, undefined);
});

test("existing feedback remains available through the read-only history", async () => {
  const records = [{ id: "previous", status: "COMPLETED", result: "历史反馈" }];
  const { loadAiSelfChecks } = actions(async (path, role, init) => {
    assert.equal(path, `/api/v1/me/assignments/${assignment}/ai-self-checks`);
    assert.equal(role, "LEARNER");
    assert.equal(init, undefined);
    return records;
  });
  assert.equal((await loadAiSelfChecks(assignment)).records, records);
});
