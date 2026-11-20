/**
 * The answer of a request, laid out to be read.
 *
 * What the instance answered is JSON, and the answer kept for a table is the body it sent: one line,
 * no spaces. Reading it takes indentation, and nothing else - so this re-indents the text *as it
 * is* instead of parsing it and writing it back, which would round a long number, reorder nothing
 * today and something tomorrow, and turn an escape into the letter it stands for. The tokens are the
 * instance's; only the space between them is ours.
 */

const ONE_LEVEL = "  ";

/** The text indented, a line to each member; an empty object or list stays on one line. */
export function indentJson(text: string): string {
  let out = "";
  let depth = 0;
  let inString = false;
  let escaped = false;
  for (let index = 0; index < text.length; index++) {
    const char = text[index] as string;
    if (inString) {
      out += char;
      if (escaped) {
        escaped = false;
      } else if (char === "\\") {
        escaped = true;
      } else if (char === '"') {
        inString = false;
      }
      continue;
    }
    switch (char) {
      case '"':
        inString = true;
        out += char;
        break;
      case "{":
      case "[": {
        const closing = char === "{" ? "}" : "]";
        let next = index + 1;
        while (next < text.length && /\s/.test(text[next] as string)) {
          next++;
        }
        if (text[next] === closing) {
          out += char + closing;
          index = next;
        } else {
          depth++;
          out += `${char}\n${ONE_LEVEL.repeat(depth)}`;
        }
        break;
      }
      case "}":
      case "]":
        depth = Math.max(0, depth - 1);
        out += `\n${ONE_LEVEL.repeat(depth)}${char}`;
        break;
      case ",":
        out += `,\n${ONE_LEVEL.repeat(depth)}`;
        break;
      case ":":
        out += ": ";
        break;
      default:
        if (!/\s/.test(char)) {
          out += char;
        }
    }
  }
  return out;
}

/** A line that opens with a key: the indent, the quoted name, the colon, the rest. */
export const KEY_LINE = /^(\s*)("(?:[^"\\]|\\.)*")(:)(.*)$/;

/** A size the way a person says it: bytes, kilobytes, megabytes. */
export function formatBytes(bytes: number): string {
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
