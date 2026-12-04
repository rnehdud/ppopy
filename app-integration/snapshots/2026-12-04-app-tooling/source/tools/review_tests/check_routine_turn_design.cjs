// Validate the architecture examples independently from the running member API.
const assert = require("node:assert/strict");
const { createHash } = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

const root = path.resolve(__dirname, "../..");
const Ajv = require(require.resolve("ajv", { paths: [path.join(root, "frontend")] }));
const read = file => fs.readFileSync(path.join(root, file), "utf8");
const schema = JSON.parse(read("docs/afa/routine_turn_v1.schema.json"));
const document = read("docs/afa/ROUTINE_AGENT_ARCHITECTURE.md");
function documentedExample(name) {
  const section = document.split("<!-- " + name + " -->")[1];
  const block = section?.match(/^\s*```json\n([\s\S]+?)\n```/);
  assert.ok(block, "Missing architecture example: " + name);
  return JSON.parse(block[1]);
}
const example = documentedExample("decision-turn-example");
const validator = new Ajv({ allErrors: true });
assert.ok(validator.validateSchema(schema));
const validate = validator.compile(schema);

const manifest = JSON.parse(read("KB/Poppy_KB_v0.6.2/MANIFEST.json"));
const seedName = "Poppy_KB_seed_v0.6.2.json";
assert.equal(example.versions.kb_sha256, manifest.files[seedName]);
const seed = read("KB/Poppy_KB_v0.6.2/" + seedName);
assert.equal(createHash("sha256").update(seed).digest("hex"), example.versions.kb_sha256);
const cards = JSON.parse(seed).baseline_cards;
for (const action of example.request_results[0].actions) {
  const reviewed = action.cards.map(id => cards.find(card => card.id === id));
  assert.ok(reviewed.every(Boolean), "Unknown KB card in the example");
  const supplied = new Set(reviewed.flatMap(card => card.evidence.source_ids));
  assert.ok(action.sources.length && action.sources.every(id => supplied.has(id)), "Unknown evidence in the example");
}
for (const key of cards.find(card => card.id === "B-P03").observable_inputs) {
  assert.ok(document.includes("`" + key + "`"), "Missing B-P03 input: " + key);
}
const correction = documentedExample("member-correction-example");
const memberApi = JSON.parse(read("skin_engine/config/kb_choice_member_candidate.json"));
assert.equal(correction.version, memberApi.version);
assert.match(correction.operation_ref, /^sha256:[a-f0-9]{64}$/);
assert.deepEqual(Object.keys(correction).sort(), ["command", "operation_ref", "path", "step", "value", "version"]);
assert.equal(correction.command, "answer");
assert.equal(correction.step + 1, example.step);

let cases = 0;
function check(label, expected, change) {
  const turn = structuredClone(example);
  change(turn, turn.request_results[0]);
  assert.equal(validate(turn), expected, label + " " + JSON.stringify(validate.errors));
  cases++;
}
function ask(turn) {
  turn.next = "ask_feature";
  turn.acquisition = { kind: "ask", request: "recent_breakout", path: "breakout_contact",
    scope: "routine", choices: ["yes", "no", "unknown", "skipped"] };
}
function safety(turn, result) {
  result.actions = [];
  result.support = "safety_hold";
  result.limits = ["safety_exception"];
  turn.next = "hold";
  turn.acquisition = { kind: "stop", reason: "safety" };
}
function partial(turn, result) {
  turn.next = "explain_partial";
  turn.acquisition = { kind: "stop", reason: "budget" };
  result.support = "partial";
  result.limits = ["exposure_unknown"];
}

check("documented corrected result", true, () => {});
check("one question", true, ask);
check("safety hold", true, safety);
check("budget with limited advice", true, partial);
check("request product evidence", true, turn => {
  turn.next = "lookup";
  turn.acquisition = { kind: "lookup", resource: "catalog_label", scope: "morning/use-2" };
});
check("template after model timeout", true, turn => { turn.operation = "degraded"; });
check("uncommitted result marked as saved", false, turn => { turn.saved = true; });
check("unapproved text field", false, turn => { turn.raw_prompt = "example"; });
check("missing evidence", false, (_, result) => { result.actions[0].sources = []; });
check("two current questions", false, turn => { ask(turn); turn.acquisition = [turn.acquisition, turn.acquisition]; });
check("duplicate choices", false, turn => { ask(turn); turn.acquisition.choices = ["yes", "yes"]; });
check("question offered after stop", false, turn => { turn.next = "ask_feature"; });
check("safety hold with a proposed change", false, (turn, result) => {
  const actions = result.actions;
  safety(turn, result);
  result.actions = actions;
});
check("partial result reported as resolved", false, (turn, result) => { partial(turn, result); turn.next = "explain"; });
check("budget limit omitted", false, (turn, result) => { partial(turn, result); result.limits = []; });
check("safety stop without safety finding", false, turn => { turn.acquisition.reason = "safety"; });
console.log(`Routine turn design: schema, frozen KB references and ${cases} examples passed.`);
