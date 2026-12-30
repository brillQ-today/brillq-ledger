// A second verifier for the history of a ledger file, written from the description of the format in README.md of this
// folder. It shares no code with the library: node:sqlite reads the file, node:crypto computes SHA-256.
//
//     node chain.mjs ledger.db            one file; exit code 1 when something is wrong
//     node chain.mjs --lines              a file name per line on standard input, an answer per line on standard output

import { createHash } from "node:crypto";
import { createInterface } from "node:readline";
import { DatabaseSync } from "node:sqlite";

const sha256 = (text) => createHash("sha256").update(text, "utf8").digest("hex");
const utf8 = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });

// A REAL as Python writes a float: the shortest digits that give the same number, always with a point or an exponent.
function real(x) {
  if (!Number.isFinite(x)) return x > 0 ? "Infinity" : "-Infinity";
  if (Object.is(x, -0)) return "-0.0";
  const [digits, power] = x.toExponential().split("e");
  const exponent = Number(power);
  if (x !== 0 && (exponent < -4 || exponent >= 16)) {
    return `${digits}e${exponent < 0 ? "-" : "+"}${String(Math.abs(exponent)).padStart(2, "0")}`;
  }
  const plain = String(x);
  return plain.includes(".") ? plain : `${plain}.0`;
}

function value(kind, x) {
  if (kind === "null") return "null";
  if (kind === "integer") return x.toString();
  if (kind === "real") return real(x);
  if (kind === "text") return JSON.stringify(utf8.decode(x));
  throw new Error("a value of a kind that the ledger never writes");
}

// A row as JSON: names in alphabetical order, no spaces.
function json(row, names) {
  return `{${[...names].sort().map((name) => `${JSON.stringify(name)}:${value(row[`kind ${name}`], row[name])}`).join(",")}}`;
}

// Every value with its storage class. Text is read as bytes, so that nothing is lost or repaired on the way.
function read(db, table) {
  const names = db.prepare(`SELECT name FROM pragma_table_info('${table}')`).all().map((column) => column.name);
  if (!names.length) throw new Error(`the table ${table} is missing`);
  const columns = names.map((name) => `typeof("${name}") AS "kind ${name}", CASE typeof("${name}") WHEN 'text'
    THEN CAST("${name}" AS BLOB) ELSE "${name}" END AS "${name}"`);
  const statement = db.prepare(`SELECT ${columns.join(", ")} FROM ${table}`);
  statement.setReadBigInts(true);
  return { names, rows: statement.all() };
}

const text = (row, name) => (row[`kind ${name}`] === "text" ? utf8.decode(row[name]) : null);

function check(file) {
  const db = new DatabaseSync(file, { readOnly: true });
  try {
    const events = read(db, "events").rows.sort((a, b) => (a.seq < b.seq ? -1 : 1));
    const actions = read(db, "actions");
    const last = new Map();
    let head = "0".repeat(64);
    events.forEach((event, i) => {
      if (event.seq !== BigInt(i + 1)) throw new Error(`event ${i + 1} is missing`);
      if (text(event, "prev_hash") !== head) throw new Error(`event ${i + 1} does not follow the previous event`);
      head = sha256(head + json(event, ["seq", "action_id", "event", "status", "actor", "at", "data", "state_hash"]));
      if (text(event, "hash") !== head) throw new Error(`event ${i + 1} was changed`);
      last.set(text(event, "action_id"), event);
    });
    const counted = db.prepare("SELECT seq FROM sqlite_sequence WHERE name = 'events'").get()?.seq ?? 0;
    if (counted !== events.length) throw new Error(`the counter of events says ${counted}, but there are ${events.length}`);
    for (const row of actions.rows) {
      const event = last.get(text(row, "id"));
      if (!event) throw new Error(`action ${text(row, "id")} has no event`);
      if (text(event, "status") !== text(row, "status")) throw new Error(`action ${text(row, "id")} has another status`);
      if (text(event, "state_hash") !== sha256(json(row, actions.names))) throw new Error(`action ${text(row, "id")} was changed`);
      last.delete(text(row, "id"));
    }
    if (last.size) throw new Error(`action ${[...last.keys()][0]} is missing`);
    return { ok: true, events: events.length, head };
  } finally {
    db.close();
  }
}

function answer(file) {
  try {
    return check(file);
  } catch (error) {
    return { ok: false, why: String(error.message) };
  }
}

if (process.argv[2] === "--lines") {
  for await (const file of createInterface({ input: process.stdin })) console.log(JSON.stringify(answer(file)));
} else {
  const result = answer(process.argv[2]);
  console.log(JSON.stringify(result));
  process.exitCode = result.ok ? 0 : 1;
}
