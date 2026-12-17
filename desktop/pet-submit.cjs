const { readFile } = require("node:fs/promises");
const { join } = require("node:path");

module.exports = async function submitPetChat({ activeDirectory, port }, text, id, attachment) {
  const token = await readFile(join(activeDirectory, "web.token"), "utf8");
  const session = "web:" + id;
  async function post(path, type, body) {
    const response = await fetch(`http://127.0.0.1:${port}/api/${path}`, {
      method: "POST",
      headers: { Authorization: "Bearer " + token.trim(), "Content-Type": type },
      body,
      signal: AbortSignal.timeout(15000),
      redirect: "error",
    });
    if (response.ok) return response.json();
  }

  // Keep the uploaded ID with this pending message if only its acknowledgement was lost.
  if (attachment && !attachment.id) {
    const path = `web-chats/${encodeURIComponent(session)}/attachments?name=screenshot.png`;
    const uploaded = await post(path, "image/png", attachment.png);
    if (!uploaded?.id) return false;
    attachment.id = uploaded.id;
  }
  const receipt = await post("messages", "application/json", JSON.stringify({
    session, client_id: id, text, stream_reply: true, attachments: attachment ? [attachment.id] : [],
  }));
  return Boolean(receipt?.status);
};
