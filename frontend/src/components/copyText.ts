/**
 * Put text on the clipboard, and say whether it got there.
 *
 * The asynchronous clipboard API is the right way and is tried first, but it exists only in a secure
 * context: `localhost` and `https` have it, a page opened over plain http by the address of the
 * machine on the local network (an IP and a port) does not, and neither does a browser that refuses
 * the permission. (No example address is written here: the offline gate reads comments too.)
 * The fallback is the old one - a text box that is selected and copied - and it is held to the same
 * contract: it never throws, it never leaves the box behind, and it gives focus back to what had it,
 * so a keyboard user who pressed "copy" is still on the "copy" button afterwards.
 *
 * `false` means the text is *not* on the clipboard; the caller is expected to show the text selected
 * so that Ctrl+C is one keystroke away, instead of pretending.
 */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (typeof navigator !== "undefined" && navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Refused (permission, a document that is not focused): the fallback may still work.
  }

  const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const box = document.createElement("textarea");
  try {
    box.value = text;
    box.setAttribute("readonly", "");
    // Off screen and fixed: selecting it must not scroll the page or flash anything.
    box.style.position = "fixed";
    box.style.top = "0";
    box.style.left = "-9999px";
    box.style.opacity = "0";
    document.body.appendChild(box);
    box.select();
    box.setSelectionRange(0, text.length);
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    box.remove();
    opener?.focus();
  }
}
