import assert from "node:assert/strict";
import test from "node:test";

globalThis.window = globalThis;
globalThis.HTMLElement = class HTMLElement {};

const { copyText } = await import("../src/lib/clipboard.ts");

const SAMPLES = [
  "plain text",
  "line one\nline two\n\nline four",
  "\u4e2d\u6587\u590d\u5236\u5185\u5bb9",
  "emoji \ud83c\udf5a \ud83d\udccb \ud83e\udd16",
  "x".repeat(20000),
];

function installDocument({ execCommand = () => true } = {}) {
  const fields = [];
  globalThis.document = {
    activeElement: null,
    body: {
      append(field) {
        fields.push(field);
      },
    },
    createElement() {
      return {
        value: "",
        style: {},
        select() {},
        remove() {
          const index = fields.indexOf(this);
          if (index !== -1) fields.splice(index, 1);
        },
      };
    },
    execCommand(command) {
      assert.equal(command, "copy");
      return execCommand(fields);
    },
  };
  return fields;
}

function installNavigator(writeText) {
  const calls = [];
  Object.defineProperty(globalThis, "navigator", {
    configurable: true,
    value: writeText
      ? {
          clipboard: {
            writeText: async (text) => (calls.push(text), writeText(text)),
          },
        }
      : {},
  });
  return calls;
}

function installBridge(copyText) {
  const calls = [];
  globalThis.shiritaiDesktop = {
    copyText: async (text) => (calls.push(text), copyText(text)),
  };
  return calls;
}

test("desktop bridge wins over the Web Clipboard API", async () => {
  const bridged = installBridge(() => true);
  const web = installNavigator(() => {});
  const fields = installDocument();
  await copyText("hello");
  assert.deepEqual(bridged, ["hello"]);
  assert.equal(web.length, 0);
  assert.equal(fields.length, 0);
});

test("falls back to the Web Clipboard API when the bridge refuses", async () => {
  installBridge(() => false);
  const web = installNavigator(() => {});
  installDocument();
  await copyText("hello");
  assert.deepEqual(web, ["hello"]);
});

test("falls back to the Web Clipboard API when the bridge throws", async () => {
  installBridge(() => {
    throw new Error("ipc unavailable");
  });
  const web = installNavigator(() => {});
  installDocument();
  await copyText("hello");
  assert.deepEqual(web, ["hello"]);
});

test("passes every sample through the bridge unchanged", async () => {
  const bridged = installBridge(() => true);
  for (const sample of SAMPLES) await copyText(sample);
  assert.deepEqual(bridged, SAMPLES);
});

test("plain browsers keep using navigator.clipboard", async () => {
  delete globalThis.shiritaiDesktop;
  const web = installNavigator(() => {});
  const fields = installDocument();
  await copyText("browser text");
  assert.deepEqual(web, ["browser text"]);
  assert.equal(fields.length, 0);
});

test("falls back to execCommand when the Web Clipboard API is denied", async () => {
  delete globalThis.shiritaiDesktop;
  installNavigator(() => {
    throw new Error("NotAllowedError");
  });
  let selected = null;
  installDocument({
    execCommand: (fields) => {
      selected = fields.map((field) => field.value);
      return true;
    },
  });
  await copyText("denied text");
  assert.deepEqual(selected, ["denied text"]);
});

test("falls back to execCommand when there is no Web Clipboard API", async () => {
  delete globalThis.shiritaiDesktop;
  installNavigator(null);
  let selected = null;
  installDocument({
    execCommand: (fields) => {
      selected = fields.map((field) => field.value);
      return true;
    },
  });
  await copyText("legacy text");
  assert.deepEqual(selected, ["legacy text"]);
});

test("rejects when every clipboard strategy fails and cleans up", async () => {
  delete globalThis.shiritaiDesktop;
  installNavigator(null);
  const fields = installDocument({ execCommand: () => false });
  await assert.rejects(copyText("nope"), /Copy command rejected/);
  assert.equal(fields.length, 0);
});
