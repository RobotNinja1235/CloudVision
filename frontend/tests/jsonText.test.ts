import { describe, expect, it } from "vitest";

import { KEY_LINE, formatBytes, indentJson } from "@/features/ai/jsonText";

/**
 * The answer of a request, laid out to be read.
 *
 * The one rule is that only the space between the tokens is ours: a number, an escape and the order
 * of the members are the instance's, and `JSON.parse` then `JSON.stringify` would not keep them.
 */

describe("indentJson", () => {
  it("keeps the empty answer on a line of its own members", () => {
    expect(indentJson('{"result":[]}')).toBe('{\n  "result": []\n}');
  });

  it("puts each member on a line and indents what is inside", () => {
    expect(indentJson('{"a":1,"b":{"c":[1,2]}}')).toBe(
      '{\n  "a": 1,\n  "b": {\n    "c": [\n      1,\n      2\n    ]\n  }\n}',
    );
  });

  it("keeps an empty object and an empty list as they are, wherever they are", () => {
    expect(indentJson('{"a":{},"b":[],"c":[ ]}')).toBe('{\n  "a": {},\n  "b": [],\n  "c": []\n}');
  });

  it("does not touch what is inside a string", () => {
    const text = '{"a":"x, y: {z} [w] \\" , : "}';
    expect(indentJson(text)).toBe('{\n  "a": "x, y: {z} [w] \\" , : "\n}');
  });

  it("does not stop a string at an escaped backslash before a quote", () => {
    const text = '{"a":"c:\\\\","b":2}';
    expect(indentJson(text)).toBe('{\n  "a": "c:\\\\",\n  "b": 2\n}');
  });

  it("keeps a number as it was written and an escape as it was escaped", () => {
    const text = '{"id":12345678901234567890,"price":1.50,"s":"\\u00e9"}';

    const shown = indentJson(text);

    expect(shown).toContain("12345678901234567890");
    expect(shown).toContain("1.50");
    expect(shown).toContain("\\u00e9");
  });

  it("keeps the order of the members", () => {
    expect(indentJson('{"z":1,"a":2}').indexOf('"z"')).toBeLessThan(
      indentJson('{"z":1,"a":2}').indexOf('"a"'),
    );
  });

  it("drops the space between tokens and only that", () => {
    expect(indentJson('{ "a" : [ 1 , 2 ] }')).toBe('{\n  "a": [\n    1,\n    2\n  ]\n}');
  });

  it("keeps Hebrew and other letters", () => {
    expect(indentJson('{"שם":"שלום עולם"}')).toBe('{\n  "שם": "שלום עולם"\n}');
  });

  it("is JSON that says the same thing", () => {
    const text =
      '{"result":[{"number":"INC001","state":{"display_value":"New","value":"1"},"flags":[true,false,null]}]}';

    expect(JSON.parse(indentJson(text))).toEqual(JSON.parse(text));
  });
});

describe("KEY_LINE", () => {
  it("finds the name of a member and nothing else on its line", () => {
    const match = KEY_LINE.exec('    "number": "INC001",');
    expect(match?.slice(1)).toEqual(["    ", '"number"', ":", ' "INC001",']);
  });

  it("does not take a string that is a value for a name", () => {
    expect(KEY_LINE.exec('      "just a value",')).toBeNull();
    expect(KEY_LINE.exec("  {")).toBeNull();
  });

  it("takes a name that holds a quote or a colon", () => {
    expect(KEY_LINE.exec('  "a\\"b: c": 1')?.[2]).toBe('"a\\"b: c"');
  });
});

describe("formatBytes", () => {
  it.each([
    [13, "13 B"],
    [1023, "1023 B"],
    [1024, "1.0 KB"],
    [2048, "2.0 KB"],
    [200_000, "195.3 KB"],
    [5 * 1024 * 1024, "5.0 MB"],
  ])("writes %i bytes as %s", (bytes, text) => {
    expect(formatBytes(bytes)).toBe(text);
  });
});
