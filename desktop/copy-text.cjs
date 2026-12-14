/** Writes clipboard text from the renderer through the desktop shell. */
module.exports = function createCopyTextHandler({ clipboard, validSender }) {
  return async (event, text) => {
    if (!validSender(event) || typeof text !== "string") return false;
    try {
      await clipboard.writeText(text);
      return true;
    } catch (error) {
      console.warn("Clipboard write failed", error);
      return false;
    }
  };
};
